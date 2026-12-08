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


def _query_entities(text: str, tenant_id: str) -> Tuple[set, dict]:
    """Entities from the tenant's own KB titles/tags that the text names."""
    from kb.services.kb_entities import named_entities, tenant_entity_catalog

    catalog = tenant_entity_catalog(tenant_id)
    return named_entities(text, catalog), catalog


def _chunk_doc_id(chunk: dict):
    return (chunk.get("metadata") or {}).get("doc_id")


def _adjusted_chunk_score(chunk: dict, query: str, entities: Optional[Tuple[set, dict]], topic: str) -> float:
    """Boost entity-matched + fact-rich chunks; demote other-entity fragments."""
    from kb.services.kb_entities import chunk_conflicts, chunk_names_entity

    base = float(chunk.get("score") or 0.0)
    text = str(chunk.get("text") or "")
    named, catalog = entities or (set(), {})
    bonus = 0.0
    matched = bool(named) and chunk_names_entity(text, _chunk_doc_id(chunk), named, catalog)
    if named:
        if matched:
            bonus += 0.12
        elif chunk_conflicts(text, _chunk_doc_id(chunk), named, catalog):
            bonus -= 0.18
    if topic:
        fact_re = _TOPIC_FACT_RE.get(topic)
        if fact_re and fact_re.search(text):
            bonus += 0.10
        elif topic in ("calendar", "arti", "emergency", "travel") and matched:
            # Prefer staying with the entity even when this fragment lacks facts;
            # neighbors may supply timings after expansion.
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
    entities: Optional[Tuple[set, dict]],
    topic: str,
) -> List[Dict]:
    """Fair FAQ/KB packing so a strong FAQ hit cannot starve KB timings/contacts."""
    def _rank(rows: List[Dict]) -> List[Dict]:
        scored = []
        for row in rows:
            adj = _adjusted_chunk_score(row, query, entities, topic)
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


def _entity_rows_fallback(query: str, named: set, catalog: dict, tenant_id: str) -> List[Dict]:
    """Best chunks of the named entity's own rows when the top hits were all other entities."""
    import numpy as np
    from kb.services.embeddings import get_embedding_dim, get_embedding_model

    doc_ids = sorted({d for h in named for d in catalog["entities"].get(h, {}).get("doc_ids", ())})
    if not doc_ids:
        return []
    try:
        from db.core import use_mongodb
        if use_mongodb():
            from db.mongo import Repository
            rows = Repository("knowledge_base").collection.find(
                {"id": {"$in": doc_ids}}, {"_id": 0, "id": 1, "chunks_json": 1, "embedding_blob": 1, "tenant_id": 1},
            )
            rows = list(rows)
        else:
            from database import get_db_context
            marks = ",".join("?" for _ in doc_ids)
            with get_db_context() as conn:
                rows = [dict(r) for r in conn.execute(
                    f"SELECT id, chunks_json, embedding_blob, tenant_id FROM knowledge_base WHERE id IN ({marks})",
                    doc_ids,
                ).fetchall()]
        dim = get_embedding_dim()
        q = get_embedding_model().encode([query], normalize_embeddings=True).astype("float32")[0]
        scored = []
        for row in rows:
            chunks, _tenant = _load_kb_chunks_json(row["id"], tenant_id)
            blob = row.get("embedding_blob")
            if not chunks or not blob:
                continue
            emb = np.frombuffer(blob, dtype="float32")
            if emb.size != len(chunks) * dim:
                continue
            sims = emb.reshape(len(chunks), dim) @ q
            for idx in np.argsort(-sims)[:MAX_KB_CONTEXT_CHUNKS]:
                text = str(chunks[int(idx)] or "").strip()
                if text:
                    scored.append({
                        "text": text,
                        "metadata": {"doc_id": row["id"], "chunk_index": int(idx)},
                        "score": float(sims[int(idx)]),
                    })
        scored.sort(key=lambda c: c["score"], reverse=True)
        return scored[:MAX_KB_CONTEXT_CHUNKS]
    except Exception:
        logger.warning("ENTITY_ROWS_FALLBACK_FAILED | tenant=%s", tenant_id, exc_info=True)
        return []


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

    from kb.services.kb_entities import chunk_conflicts, entity_display_names

    entity_text = f"{query} {re.sub(r'[_-]+', ' ', intent_name or '')}"
    named, catalog = _query_entities(entity_text, tid)
    entity_names = entity_display_names(named, catalog)

    # Over-fetch a bit; entity/topic rerank + neighbor expansion trim later.
    fetch_k = max(int(k or 5), 8)
    faq_result, kb_result = await asyncio.gather(
        search_faq_index(query, k=fetch_k, tenant_id=tid),
        search_kb_index(query, k=fetch_k, tenant_id=tid),
    )

    topic = _detect_query_topic(entity_text)

    filtered_entity = 0
    faq_chunks = []
    for chunk in faq_result.chunks:
        text = chunk.get("text", "")
        if not text.strip() or chunk.get("score", 0) < FAQ_CONTEXT_MIN_SCORE:
            continue
        if chunk_conflicts(text, None, named, catalog):
            filtered_entity += 1
            continue
        faq_chunks.append({**chunk, "retrieval_source": "tenant_faq"})

    def _accept_kb(rows: List[Dict]) -> List[Dict]:
        nonlocal filtered_entity
        accepted = []
        for chunk in rows:
            text = chunk.get("text", "")
            if not text.strip() or chunk.get("score", 0) < KB_CONTEXT_MIN_SCORE:
                continue
            if chunk_conflicts(text, _chunk_doc_id(chunk), named, catalog):
                filtered_entity += 1
                continue
            accepted.append({**chunk, "retrieval_source": "tenant_kb"})
        return accepted

    kb_chunks = _accept_kb(kb_result.chunks)
    if named and not any(_chunk_doc_id(c) in catalog["doc_entities"] for c in kb_chunks):
        kb_chunks += _accept_kb(_expand_kb_neighbors(_entity_rows_fallback(query, named, catalog, tid), tid))

    if filtered_entity:
        logger.warning(
            "GROUNDED_CONTEXT_FILTERED | entity=%d | entities=%r | query=%r",
            filtered_entity, entity_names, query[:100],
        )

    chunks = _pack_grounded_chunks(
        faq_chunks,
        kb_chunks,
        query=query,
        entities=(named, catalog),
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
        "place_anchor": entity_names[0] if len(entity_names) == 1 else "",
        "place_anchors": entity_names,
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
