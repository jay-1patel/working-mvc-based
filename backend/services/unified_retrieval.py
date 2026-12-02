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

# Context and retrieval limits are environment-configurable so deployments can
# match their model context size without silently cutting through a chunk.
def _positive_int_setting(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("INVALID_INTEGER_SETTING | name=%s | value=%r | default=%s", name, raw, default)
        return default
    if value < 1:
        logger.warning("INVALID_INTEGER_SETTING | name=%s | value=%r | default=%s", name, raw, default)
        return default
    return value


FAQ_RETRIEVAL_TOP_K = _positive_int_setting("FAQ_RETRIEVAL_TOP_K", 50)
FAQ_CONTEXT_K = _positive_int_setting("FAQ_CONTEXT_K", 50)
OLLAMA_NUM_CTX = _positive_int_setting("OLLAMA_NUM_CTX", 8192)
OLLAMA_NUM_PREDICT = _positive_int_setting("OLLAMA_NUM_PREDICT", 1500)
FAQ_PROMPT_TOKEN_RESERVE = _positive_int_setting("FAQ_PROMPT_TOKEN_RESERVE", 3000)

# Confidence thresholds for triggering fallback
PRIMARY_CONFIDENCE_THRESHOLD = 0.30  # Minimum CE score to consider primary sufficient
MIN_RESULTS_REQUIRED = 2  # Minimum number of results needed from primary
MAX_COMBINED_CONTEXT_CHUNKS = _positive_int_setting(
    "FAQ_MAX_COMBINED_CONTEXT_CHUNKS", FAQ_RETRIEVAL_TOP_K * 2
)
def _float_setting(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("INVALID_FLOAT_SETTING | name=%s | value=%r | default=%s", name, raw, default)
        return default


FAQ_CONTEXT_MIN_SCORE = _float_setting("FAQ_CONTEXT_MIN_SCORE", 0.0)
KB_CONTEXT_MIN_SCORE = _float_setting("KB_CONTEXT_MIN_SCORE", 0.0)
MAX_GROUNDED_CONTEXT_CHARS = _positive_int_setting("FAQ_CONTEXT_MAX_CHARS", 12000)
_CONTEXT_SEPARATOR = "\n\n---\n\n"


def _estimate_tokens(text: str) -> int:
    """Conservative rough estimate; provider tokenizers are not available here."""
    value = text or ""
    ascii_chars = sum(ord(char) < 128 for char in value)
    non_ascii_chars = len(value) - ascii_chars
    return (ascii_chars + 2) // 3 + non_ascii_chars


def _is_broad_request(query: str) -> bool:
    return bool(re.search(
        r"\b(all details|full information|full details|complete information|"
        r"complete details|everything about|tell me everything|entire details)\b",
        query or "",
        re.IGNORECASE,
    ))


@dataclass
class RetrievalResult:
    """Result from a retrieval source"""
    source: str  # "faq" or "kb"
    chunks: List[Dict]  # Each: {"text": str, "metadata": dict, "score": float}
    best_score: float


async def search_faq_index(
    query: str,
    k: int = 20,
    tenant_id: Optional[str] = None,
    *,
    include_full_documents: bool = False,
) -> RetrievalResult:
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
        if include_full_documents and results:
            from faq.service import _tenant_matches

            source_scores = {}
            for _, metadata, score in results:
                source_file = (metadata or {}).get("source_file")
                if source_file:
                    source_scores[source_file] = max(source_scores.get(source_file, 0.0), float(score))
            for chunk_text, metadata in zip(faq_index.chunks, faq_index.metadata):
                source_file = (metadata or {}).get("source_file")
                source_score = source_scores.get(source_file)
                if source_score is None or not _tenant_matches(
                    (metadata or {}).get("tenant_id"), tenant_id
                ):
                    continue
                chunks.append({
                    "text": str(chunk_text or "").strip(),
                    "metadata": {**metadata, "full_document": True},
                    "score": source_score,
                })
                best_score = max(best_score, source_score)
            logger.info(
                "FAQ_FULL_DOCUMENTS_LOADED | tenant=%s | files=%d | chunks=%d",
                tenant_id, len(source_scores), len(chunks),
            )
            return RetrievalResult(source="faq", chunks=chunks, best_score=best_score)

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


async def search_kb_index(
    query: str,
    k: int = 20,
    tenant_id: Optional[str] = None,
    *,
    include_full_documents: bool = False,
) -> RetrievalResult:
    """Search KB FAISS index, scoped to one tenant"""
    try:
        from kb.services.rag import search_kb_faiss
        from database import get_db_context

        if not tenant_id:
            return RetrievalResult(source="kb", chunks=[], best_score=0.0)
        hits = search_kb_faiss(query, limit=k, tenant_id=tenant_id)
        if not hits:
            return RetrievalResult(source="kb", chunks=[], best_score=0.0)
        
        chunks = []
        best_score = 0.0
        loaded_doc_ids = set()
        
        for hit in hits:
            score = float(hit.get("score", 0.0))
            doc_id = hit.get("doc_id")
            chunk_index = hit.get("chunk_index")
            
            from db.core import use_mongodb
            if use_mongodb():
                from db.mongo import Repository
                row = Repository("knowledge_base").find_one({"id": doc_id})
                chunks_json = row.get("chunks_json") if row else None
                row_tenant = row.get("tenant_id") if row else None
                source_file = (row.get("title") or row.get("source")) if row else None
            else:
                with get_db_context() as conn:
                    row = conn.execute(
                        "SELECT chunks_json, tenant_id, title, source FROM knowledge_base WHERE id=?", (doc_id,)
                    ).fetchone()
                chunks_json = row[0] if row else None
                row_tenant = row[1] if row else None
                source_file = (row[2] or row[3]) if row else None

            if chunks_json is not None:
                import json as _json
                from shared.tenancy import store
                record = store.get_tenant(str(tenant_id)) if tenant_id else None
                allowed_tenants = {str(tenant_id or ""), str((record or {}).get("id") or ""), str((record or {}).get("slug") or "")}
                if str(row_tenant or "") not in allowed_tenants:
                    logger.warning("KB_TENANT_FILTER_DROPPED | tenant=%s | doc_id=%s", tenant_id, doc_id)
                    continue
                chunks_data = chunks_json if isinstance(chunks_json, list) else _json.loads(chunks_json)
                if include_full_documents:
                    if doc_id in loaded_doc_ids:
                        continue
                    loaded_doc_ids.add(doc_id)
                    for full_chunk_index, full_chunk in enumerate(chunks_data):
                        chunks.append({
                            "text": str(full_chunk or ""),
                            "metadata": {
                                "doc_id": doc_id,
                                "chunk_index": full_chunk_index,
                                "source_file": source_file or doc_id,
                            },
                            "score": score,
                        })
                    best_score = max(best_score, score)
                    continue
                try:
                    resolved_chunk_index = int(chunk_index)
                except (TypeError, ValueError):
                    logger.warning(
                        "KB_CHUNK_INDEX_INVALID | doc_id=%s | chunk_index=%r",
                        doc_id, chunk_index,
                    )
                    continue
                if 0 <= resolved_chunk_index < len(chunks_data):
                    chunk_text = chunks_data[resolved_chunk_index]
                    chunks.append({
                        "text": str(chunk_text or ""),
                        "metadata": {
                            "doc_id": doc_id,
                            "chunk_index": resolved_chunk_index,
                            "source_file": source_file or doc_id,
                        },
                        "score": score
                    })
                    if score > best_score:
                        best_score = score
                else:
                    logger.warning(
                        "KB_CHUNK_INDEX_OUT_OF_RANGE | doc_id=%s | chunk_index=%s | chunk_count=%s",
                        doc_id, resolved_chunk_index, len(chunks_data),
                    )
            else:
                logger.warning("KB_CHUNKS_MISSING | tenant=%s | doc_id=%s", tenant_id, doc_id)
        
        logger.info(f"KB search: {len(chunks)} results, best_score={best_score:.3f}")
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
    """Merge chunks from both sources and sort by score without content-based loss."""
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
    
    all_chunks.sort(key=lambda x: x.get("score", 0), reverse=True)
    if len(all_chunks) > MAX_COMBINED_CONTEXT_CHUNKS:
        logger.warning(
            "UNIFIED_RETRIEVAL_CHUNKS_CAPPED | limit=%d | available=%d | dropped=%d",
            MAX_COMBINED_CONTEXT_CHUNKS,
            len(all_chunks),
            len(all_chunks) - MAX_COMBINED_CONTEXT_CHUNKS,
        )
    return all_chunks[:MAX_COMBINED_CONTEXT_CHUNKS]


def _format_context_chunk(chunk: Dict) -> str:
    source = chunk.get("retrieval_source", "unknown")
    score = chunk.get("score", 0)
    text = chunk.get("text", "")
    metadata = chunk.get("metadata", {})
    source_file = metadata.get("source_file") or metadata.get("doc_id", "tenant data")
    return f"[source={source} | score={score:.3f} | file={source_file}]\n{text}"


def _format_combined_context(chunks: List[Dict]) -> str:
    """Format merged chunks into context string for LLM"""
    return _CONTEXT_SEPARATOR.join(_format_context_chunk(chunk) for chunk in chunks)


def _normalize_match(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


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

    retrieval_k = max(k, FAQ_CONTEXT_K, FAQ_RETRIEVAL_TOP_K)
    broad_request = _is_broad_request(query)
    faq_result, kb_result = await asyncio.gather(
        search_faq_index(
            query,
            k=retrieval_k,
            tenant_id=tid,
            include_full_documents=broad_request,
        ),
        search_kb_index(
            query,
            k=retrieval_k,
            tenant_id=tid,
            include_full_documents=broad_request,
        ),
    )
    try:
        from faq.service import _detect_destination, _is_conflicting_dest_chunk
        target_dest = _detect_destination(query)
    except Exception:
        target_dest = None
        _is_conflicting_dest_chunk = None

    chunks = []
    filtered_empty = 0
    filtered_score = 0
    filtered_destination = 0
    for chunk in faq_result.chunks:
        text = chunk.get("text", "")
        if not text.strip():
            filtered_empty += 1
            continue
        if chunk.get("score", 0) < FAQ_CONTEXT_MIN_SCORE and not chunk.get("metadata", {}).get("full_document"):
            filtered_score += 1
            continue
        if target_dest and _is_conflicting_dest_chunk and _is_conflicting_dest_chunk(text, chunk.get("metadata", {}), target_dest):
            filtered_destination += 1
            continue
        chunks.append({**chunk, "retrieval_source": "tenant_faq"})
    for chunk in kb_result.chunks:
        text = chunk.get("text", "")
        if not text.strip():
            filtered_empty += 1
            continue
        if chunk.get("score", 0) < KB_CONTEXT_MIN_SCORE and not chunk.get("metadata", {}).get("full_document"):
            filtered_score += 1
            continue
        if target_dest and _is_conflicting_dest_chunk and _is_conflicting_dest_chunk(text, chunk.get("metadata", {}), target_dest):
            filtered_destination += 1
            continue
        chunks.append({**chunk, "retrieval_source": "tenant_kb"})
    if filtered_empty or filtered_score or filtered_destination:
        logger.warning(
            "GROUNDED_CONTEXT_FILTERED | empty=%d | score=%d | destination=%d | query=%r",
            filtered_empty, filtered_score, filtered_destination, query[:100],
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

    ranked_chunks = sorted(chunks, key=lambda c: c.get("score", 0), reverse=True)
    context_candidates = []
    if profile_context:
        context_candidates.append((float("inf"), profile_context, "tenant_profile", None))
    context_candidates.extend(
        (
            float(chunk.get("score", 0)),
            _format_context_chunk(chunk),
            chunk["retrieval_source"],
            chunk,
        )
        for chunk in ranked_chunks
    )
    selected_candidates = list(context_candidates)
    dropped_parts = []

    def candidate_context(items):
        return _CONTEXT_SEPARATOR.join(item[1] for item in items)

    def fits_context(items):
        candidate = candidate_context(items)
        total_token_estimate = (
            _estimate_tokens(query)
            + _estimate_tokens(candidate)
            + FAQ_PROMPT_TOKEN_RESERVE
            + OLLAMA_NUM_PREDICT
        )
        return (
            len(candidate) <= MAX_GROUNDED_CONTEXT_CHARS
            and total_token_estimate <= OLLAMA_NUM_CTX
        )

    while selected_candidates and not fits_context(selected_candidates):
        dropped_parts.append(selected_candidates.pop())

    selected_parts = [item[1] for item in selected_candidates]
    selected_chunks = [item[3] for item in selected_candidates if item[3] is not None]

    if dropped_parts:
        logger.warning(
            "GROUNDED_CONTEXT_BUDGET_DROPPED | limit_chars=%d | dropped_chunks=%d | "
            "dropped_chars=%d | dropped_profile=%s | sources=%s",
            MAX_GROUNDED_CONTEXT_CHARS,
            sum(chunk is not None for _, _, _, chunk in dropped_parts),
            sum(len(part) for _, part, _, _ in dropped_parts),
            any(source == "tenant_profile" for _, _, source, _ in dropped_parts),
            sorted({source for _, _, source, _ in dropped_parts}),
        )
    context = _CONTEXT_SEPARATOR.join(selected_parts)
    profile_in_context = bool(profile_context and profile_context in selected_parts)
    context_tokens = _estimate_tokens(context)
    total_token_estimate = (
        _estimate_tokens(query)
        + context_tokens
        + FAQ_PROMPT_TOKEN_RESERVE
        + OLLAMA_NUM_PREDICT
    )
    logger.info(
        "FAQ_CONTEXT_REQUEST | tenant=%s | broad=%s | retrieved_chunks=%d | sent_chunks=%d | "
        "context_chars=%d | estimated_prompt_tokens=%d | num_ctx=%d | dropped_chunks=%d",
        tid,
        broad_request,
        len(faq_result.chunks) + len(kb_result.chunks),
        len(selected_chunks),
        len(context),
        total_token_estimate,
        OLLAMA_NUM_CTX,
        sum(chunk is not None for _, _, _, chunk in dropped_parts),
    )

    accepted_faq = [c for c in selected_chunks if c["retrieval_source"] == "tenant_faq"]
    accepted_kb = [c for c in selected_chunks if c["retrieval_source"] == "tenant_kb"]
    metadata = {
        "tenant_id": tid,
        "sources": (["tenant_profile"] if profile_in_context else [])
        + (["tenant_faq"] if accepted_faq else [])
        + (["tenant_kb"] if accepted_kb else []),
        "faq_count": len(accepted_faq),
        "kb_count": len(accepted_kb),
        "faq_best_score": max((c.get("score", 0) for c in accepted_faq), default=0.0),
        "kb_best_score": max((c.get("score", 0) for c in accepted_kb), default=0.0),
        "faq_best_metadata": accepted_faq[0].get("metadata", {}) if accepted_faq else {},
        "source_hits": [
            {"source": c["retrieval_source"], "score": c.get("score", 0), "metadata": c.get("metadata", {})}
            for c in selected_chunks
        ],
        "dropped_context_chunks": len(dropped_parts),
        "dropped_context_chars": sum(len(part) for _, part, _, _ in dropped_parts),
        "evidence": bool(profile_in_context or accepted_faq or accepted_kb),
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
        tenant_id: Tenant whose content may be retrieved (None → default tenant)
    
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
    retrieval_k = max(k, FAQ_CONTEXT_K, FAQ_RETRIEVAL_TOP_K)
    primary_result = await primary_search(query, k=retrieval_k, tenant_id=tenant_id)
    
    # Step 2: Check if fallback needed
    fallback_triggered = _should_fallback(primary_result)
    
    secondary_result = RetrievalResult(source="secondary", chunks=[], best_score=0.0)
    
    if fallback_triggered:
        # Step 3: Secondary search
        logger.info(f"Triggering fallback search in {'kb' if primary_source == 'faq' else 'faq'}")
        secondary_result = await secondary_search(query, k=retrieval_k, tenant_id=tenant_id)
    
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