"""
Unified Retrieval Service with Fallback Routing

This module implements a two-tier retrieval strategy:
1. Primary search in the classified source (FAQ FAISS or KB FAISS)
2. If results don't meet confidence threshold, secondary search in alternative source
3. Combines and re-ranks context from both sources for LLM consumption
"""

import logging
import os
import re
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass

logger = logging.getLogger("unified_retrieval")


def _float_setting(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("INVALID_FLOAT_SETTING | name=%s | value=%r | default=%s", name, raw, default)
        return default


# Confidence thresholds for triggering fallback
PRIMARY_CONFIDENCE_THRESHOLD = 0.30  # Minimum CE score to consider primary sufficient
MIN_RESULTS_REQUIRED = 2  # Minimum number of results needed from primary
MAX_COMBINED_CONTEXT_CHUNKS = 10  # Max chunks to pass to LLM
# Score-scale note: when the cross-encoder reranker loads, chunks carry CE-style
# 0-1 scores and 0.25/0.30 are sensible floors. When it does NOT load (weights
# missing), search() returns RRF-fusion scores (~0.016) and those floors filter
# out EVERY chunk -> build_grounded_context reports no evidence -> the bot
# replies "I don't have enough information". Default to 0.0 so retrieval never
# silently starves; operators with a working reranker can raise these via env.
FAQ_CONTEXT_MIN_SCORE = _float_setting("FAQ_CONTEXT_MIN_SCORE", 0.0)
KB_CONTEXT_MIN_SCORE = _float_setting("KB_CONTEXT_MIN_SCORE", 0.0)
MAX_GROUNDED_CONTEXT_CHARS = 12000
KB_NEIGHBOR_OFFSETS = (-1, 0, 1, 2)  # same-doc neighbors often hold hours/contacts
MAX_FAQ_CONTEXT_CHUNKS = 4
MAX_KB_CONTEXT_CHUNKS = 6

# Place anchors used to keep calendar/arti hits on the selected shrine/mela.
# Kept here (not via faq.service) so retrieval tests avoid loading ML models.
_PLACE_ANCHORS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gangasagar", ("gangasagar", "ganga sagar", "sagar island", "kapil muni")),
    ("ardha_kumbh", ("ardha kumbh", "ardh kumbh", "half kumbh")),
    ("purna_kumbh", ("purna kumbh", "poorna kumbh")),
    ("magh", ("magh mela",)),
    ("pushkar", ("pushkar",)),
    ("sonepur", ("sonepur", "harihar kshetra")),
    ("ambubachi", ("ambubachi", "kamakhya")),
    ("bhavnath", ("bhavnath", "girnar")),
    ("nauchandi", ("nauchandi", "meerut")),
    # Keep generic kumbh after more-specific kumbh variants so queries can
    # still demote rival places, but expanded queries should prefer ardha/purna/magh.
    ("kumbh", ("kumbh", "mahakumbh", "prayagraj", "sangam")),
    ("rath_yatra", ("rath yatra", "jagannath", "puri")),
    ("badrinath", ("badrinath",)),
    ("gangotri", ("gangotri",)),
    ("yamunotri", ("yamunotri",)),
    ("kailash", ("kailash", "mansarovar", "kailash parvat")),
    ("kanwar", ("kanwar", "kanwar yatra")),
    ("shirdi", ("shirdi", "sai baba")),
    ("dwarka", ("dwarka", "dwarkadhish", "jagat mandir")),
    ("rameswaram", ("rameswaram", "rameshwaram", "ramanathaswamy")),
    ("ayodhya", ("ayodhya", "ram janmabhoomi")),
    ("mathura", ("mathura", "vrindavan", "janmasthan", "janmabhoomi")),
    ("haridwar", ("haridwar", "har ki pauri")),
    ("varanasi", ("varanasi", "kashi", "vishwanath")),
    ("kanchipuram", ("kanchipuram", "kanchi")),
    ("ujjain", ("ujjain", "avantika", "mahakaleshwar")),
    ("tirumala", ("tirumala", "tirupati", "venkateswara", "balaji")),
    ("meenakshi", ("meenakshi", "madurai")),
    ("sabarimala", ("sabarimala",)),
    ("vaishno_devi", ("vaishno devi", "katra", "trikuta")),
    ("amarnath", ("amarnath", "pahalgam")),
    ("somnath", ("somnath",)),
    ("kedarnath", ("kedarnath",)),
)

_TOPIC_FACT_RE = {
    "calendar": re.compile(
        r"\b20\d{2}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
        r"\b(?:am|pm|ist)\b|muhurat|panchang|snan|date",
        re.I,
    ),
    "arti": re.compile(r"\baarti?\b|\b(?:am|pm|ist)\b|schedule|seva|sandhya|mangala", re.I),
    "darshan": re.compile(r"darshan|\b(?:am|pm|ist)\b|timing|queue|slot", re.I),
    "travel": re.compile(r"airport|railway|station|bus|ferry|km|road|fare|how to reach", re.I),
    "emergency": re.compile(r"helpline|toll[\s-]?free|police|medical|ambulance|\b\d{3,}\b|phone|contact", re.I),
    "stay": re.compile(r"accommodation|dharamshala|guest\s*house|hotel|lodge|stay|booking", re.I),
    "bathing": re.compile(r"\bsnan\b|bathing|ghat|\b(?:am|pm|ist)\b|muhurat", re.I),
}

_TOPIC_QUERY_HINTS = {
    "calendar": ("calendar", "panchang", "muhurat", "dates", "schedule"),
    "arti": ("arti", "aarti", "seva"),
    "darshan": ("darshan",),
    "travel": ("travel", "reach", "airport", "railway", "bus"),
    "emergency": ("emergency", "helpline", "police", "medical"),
    "stay": ("stay", "accommodation", "lodge", "hotel"),
    "bathing": ("bathing", "snan", "holy bath"),
}


@dataclass
class RetrievalResult:
    """Result from a retrieval source"""
    source: str  # "faq" or "kb"
    chunks: List[Dict]  # Each: {"text": str, "metadata": dict, "score": float}
    best_score: float


async def search_faq_index(query: str, k: int = 20, tenant_id: Optional[str] = None) -> RetrievalResult:
    """Search FAQ hybrid index (FAISS + BM25 + rerank), scoped to one tenant"""
    from faq.service import faq_index

    if not faq_index.is_built:
        logger.warning("FAQ index not built, attempting build")
        try:
            # Do not block WhatsApp/API traffic on a long background rebuild.
            faq_index.build(block=False)
        except Exception as e:
            logger.error(f"FAQ index build failed: {e}")
            return RetrievalResult(source="faq", chunks=[], best_score=0.0)

    if not faq_index.is_built:
        return RetrievalResult(source="faq", chunks=[], best_score=0.0)

    try:
        results = faq_index.search(query, k=k, tenant_id=tenant_id)
        chunks = []
        best_score = 0.0
        for chunk_text, metadata, score in results:
            chunks.append({
                "text": str(chunk_text or "").strip(),
                "metadata": metadata,
                "score": float(score)
            })
            if score > best_score:
                best_score = float(score)

        logger.info(f"FAQ search: {len(chunks)} results, best_score={best_score:.3f}")
        return RetrievalResult(source="faq", chunks=chunks, best_score=best_score)
    except Exception as e:
        logger.error(f"FAQ search failed: {e}")
        return RetrievalResult(source="faq", chunks=[], best_score=0.0)


def _load_kb_chunks_json(doc_id, tenant_id: str):
    """Return (chunks_list, row_tenant) for one KB doc, or (None, None)."""
    import json as _json
    from db.core import use_mongodb
    from shared.tenancy import store

    if use_mongodb():
        from db.mongo import Repository
        row = Repository("knowledge_base").find_one({"id": doc_id})
        if not row:
            return None, None
        chunks_json = row.get("chunks_json")
        row_tenant = row.get("tenant_id")
    else:
        from database import get_db_context
        with get_db_context() as conn:
            row = conn.execute(
                "SELECT chunks_json, tenant_id FROM knowledge_base WHERE id=?",
                (doc_id,),
            ).fetchone()
        if not row:
            return None, None
        chunks_json = row[0]
        row_tenant = row[1]

    record = store.get_tenant(str(tenant_id)) if tenant_id else None
    allowed_tenants = {
        str(tenant_id or ""),
        str((record or {}).get("id") or ""),
        str((record or {}).get("slug") or ""),
    }
    if str(row_tenant or "") not in allowed_tenants:
        return None, None
    if isinstance(chunks_json, list):
        return chunks_json, row_tenant
    if chunks_json:
        return _json.loads(chunks_json), row_tenant
    return None, None


def _detect_query_topic(query: str) -> str:
    low = (query or "").lower()
    for topic, hints in _TOPIC_QUERY_HINTS.items():
        if any(h in low for h in hints):
            return topic
    return ""


def _query_place_anchors(query: str) -> list[str]:
    """Return place-key anchors present in the (already expanded) search query."""
    low = _normalize_match(query)
    hits: list[str] = []
    for key, aliases in _PLACE_ANCHORS:
        if any(_normalize_match(a) and _normalize_match(a) in low for a in aliases):
            hits.append(key)
    return hits


def _chunk_mentions_place(text: str, place_key: str) -> bool:
    low = _normalize_match(text)
    aliases = dict(_PLACE_ANCHORS).get(place_key) or ()
    return any(_normalize_match(a) and _normalize_match(a) in low for a in aliases)


def _adjusted_chunk_score(chunk: dict, query: str, place_anchors: list[str], topic: str) -> float:
    """Boost place-matched + fact-rich chunks; demote competing-place fragments."""
    base = float(chunk.get("score") or 0.0)
    text = str(chunk.get("text") or "")
    bonus = 0.0
    if place_anchors:
        matched = [p for p in place_anchors if _chunk_mentions_place(text, p)]
        if matched:
            bonus += 0.12 * len(matched)
        else:
            # Competing shrine/mela content for a place-specific query.
            rivals = [
                key for key, _aliases in _PLACE_ANCHORS
                if key not in place_anchors and _chunk_mentions_place(text, key)
            ]
            if rivals:
                bonus -= 0.18
    if topic:
        fact_re = _TOPIC_FACT_RE.get(topic)
        if fact_re and fact_re.search(text):
            bonus += 0.10
        elif topic in ("calendar", "arti", "emergency", "travel") and place_anchors:
            # Prefer staying with the place even when this fragment lacks facts;
            # neighbors may supply timings after expansion.
            if any(_chunk_mentions_place(text, p) for p in place_anchors):
                bonus += 0.04
    return base + bonus


def _expand_kb_neighbors(chunks: List[Dict], tenant_id: str) -> List[Dict]:
    """Pull adjacent same-doc chunks so hours/contacts next to a hit are not missed."""
    if not chunks:
        return []
    expanded: List[Dict] = []
    seen: set[tuple] = set()
    doc_cache: dict = {}

    for hit in chunks:
        meta = hit.get("metadata") or {}
        doc_id = meta.get("doc_id")
        idx = meta.get("chunk_index")
        if doc_id is None or not isinstance(idx, int):
            key = ("text", hash(str(hit.get("text") or "")[:200]))
            if key not in seen:
                seen.add(key)
                expanded.append(hit)
            continue
        if doc_id not in doc_cache:
            doc_cache[doc_id] = _load_kb_chunks_json(doc_id, tenant_id)[0] or []
        chunks_data = doc_cache[doc_id]
        base_score = float(hit.get("score") or 0.0)
        for offset in KB_NEIGHBOR_OFFSETS:
            nidx = idx + offset
            if not (0 <= nidx < len(chunks_data)):
                continue
            key = (doc_id, nidx)
            if key in seen:
                continue
            seen.add(key)
            text = str(chunks_data[nidx] or "").strip()
            if not text:
                continue
            # Neighbors inherit a slightly lower score so the primary hit ranks first.
            neighbor_score = base_score if offset == 0 else max(0.0, base_score - 0.03 * abs(offset))
            expanded.append({
                "text": text,
                "metadata": {
                    "doc_id": doc_id,
                    "chunk_index": nidx,
                    "neighbor_of": idx if offset != 0 else None,
                },
                "score": neighbor_score,
            })
    return expanded


def _pack_grounded_chunks(
    faq_chunks: List[Dict],
    kb_chunks: List[Dict],
    *,
    query: str,
    place_anchors: list[str],
    topic: str,
) -> List[Dict]:
    """Fair FAQ/KB packing so a strong FAQ hit cannot starve KB timings/contacts."""
    def _rank(rows: List[Dict]) -> List[Dict]:
        scored = []
        for row in rows:
            adj = _adjusted_chunk_score(row, query, place_anchors, topic)
            scored.append({**row, "score": adj, "raw_score": float(row.get("score") or 0.0)})
        scored.sort(key=lambda r: r.get("score", 0.0), reverse=True)
        return scored

    faq_ranked = _rank(faq_chunks)[:MAX_FAQ_CONTEXT_CHUNKS]
    kb_ranked = _rank(kb_chunks)[:MAX_KB_CONTEXT_CHUNKS]
    prefer_kb = topic in ("calendar", "arti", "travel", "emergency", "darshan", "bathing")

    ordered: List[Dict] = []
    # Seed both sources first so a strong FAQ cannot erase KB timings/contacts.
    if faq_ranked:
        ordered.append(faq_ranked[0])
    if kb_ranked:
        ordered.append(kb_ranked[0])
    for i in range(1, max(len(faq_ranked), len(kb_ranked))):
        if prefer_kb:
            if i < len(kb_ranked):
                ordered.append(kb_ranked[i])
            if i < len(faq_ranked):
                ordered.append(faq_ranked[i])
        else:
            if i < len(faq_ranked):
                ordered.append(faq_ranked[i])
            if i < len(kb_ranked):
                ordered.append(kb_ranked[i])

    packed: List[Dict] = []
    seen = set()
    for row in ordered:
        if len(packed) >= MAX_COMBINED_CONTEXT_CHUNKS:
            break
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        key = hash(text[:220])
        if key in seen:
            continue
        seen.add(key)
        packed.append(row)
    return packed


async def search_kb_index(query: str, k: int = 20, tenant_id: Optional[str] = None) -> RetrievalResult:
    """Search KB FAISS index, scoped to one tenant, then expand same-doc neighbors."""
    try:
        from kb.services.rag import search_kb_faiss

        if not tenant_id:
            return RetrievalResult(source="kb", chunks=[], best_score=0.0)
        # Fetch extra hits so place filtering still has candidates after demotion.
        hits = search_kb_faiss(query, limit=max(k, 12), tenant_id=tenant_id)
        if not hits:
            return RetrievalResult(source="kb", chunks=[], best_score=0.0)

        chunks = []
        best_score = 0.0
        for hit in hits:
            score = float(hit.get("score", 0.0))
            doc_id = hit.get("doc_id")
            chunk_index = hit.get("chunk_index")
            chunks_data, _row_tenant = _load_kb_chunks_json(doc_id, tenant_id)
            if not chunks_data:
                continue
            if isinstance(chunk_index, int) and 0 <= chunk_index < len(chunks_data):
                chunk_text = str(chunks_data[chunk_index] or "").strip()
                if not chunk_text:
                    continue
                chunks.append({
                    "text": chunk_text,
                    "metadata": {"doc_id": doc_id, "chunk_index": chunk_index},
                    "score": score,
                })
                if score > best_score:
                    best_score = score

        chunks = _expand_kb_neighbors(chunks, tenant_id)
        if chunks:
            best_score = max(float(c.get("score") or 0.0) for c in chunks)
        logger.info(f"KB search: {len(chunks)} results (with neighbors), best_score={best_score:.3f}")
        return RetrievalResult(source="kb", chunks=chunks, best_score=best_score)
    except Exception as e:
        logger.error(f"KB search failed: {e}")
        return RetrievalResult(source="kb", chunks=[], best_score=0.0)


def _should_fallback(primary_result: RetrievalResult) -> bool:
    """Determine if we should trigger fallback to secondary source"""
    if not primary_result.chunks:
        logger.info("Fallback triggered: no primary results")
        return True

    if primary_result.best_score < PRIMARY_CONFIDENCE_THRESHOLD:
        logger.info(f"Fallback triggered: best_score {primary_result.best_score:.3f} < threshold {PRIMARY_CONFIDENCE_THRESHOLD}")
        return True

    if len(primary_result.chunks) < MIN_RESULTS_REQUIRED:
        logger.info(f"Fallback triggered: only {len(primary_result.chunks)} results < {MIN_RESULTS_REQUIRED}")
        return True

    return False


def _merge_and_rerank(primary: RetrievalResult, secondary: RetrievalResult, query: str) -> List[Dict]:
    """Merge chunks from both sources, deduplicate, and sort by score"""
    all_chunks = []

    # Add primary chunks with source tag
    for chunk in primary.chunks:
        chunk_copy = chunk.copy()
        chunk_copy["retrieval_source"] = "primary"
        all_chunks.append(chunk_copy)

    # Add secondary chunks with source tag
    for chunk in secondary.chunks:
        chunk_copy = chunk.copy()
        chunk_copy["retrieval_source"] = "secondary"
        all_chunks.append(chunk_copy)

    # Deduplicate by text similarity (simple approach: exact text match)
    seen_texts = set()
    unique_chunks = []
    for chunk in all_chunks:
        text_hash = hash(chunk["text"][:200])  # Use first 200 chars for dedup
        if text_hash not in seen_texts:
            seen_texts.add(text_hash)
            unique_chunks.append(chunk)

    # Sort by score descending
    unique_chunks.sort(key=lambda x: x.get("score", 0), reverse=True)

    # Limit total chunks
    return unique_chunks[:MAX_COMBINED_CONTEXT_CHUNKS]


def _format_combined_context(chunks: List[Dict]) -> str:
    """Format merged chunks into context string for LLM"""
    context_parts = []
    for chunk in chunks:
        source = chunk.get("retrieval_source", "unknown")
        score = chunk.get("score", 0)
        text = chunk.get("text", "")
        metadata = chunk.get("metadata", {})
        source_file = metadata.get("source_file") or metadata.get("doc_id", "tenant data")
        context_parts.append(
            f"[source={source} | score={score:.3f} | file={source_file}]\n{text}"
        )
    return "\n\n---\n\n".join(context_parts)


def _normalize_match(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


_PLACE_INTENT_TOPICS = frozenset({
    "guide", "darshan", "darshan_arti", "arti", "stay", "travel", "bathing",
    "calendar", "emergency", "overview", "reach", "prasad", "nearby", "senior",
    "history",
})
_PLACE_QUERY_STOPWORDS = frozenset({
    "a", "about", "accommodation", "address", "at", "best", "booking", "calendar",
    "contact", "dates", "details", "do", "emergency", "for", "give", "help",
    "helpline", "hotel", "hotels", "how", "information", "is", "me", "near", "of",
    "phone", "place", "places", "please", "stay", "tell", "temple", "the", "timings", "to",
    "travel", "what", "where", "which", "with",
})
_TOPIC_WORDS = {
    word
    for topic in _PLACE_INTENT_TOPICS
    for word in _normalize_match(topic).split()
}


def _known_place_phrase(text: str) -> str:
    """Return one known shrine/mela phrase, or "" when the text names none or several."""
    norm = _normalize_match(text)
    if not norm:
        return ""
    for key, aliases in _PLACE_ANCHORS:
        names = {_normalize_match(key.replace("_", " "))}
        names.update(_normalize_match(alias) for alias in aliases if alias)
        names.discard("")
        if norm in names:
            return key.replace("_", " ")
    found = _query_place_anchors(text)
    if len(found) == 1:
        return found[0].replace("_", " ")
    return ""


def _selected_place_anchor(query: str, intent_name: str = "") -> str:
    """Infer the selected place from a menu intent or conversational query.

    Menu intents are treated as ``<region>_<place>_<topic>`` where the region
    prefix is dropped and the trailing topic is removed. A leftover phrase is
    used only when it is a known shrine or mela. Generic text such as
    "regular train guide" is not a place, so it must not filter every chunk out.
    """
    key = str(intent_name or "").strip().lower()
    if key.startswith("menu_"):
        key = key[5:]
    tokens = [token for token in key.split("_") if token]
    if tokens and tokens[0] in {"nt", "st", "sp", "jy"}:
        tokens.pop(0)

    for topic in sorted(_PLACE_INTENT_TOPICS, key=lambda value: len(value.split("_")), reverse=True):
        suffix = topic.split("_")
        if len(tokens) >= len(suffix) and tokens[-len(suffix):] == suffix:
            tokens = tokens[:-len(suffix)]
            break

    if tokens:
        picked = _known_place_phrase(" ".join(tokens))
        if picked:
            return picked

    words = [
        word for word in _normalize_match(query).split()
        if word not in _PLACE_QUERY_STOPWORDS and word not in _TOPIC_WORDS
    ]
    return _known_place_phrase(" ".join(words)) or _known_place_phrase(f"{query} {intent_name}")


def _chunk_matches_place(chunk: Dict, place_anchor: str) -> bool:
    """Return whether a retrieved chunk belongs to the selected place."""
    if not place_anchor:
        return True
    metadata = chunk.get("metadata") or {}
    haystack = " ".join(
        part
        for part in (
            _normalize_match(str(chunk.get("text") or "")),
            _normalize_match(str(metadata.get("source_file") or "")),
            _normalize_match(str(metadata.get("title") or "")),
            _normalize_match(str(metadata.get("name") or "")),
        )
        if part
    )
    return _normalize_match(place_anchor) in haystack


def _profile_context(query: str, tenant_id: str) -> str:
    """Return only the tenant profile answer linked to a matched menu/intent."""
    try:
        from shared.tenancy.loader import get_tenant_profile
        from shared.tenancy.intent_match import match_by_rules

        profile = get_tenant_profile(tenant_id)
        active = profile.active_intents()
        matched_intent = match_by_rules(query, active)
        intent_name = matched_intent[0] if matched_intent else None
        normalized_query = _normalize_match(query)
        matched_button = None
        for button in profile.menu.visible_buttons(profile.features):
            title = _normalize_match(button.title)
            intent_alias = _normalize_match(button.intent or "")
            button_alias = _normalize_match(button.id)
            if any(alias and (alias == normalized_query or alias.rstrip("s") == normalized_query.rstrip("s"))
                   for alias in (title, intent_alias, button_alias)):
                matched_button = button
                if button.intent:
                    intent_name = button.intent
                break

        intent = next((item for item in active if item.name == intent_name), None)
        has_description = bool(matched_button and (matched_button.description or "").strip())
        has_answer = bool(intent and (intent.answer or "").strip())
        if not has_description and not has_answer:
            return ""

        parts = []
        if matched_button:
            parts.append(f"Tenant menu option: {matched_button.title}")
            if has_description:
                parts.append(f"Tenant-provided menu description: {matched_button.description.strip()}")
        if has_answer:
            parts.append(f"Tenant profile answer ({intent.name}):\n{intent.answer.strip()}")
        return "[source=tenant_profile]\n" + "\n".join(parts)
    except Exception as exc:
        logger.debug("Tenant profile context unavailable for %s: %s", tenant_id, exc)
        return ""


async def build_grounded_context(
    query: str,
    tenant_id: str,
    *,
    profile_answer: str = "",
    intent_name: str = "",
    k: int = 5,
    wa_id: str | None = None,
) -> Tuple[str, Dict]:
    """Retrieve relevant tenant profile, FAQ, and KB evidence for one answer."""
    import asyncio

    # MiniLM search is English-biased: translate HI/BN queries first.
    try:
        try:
            from services.conversation_language import translate_query_for_search
        except ImportError:
            from backend.services.conversation_language import translate_query_for_search
        query = await translate_query_for_search(
            query, wa_id=wa_id, tenant_id=tenant_id,
        )
    except Exception:
        logger.debug("search query translation skipped", exc_info=True)

    tid = str(tenant_id or "").strip()
    if not tid:
        try:
            from shared.tenancy.resolver import resolve_default_tenant
            _default = resolve_default_tenant()
            tid = str(_default).strip() if _default else ""
        except Exception:
            return "", {"sources": [], "tenant_id": ""}

    place_anchor = _selected_place_anchor(query, intent_name)

    # Over-fetch a bit; place/topic rerank + neighbor expansion trim later.
    fetch_k = max(int(k or 5), 8)
    faq_result, kb_result = await asyncio.gather(
        search_faq_index(query, k=fetch_k, tenant_id=tid),
        search_kb_index(query, k=fetch_k, tenant_id=tid),
    )
    try:
        from faq.service import _detect_destination, _is_conflicting_dest_chunk
        target_dest = _detect_destination(query)
    except Exception:
        target_dest = None
        _is_conflicting_dest_chunk = None

    place_anchors = _query_place_anchors(f"{query} {intent_name}")
    topic = _detect_query_topic(f"{query} {intent_name}")

    filtered_empty = 0
    filtered_score = 0
    filtered_destination = 0
    faq_chunks = []
    for chunk in faq_result.chunks:
        text = chunk.get("text", "")
        if not text.strip() or chunk.get("score", 0) < FAQ_CONTEXT_MIN_SCORE:
            continue
        if target_dest and _is_conflicting_dest_chunk and _is_conflicting_dest_chunk(text, chunk.get("metadata", {}), target_dest):
            continue
        if not _chunk_matches_place(chunk, place_anchor):
            filtered_destination += 1
            continue
        faq_chunks.append({**chunk, "retrieval_source": "tenant_faq"})

    kb_chunks = []
    for chunk in kb_result.chunks:
        text = chunk.get("text", "")
        if not text.strip() or chunk.get("score", 0) < KB_CONTEXT_MIN_SCORE:
            continue
        if target_dest and _is_conflicting_dest_chunk and _is_conflicting_dest_chunk(text, chunk.get("metadata", {}), target_dest):
            continue
        if not _chunk_matches_place(chunk, place_anchor):
            filtered_destination += 1
            continue
        kb_chunks.append({**chunk, "retrieval_source": "tenant_kb"})

    if filtered_empty or filtered_score or filtered_destination:
        logger.warning(
            "GROUNDED_CONTEXT_FILTERED | empty=%d | score=%d | destination=%d | place=%r | query=%r",
            filtered_empty, filtered_score, filtered_destination, place_anchor, query[:100],
        )

    chunks = _pack_grounded_chunks(
        faq_chunks,
        kb_chunks,
        query=query,
        place_anchors=place_anchors,
        topic=topic,
    )

    profile_context = _profile_context(query, tid)
    if profile_answer and profile_answer.strip():
        label = f" ({intent_name.strip()})" if intent_name else ""
        supplied = f"Tenant-provided profile content{label}:\n{profile_answer.strip()}"
        profile_context = "[source=tenant_profile_answer]\n" + supplied + (
            "\n\n" + profile_context if profile_context else ""
        )
    elif not profile_context and intent_name:
        profile_context = _profile_context(intent_name, tid)

    # Pack with a reserved budget so profile text cannot erase KB evidence.
    profile_budget = min(3500, MAX_GROUNDED_CONTEXT_CHARS // 3) if profile_context else 0
    evidence_budget = MAX_GROUNDED_CONTEXT_CHARS - profile_budget
    evidence_text = _format_combined_context(chunks)
    if len(evidence_text) > evidence_budget:
        evidence_text = evidence_text[:evidence_budget]
    profile_text = (profile_context or "")[:profile_budget] if profile_context else ""
    context = "\n\n---\n\n".join(part for part in (profile_text, evidence_text) if part)

    accepted_faq = [c for c in chunks if c["retrieval_source"] == "tenant_faq"]
    accepted_kb = [c for c in chunks if c["retrieval_source"] == "tenant_kb"]
    metadata = {
        "tenant_id": tid,
        "sources": (["tenant_profile"] if profile_context else [])
        + (["tenant_faq"] if accepted_faq else [])
        + (["tenant_kb"] if accepted_kb else []),
        "faq_count": len(accepted_faq),
        "kb_count": len(accepted_kb),
        "faq_best_score": max((c.get("score", 0) for c in accepted_faq), default=0.0),
        "kb_best_score": max((c.get("score", 0) for c in accepted_kb), default=0.0),
        "faq_best_metadata": accepted_faq[0].get("metadata", {}) if accepted_faq else {},
        "place_anchor": place_anchor,
        "place_anchors": place_anchors,
        "topic": topic,
        "source_hits": [
            {"source": c["retrieval_source"], "score": c.get("score", 0), "metadata": c.get("metadata", {})}
            for c in chunks
        ],
        "evidence": bool(profile_context or accepted_faq or accepted_kb),
    }
    return context, metadata


def build_grounded_context_sync(query: str, tenant_id: str, **kwargs) -> Tuple[str, Dict]:
    """Synchronous adapter for the KB brain, which runs in a worker thread."""
    import asyncio
    return asyncio.run(build_grounded_context(query, tenant_id, **kwargs))


async def unified_retrieve(
    query: str,
    primary_source: str,  # "faq" or "kb"
    k: int = 20,
    tenant_id: Optional[str] = None,
) -> Tuple[str, Dict]:
    """
    Unified retrieval with fallback routing.

    Args:
        query: User's question
        primary_source: Which source to search first ("faq" or "kb")
        k: Number of candidates to retrieve from each source
        tenant_id: Tenant whose content may be retrieved (None ΓåÆ default tenant)

    Returns:
        Tuple of (combined_context_string, metadata_dict)
        metadata contains: primary_source, fallback_triggered, primary_score, secondary_score, total_chunks
    """
    logger.info(f"Unified retrieval: query='{query[:100]}', primary={primary_source}")

    # Determine primary and secondary search functions
    if primary_source == "faq":
        primary_search = search_faq_index
        secondary_search = search_kb_index
    else:
        primary_search = search_kb_index
        secondary_search = search_faq_index

    # Step 1: Primary search
    primary_result = await primary_search(query, k=k, tenant_id=tenant_id)

    # Step 2: Check if fallback needed
    fallback_triggered = _should_fallback(primary_result)

    secondary_result = RetrievalResult(source="secondary", chunks=[], best_score=0.0)

    if fallback_triggered:
        # Step 3: Secondary search
        logger.info(f"Triggering fallback search in {'kb' if primary_source == 'faq' else 'faq'}")
        secondary_result = await secondary_search(query, k=k, tenant_id=tenant_id)

    # Step 4: Merge and re-rank
    combined_chunks = _merge_and_rerank(primary_result, secondary_result, query)

    # Step 5: Format context
    combined_context = _format_combined_context(combined_chunks)

    metadata = {
        "primary_source": primary_source,
        "fallback_triggered": fallback_triggered,
        "primary_best_score": primary_result.best_score,
        "secondary_best_score": secondary_result.best_score,
        "total_chunks": len(combined_chunks),
        "primary_chunks_count": len(primary_result.chunks),
        "secondary_chunks_count": len(secondary_result.chunks),
    }

    logger.info(
        f"Unified retrieval complete: fallback={fallback_triggered}, "
        f"primary_score={primary_result.best_score:.3f}, "
        f"secondary_score={secondary_result.best_score:.3f}, "
        f"total_chunks={len(combined_chunks)}"
    )

    return combined_context, metadata
