"""Canonical runtime adapter.

One front door for normalize -> session -> entity resolution -> existing
handlers. Live webhook/poller traffic stays on the current path while
``CANONICAL_RUNTIME_ENABLED`` is false. This module can be called directly
by tests and, later, by shadow mode.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any, Iterable, Optional

from services.runtime_contracts import (
    EntityResolution,
    NormalizedInput,
    RuntimeResult,
    SessionContext,
)

logger = logging.getLogger("canonical_runtime")

_QUESTION_CUES = re.compile(
    r"^(what|where|when|why|which|who|how|are|is|can|could|do|does|did|"
    r"tell|suggest|list|show|give|need|want)\b",
    re.IGNORECASE,
)
_ANAPHORA = {"it", "its", "this", "that", "these", "those", "them", "they"}
_TOPIC_PATTERNS = (
    ("darshan", re.compile(r"\b(temple\s+darshan|darshan|arti|aarti)\b", re.I)),
    ("history", re.compile(r"\bhistor(y|ies)\b", re.I)),
    ("travel", re.compile(r"\b(altitude|distance|travel|reach|route)\b", re.I)),
    ("emergency", re.compile(r"\b(emergency|helpline|phone|contact)\b", re.I)),
    ("guide", re.compile(r"\b(spiritual\s+guide|guide)\b", re.I)),
    ("stay", re.compile(r"\b(stay|accommodation|hotel)\b", re.I)),
)


def canonical_runtime_enabled() -> bool:
    raw = str(os.getenv("CANONICAL_RUNTIME_ENABLED", "false") or "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def canonical_runtime_shadow() -> bool:
    raw = str(os.getenv("CANONICAL_RUNTIME_SHADOW", "false") or "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def normalize_input(payload: dict | NormalizedInput | None, **overrides: Any) -> NormalizedInput:
    if isinstance(payload, NormalizedInput):
        data = payload.to_dict()
    else:
        data = dict(payload or {})
    data.update({k: v for k, v in overrides.items() if v is not None})
    return NormalizedInput.from_mapping(data)


def _topic_suffixes() -> frozenset[str]:
    try:
        from services.menu_hierarchy import _TOPIC_LEAF_SUFFIXES
        return _TOPIC_LEAF_SUFFIXES
    except Exception:
        return frozenset({
            "guide", "darshan", "arti", "darshan_arti", "stay", "travel", "reach",
            "bathing", "calendar", "emergency", "history", "nearby", "prasad",
            "senior", "overview",
        })


def entity_key_from_menu_id(menu_id: str | None) -> str:
    key = str(menu_id or "").strip().lower()
    if key.startswith("lang_") or key in {"menu_change_language", "change_language"}:
        return ""
    if key.startswith("menu_"):
        key = key[5:]
    if not key or key in {"back", "back_parent", "main", "start", "change_language"}:
        return ""
    for suffix in sorted(_topic_suffixes(), key=len, reverse=True):
        token = f"_{suffix}"
        if key.endswith(token):
            return key[: -len(token)]
    return key


def topic_from_menu_id(menu_id: str | None) -> str:
    key = str(menu_id or "").strip().lower()
    if key.startswith("menu_"):
        key = key[5:]
    for suffix in sorted(_topic_suffixes(), key=len, reverse=True):
        if key.endswith(f"_{suffix}"):
            return "darshan" if suffix in {"darshan", "arti", "darshan_arti"} else suffix
    return ""


def topic_from_text(text: str | None) -> str:
    raw = str(text or "")
    for topic, pattern in _TOPIC_PATTERNS:
        if pattern.search(raw):
            return topic
    return ""


def _normalize_phrase(value: str) -> str:
    cleaned = re.sub(r"[_-]+", " ", str(value or "").lower())
    cleaned = re.sub(r"[^\w\s]", " ", cleaned, flags=re.UNICODE)
    return " ".join(cleaned.split())


def _catalog_entries(catalog: Iterable[dict] | None) -> list[dict]:
    entries = []
    for item in catalog or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        label = str(item.get("label") or item.get("place") or key).strip()
        aliases = [str(a).strip() for a in (item.get("aliases") or []) if str(a).strip()]
        if label:
            aliases.append(label)
        if key:
            aliases.append(key.replace("_", " "))
        phrases = []
        seen = set()
        for alias in aliases:
            phrase = _normalize_phrase(alias)
            if phrase and phrase not in seen:
                seen.add(phrase)
                phrases.append(phrase)
        if key and phrases:
            entries.append({"key": key, "label": label or key, "phrases": phrases})
    return entries


def _unique_place_phrases(entries: list[dict]) -> dict[str, set[str]]:
    """Phrases that identify exactly one place.

    Shared topic titles such as History or Emergency are attached to many
    places. Those labels are not place names and must not make a follow-up
    look ambiguous.
    """
    owners: dict[str, set[str]] = {}
    for entry in entries:
        for phrase in entry["phrases"]:
            owners.setdefault(phrase, set()).add(entry["key"])
    return {phrase: keys for phrase, keys in owners.items() if len(keys) == 1}


def named_entities_in_text(text: str, catalog: Iterable[dict] | None) -> list[dict]:
    haystack = f" {_normalize_phrase(text)} "
    entries = _catalog_entries(catalog)
    unique_phrases = _unique_place_phrases(entries)
    hits = []
    for entry in entries:
        best = ""
        for phrase in entry["phrases"]:
            if len(phrase) < 3 or phrase not in unique_phrases:
                continue
            if f" {phrase} " in haystack and len(phrase) > len(best):
                best = phrase
        if best:
            hits.append({**entry, "matched": best})
    hits.sort(key=lambda item: len(item["matched"]), reverse=True)
    unique = []
    seen = set()
    for hit in hits:
        if hit["key"] in seen:
            continue
        seen.add(hit["key"])
        unique.append(hit)
    return unique


def _lookup_entity(key_or_label: str | None, catalog: Iterable[dict] | None) -> Optional[dict]:
    needle = _normalize_phrase(key_or_label or "")
    if not needle:
        return None
    entries = _catalog_entries(catalog)
    for entry in entries:
        if needle == _normalize_phrase(entry["key"]) or needle in entry["phrases"]:
            return entry
    for entry in entries:
        if any(needle in phrase or phrase in needle for phrase in entry["phrases"] if len(phrase) >= 3):
            return entry
    if not entries and key_or_label:
        label = str(key_or_label).replace("_", " ").strip()
        return {"key": str(key_or_label).strip(), "label": label, "phrases": [_normalize_phrase(label)]}
    return None


def _is_question_like(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw or raw.lower().startswith(("menu_", "lang_")):
        return False
    if "?" in raw or len(raw.split()) >= 6:
        return True
    return bool(_QUESTION_CUES.match(raw))


def _needs_entity(text: str) -> bool:
    words = set(re.findall(r"\b\w+\b", str(text or "").lower()))
    if words & _ANAPHORA:
        return True
    return _is_question_like(text)


def resolve_entity(
    incoming: NormalizedInput,
    session: SessionContext,
    *,
    catalog: Iterable[dict] | None = None,
    history: Iterable[dict] | None = None,
) -> EntityResolution:
    """Resolve place/entity with the canonical priority order.

    1. Explicit entity in the current message
    2. Explicit menu selection
    3. Current submenu entity
    4. last_entity from the session
    5. Recent history only as a final fallback
    """
    topic = topic_from_text(incoming.text) or topic_from_menu_id(incoming.button_id) or (session.last_topic or "")
    button = str(incoming.button_id or "").strip().lower()
    # Language picks are not places, even when a submenu is still open.
    if button.startswith("lang_") or button in {"menu_change_language", "change_language"}:
        return EntityResolution(topic=topic or None, source="none")

    named = named_entities_in_text(incoming.text, catalog)
    if len(named) > 1:
        return EntityResolution(
            topic=topic or None,
            source="ambiguous_message",
            needs_clarification=True,
        )
    if len(named) == 1:
        hit = named[0]
        return EntityResolution(
            entity=hit["key"],
            place=hit["label"],
            topic=topic or None,
            source="message",
        )

    menu_key = entity_key_from_menu_id(incoming.button_id or "")
    if menu_key:
        hit = _lookup_entity(menu_key, catalog)
        if hit:
            return EntityResolution(
                entity=hit["key"],
                place=hit["label"],
                topic=topic or topic_from_menu_id(incoming.button_id) or None,
                source="menu",
            )

    # Current submenu is the place context for follow-ups and for menu_back,
    # which reopens that submenu.
    submenu_key = entity_key_from_menu_id(session.active_submenu_id or "")
    if submenu_key:
        hit = _lookup_entity(submenu_key, catalog)
        if hit:
            return EntityResolution(
                entity=hit["key"],
                place=hit["label"],
                topic=topic or None,
                source="submenu",
            )

    if session.last_entity and _needs_entity(incoming.text):
        hit = _lookup_entity(session.last_entity, catalog) or _lookup_entity(session.last_place, catalog)
        if hit:
            return EntityResolution(
                entity=hit["key"],
                place=session.last_place or hit["label"],
                topic=topic or session.last_topic,
                source="session",
            )

    for turn in reversed(list(history or [])):
        user_text = ""
        if isinstance(turn, dict):
            user_text = str(turn.get("user") or turn.get("text") or turn.get("message") or "")
        else:
            user_text = str(turn or "")
        hist_hits = named_entities_in_text(user_text, catalog)
        if len(hist_hits) == 1 and _needs_entity(incoming.text):
            hit = hist_hits[0]
            return EntityResolution(
                entity=hit["key"],
                place=hit["label"],
                topic=topic or None,
                source="history",
            )

    clarify = _needs_entity(incoming.text) and not incoming.button_id
    return EntityResolution(
        topic=topic or None,
        source="none",
        needs_clarification=clarify,
    )


def load_session_context(wa_id: str, tenant_id: str) -> SessionContext:
    row = {}
    try:
        from db.state import get_user_state
        row = get_user_state(wa_id, tenant_id=tenant_id) or {}
    except Exception:
        logger.debug("session load skipped | wa=%s", wa_id, exc_info=True)
        row = {}
    ctx = row.get("context_json") if isinstance(row.get("context_json"), dict) else {}
    payload = {
        "tenant_id": tenant_id or row.get("tenant_id") or "",
        "language": ctx.get("preferred_lang") or row.get("lang") or "en",
        "preferred_lang": ctx.get("preferred_lang"),
        "menu_stack": ctx.get("submenu_stack") or [],
        "active_submenu_id": ctx.get("active_submenu_id"),
        "last_entity": ctx.get("last_entity"),
        "last_place": ctx.get("last_place"),
        "last_topic": ctx.get("last_topic"),
        "human_handover": row.get("human_handover"),
    }
    return SessionContext.from_mapping(payload)


def remember_entity_state(
    wa_id: str,
    tenant_id: str,
    resolution: EntityResolution,
) -> dict:
    patch = {}
    if resolution.entity:
        patch["last_entity"] = resolution.entity
    if resolution.place:
        patch["last_place"] = resolution.place
    if resolution.topic:
        patch["last_topic"] = resolution.topic
    if not patch or not wa_id:
        return patch
    try:
        from db.state import set_entity_context
        set_entity_context(wa_id, patch, tenant_id=tenant_id)
    except Exception:
        logger.debug("entity state save skipped | wa=%s", wa_id, exc_info=True)
    return patch


def _result_from_orchestrator(
    outcome: dict,
    *,
    resolution: EntityResolution,
    trace_id: str,
    state_patch: dict,
) -> RuntimeResult:
    messages = outcome.get("messages") or []
    texts = []
    media_url = ""
    media_type = ""
    interactive = None
    for msg in messages:
        if not isinstance(msg, dict):
            if msg:
                texts.append(str(msg))
            continue
        kind = str(msg.get("type") or "text")
        if kind == "text" and msg.get("text"):
            texts.append(str(msg.get("text")))
        if msg.get("media_url") and not media_url:
            media_url = str(msg.get("media_url") or "")
            media_type = str(msg.get("media_type") or msg.get("type") or "")
        if kind in {"buttons", "list", "interactive"} and interactive is None:
            interactive = msg
    route = "handover" if outcome.get("human_handover") else str(outcome.get("status") or "processed")
    if resolution.needs_clarification and not texts:
        route = "clarify"
    return RuntimeResult(
        route=route,
        text="\n\n".join(texts).strip(),
        media_url=media_url,
        media_type=media_type,
        interactive=interactive,
        evidence=[],
        trace_id=trace_id,
        state_patch=state_patch,
        entity=resolution,
        needs_clarification=resolution.needs_clarification,
    )


async def run_canonical_runtime(
    payload: dict | NormalizedInput,
    *,
    catalog: Iterable[dict] | None = None,
    history: Iterable[dict] | None = None,
    persist_entity: bool = False,
    delegate: bool = True,
    force: bool = False,
) -> RuntimeResult:
    """Run the canonical front door and return a RuntimeResult.

    When the feature flag is off, callers must pass ``force=True`` to execute.
    Delegation calls the existing orchestrator in capture-only mode and does
    not send WhatsApp messages.
    """
    trace_id = uuid.uuid4().hex
    if not force and not canonical_runtime_enabled():
        return RuntimeResult(route="disabled", trace_id=trace_id)

    incoming = normalize_input(payload)
    session = load_session_context(incoming.wa_id, incoming.tenant_id)
    if incoming.language:
        session.language = incoming.language
    resolution = resolve_entity(incoming, session, catalog=catalog, history=history)
    state_patch = {
        "last_entity": resolution.entity,
        "last_place": resolution.place,
        "last_topic": resolution.topic,
        "entity_source": resolution.source,
    }
    if persist_entity and resolution.entity:
        remember_entity_state(incoming.wa_id, incoming.tenant_id, resolution)

    if resolution.needs_clarification and not delegate:
        return RuntimeResult(
            route="clarify",
            text="Which place or package should I use for that question?",
            trace_id=trace_id,
            state_patch=state_patch,
            entity=resolution,
            needs_clarification=True,
        )

    if not delegate:
        route = "menu" if incoming.button_id else "faq"
        return RuntimeResult(
            route=route,
            trace_id=trace_id,
            state_patch=state_patch,
            entity=resolution,
            needs_clarification=resolution.needs_clarification,
        )

    from services.orchestrator import process_incoming_message

    message = incoming.button_id or incoming.text
    outcome = await process_incoming_message(
        incoming.wa_id,
        message,
        capture_only=True,
        tenant_id=incoming.tenant_id or None,
    )
    return _result_from_orchestrator(
        outcome or {},
        resolution=resolution,
        trace_id=trace_id,
        state_patch=state_patch,
    )


_TESTER_SOURCES = {"tester", "simulator"}


def shadow_compare_enabled(source: str | None) -> bool:
    """Shadow compare runs only for tester/simulator requests.

    Live webhook, poller, and panel traffic stay off even if an env flag is set.
    ``CANONICAL_RUNTIME_ENABLED`` is not consulted here and must remain false
    until production rollout.
    """
    return str(source or "").strip().lower() in _TESTER_SOURCES


def catalog_for_tenant(tenant_id: str | None) -> list[dict]:
    """Build a tenant-local entity catalog for shadow comparison."""
    entries: dict[str, dict] = {}

    def _add(key: str, label: str, aliases: list[str] | None = None) -> None:
        clean_key = str(key or "").strip()
        clean_label = str(label or clean_key).strip()
        if not clean_key or not clean_label:
            return
        current = entries.get(clean_key) or {"key": clean_key, "label": clean_label, "aliases": []}
        for alias in [clean_label, clean_key.replace("_", " "), *(aliases or [])]:
            text = str(alias or "").strip()
            if text and text not in current["aliases"]:
                current["aliases"].append(text)
        if clean_label and len(clean_label) >= len(str(current.get("label") or "")):
            current["label"] = clean_label
        entries[clean_key] = current

    try:
        spiritual = False
        if tenant_id:
            from shared.tenancy import store as tenancy_store
            row = tenancy_store.get_tenant(tenant_id) or {}
            spiritual = str(row.get("vertical") or "").strip().lower() == "spiritual" or str(tenant_id).strip().lower() in {
                "spiritual", "temple", "aastha",
            }
        if spiritual:
            # Import the place map only when needed. faq.service loads models.
            from faq.service import _SPIRITUAL_PLACE_QUERY
            for key, query in _SPIRITUAL_PLACE_QUERY.items():
                words = str(query or "").split()
                label = " ".join(words[:2]) if len(words) >= 2 else (query or key)
                _add(key, label, [query, key.replace("_", " ")])
    except Exception:
        logger.debug("spiritual catalog skipped | tenant=%s", tenant_id, exc_info=True)

    try:
        from shared.tenancy.loader import get_tenant_profile
        profile = get_tenant_profile(tenant_id) if tenant_id else None
        menu = getattr(profile, "menu", None)
        buttons = list(getattr(menu, "buttons", None) or [])
        submenus = getattr(menu, "submenus", None) or {}
        if isinstance(submenus, dict):
            for rows in submenus.values():
                buttons.extend(list(rows or []))
        for button in buttons:
            opens = str(getattr(button, "opens_submenu", "") or "").strip()
            bid = str(getattr(button, "id", "") or "").strip()
            title = str(getattr(button, "title", "") or "").strip()
            raw_id = (opens or bid).lower()
            if raw_id.startswith("lang_") or raw_id in {"menu_change_language", "change_language"}:
                continue
            key = entity_key_from_menu_id(opens or bid)
            if key and title:
                _add(key, title, [bid, opens])
    except Exception:
        logger.debug("profile catalog skipped | tenant=%s", tenant_id, exc_info=True)

    return list(entries.values())


def extract_reply_view(outcome: dict | None) -> dict:
    """Normalize captured simulator/orchestrator messages for comparison."""
    messages = list((outcome or {}).get("messages") or [])
    texts: list[str] = []
    media_url = ""
    media_type = ""
    caption = ""
    interactive = None
    for msg in messages:
        if not isinstance(msg, dict):
            if msg:
                texts.append(str(msg))
            continue
        kind = str(msg.get("type") or msg.get("kind") or "text")
        if kind == "text" and msg.get("text"):
            texts.append(str(msg.get("text")))
        if kind in {"buttons", "list", "interactive", "cta_url"}:
            body = msg.get("text") or msg.get("body") or ""
            if body:
                texts.append(str(body))
            if interactive is None:
                interactive = msg
        url = str(msg.get("media_url") or msg.get("image_url") or "").strip()
        if url and not media_url:
            media_url = url
            media_type = str(msg.get("media_type") or kind or "").strip()
            caption = str(msg.get("caption") or msg.get("text") or "").strip()
        if kind in {"image", "document", "video", "audio"} and not media_type:
            media_type = kind
            caption = caption or str(msg.get("caption") or msg.get("text") or "").strip()
    return {
        "text": "\n\n".join(part.strip() for part in texts if str(part).strip()).strip(),
        "media_url": media_url,
        "media_type": media_type,
        "caption": caption,
        "interactive": interactive,
    }


def infer_route(incoming: NormalizedInput, outcome: dict | None, resolution: EntityResolution | None = None) -> str:
    if (outcome or {}).get("human_handover"):
        return "handover"
    button = str(incoming.button_id or "").strip().lower()
    if button.startswith("lang_") or button == "menu_change_language":
        return "language"
    view = extract_reply_view(outcome)
    if incoming.media or view["media_url"]:
        return "media"
    if resolution and resolution.needs_clarification and not button.startswith("menu_"):
        return "clarify"
    if button.startswith("menu_") or view["interactive"] is not None:
        return "menu"
    if _needs_entity(incoming.text) or _is_question_like(incoming.text):
        return "faq"
    return str((outcome or {}).get("status") or "processed")


def infer_legacy_entity(
    incoming: NormalizedInput,
    session_before: SessionContext,
    session_after: SessionContext,
    catalog: list[dict] | None,
) -> EntityResolution:
    """Infer the place the current runtime most likely used."""
    topic = topic_from_text(incoming.text) or topic_from_menu_id(incoming.button_id) or None
    button = str(incoming.button_id or "").strip().lower()
    if button.startswith("lang_") or button in {"menu_change_language", "change_language"}:
        return EntityResolution(topic=topic, source="none")
    named = named_entities_in_text(incoming.text, catalog)
    if len(named) == 1:
        hit = named[0]
        return EntityResolution(entity=hit["key"], place=hit["label"], topic=topic, source="message")
    menu_key = entity_key_from_menu_id(incoming.button_id or "")
    if menu_key:
        hit = _lookup_entity(menu_key, catalog)
        if hit:
            return EntityResolution(
                entity=hit["key"],
                place=hit["label"],
                topic=topic or topic_from_menu_id(incoming.button_id) or None,
                source="menu",
            )
    # menu_back reopens the active submenu, so the place stays that submenu
    # even though the tap itself is not a question.
    for session, source in ((session_after, "submenu"), (session_before, "submenu")):
        key = entity_key_from_menu_id(session.active_submenu_id or "")
        hit = _lookup_entity(key, catalog) if key else None
        if hit:
            return EntityResolution(entity=hit["key"], place=hit["label"], topic=topic, source=source)
    if _needs_entity(incoming.text) and session_before.last_entity:
        hit = _lookup_entity(session_before.last_entity, catalog)
        if hit:
            return EntityResolution(
                entity=hit["key"],
                place=session_before.last_place or hit["label"],
                topic=topic or session_before.last_topic,
                source="session",
            )
    return EntityResolution(topic=topic, source="none")


def _norm_cmp(value: Any) -> str:
    return " ".join(str(value or "").split()).strip().lower()


def compare_shadow_views(legacy: dict, canonical: dict) -> list[dict]:
    mismatches = []
    for field in ("route", "entity", "answer", "media_url", "media_type", "caption"):
        left = legacy.get(field)
        right = canonical.get(field)
        if field == "answer":
            same = _norm_cmp(left) == _norm_cmp(right)
        else:
            same = _norm_cmp(left) == _norm_cmp(right)
        if not same:
            mismatches.append({"field": field, "legacy": left, "canonical": right})
    legacy_state = legacy.get("state") or {}
    canonical_state = canonical.get("state") or {}
    for field in ("new_state", "language", "active_submenu_id", "entity"):
        if _norm_cmp(legacy_state.get(field)) != _norm_cmp(canonical_state.get(field)):
            mismatches.append({
                "field": f"state.{field}",
                "legacy": legacy_state.get(field),
                "canonical": canonical_state.get(field),
            })
    return mismatches


def build_tester_shadow(
    *,
    source: str,
    wa_id: str,
    tenant_id: str | None,
    message: str,
    legacy_result: dict,
    session_before: SessionContext | None = None,
    media: dict | None = None,
    catalog: list[dict] | None = None,
) -> dict | None:
    """Compare legacy simulator output with the canonical view.

    This never re-runs the orchestrator and never sends WhatsApp messages.
    The simulator keeps returning the legacy reply.
    """
    if not shadow_compare_enabled(source):
        return None
    if canonical_runtime_enabled():
        logger.warning("CANONICAL_RUNTIME_ENABLED is true; tester shadow still returns the legacy reply")

    incoming = normalize_input({
        "source": "tester",
        "wa_id": wa_id,
        "tenant_id": tenant_id or "",
        "text": message,
        "media": media,
    })
    before = session_before or load_session_context(wa_id, tenant_id or "")
    after = load_session_context(wa_id, tenant_id or before.tenant_id)
    local_catalog = catalog if catalog is not None else catalog_for_tenant(tenant_id or before.tenant_id)
    canonical_entity = resolve_entity(incoming, before, catalog=local_catalog)
    legacy_entity = infer_legacy_entity(incoming, before, after, local_catalog)
    view = extract_reply_view(legacy_result)
    if incoming.media and not view["media_url"]:
        view["media_url"] = str(incoming.media.get("url") or incoming.media.get("media_url") or "")
        view["media_type"] = str(incoming.media.get("type") or incoming.media.get("media_type") or "")
        view["caption"] = str(incoming.media.get("caption") or incoming.text or "")

    legacy_route = infer_route(incoming, legacy_result, None)
    canonical_route = infer_route(incoming, legacy_result, canonical_entity)
    # Canonical is not generating a separate customer reply yet. Shadow keeps
    # the legacy answer/media and compares route, entity, and state.
    legacy_view = {
        "route": legacy_route,
        "entity": legacy_entity.entity,
        "answer": view["text"],
        "media_url": view["media_url"],
        "media_type": view["media_type"],
        "caption": view["caption"],
        "state": {
            "new_state": (legacy_result or {}).get("new_state"),
            "language": after.language,
            "active_submenu_id": after.active_submenu_id,
            "entity": legacy_entity.entity,
        },
    }
    canonical_view = {
        "route": canonical_route,
        "entity": canonical_entity.entity,
        "answer": view["text"],
        "media_url": view["media_url"],
        "media_type": view["media_type"],
        "caption": view["caption"],
        "state": {
            "new_state": (legacy_result or {}).get("new_state"),
            "language": after.language,
            "active_submenu_id": after.active_submenu_id,
            "entity": canonical_entity.entity,
        },
        "entity_source": canonical_entity.source,
        "needs_clarification": canonical_entity.needs_clarification,
        "place": canonical_entity.place,
        "topic": canonical_entity.topic,
    }
    mismatches = compare_shadow_views(legacy_view, canonical_view)
    report = {
        "enabled": False,
        "shadow": True,
        "source": "tester",
        "trace_id": uuid.uuid4().hex,
        "legacy": legacy_view,
        "canonical": canonical_view,
        "mismatches": mismatches,
        "match": not mismatches,
    }
    logger.info(
        "CANONICAL_SHADOW | wa=%s | tenant=%s | match=%s | mismatches=%s | legacy_entity=%s | canonical_entity=%s",
        wa_id,
        tenant_id,
        report["match"],
        len(mismatches),
        legacy_entity.entity,
        canonical_entity.entity,
    )
    return report
