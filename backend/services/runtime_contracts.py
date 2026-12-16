"""Internal runtime contracts for the canonical WhatsApp pipeline.

These objects are not public API payloads. Callers keep existing webhook,
panel, and menu response shapes. New runtime stages pass these contracts
between normalize, session, navigation, retrieval, validation, and send.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Optional

InputSource = Literal["whatsapp", "panel", "tester", "poller"]
_SOURCES = {"whatsapp", "panel", "tester", "poller"}


def _clean_source(value: Any) -> InputSource:
    source = str(value or "whatsapp").strip().lower()
    if source not in _SOURCES:
        return "whatsapp"
    return source  # type: ignore[return-value]


def _optional_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


@dataclass
class NormalizedInput:
    source: InputSource
    wa_id: str
    tenant_id: str
    text: str
    button_id: Optional[str] = None
    media: Optional[dict] = None
    language: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_mapping(cls, payload: dict | None) -> "NormalizedInput":
        data = payload or {}
        text = str(data.get("text") or data.get("message") or "").strip()
        button_id = _optional_text(
            data.get("button_id") or data.get("pressed_id") or data.get("id")
        )
        if not button_id and text.lower().startswith(("menu_", "lang_")):
            button_id = text
        media = data.get("media")
        if media is not None and not isinstance(media, dict):
            media = None
        return cls(
            source=_clean_source(data.get("source")),
            wa_id=str(data.get("wa_id") or "").strip(),
            tenant_id=str(data.get("tenant_id") or "").strip(),
            text=text,
            button_id=button_id,
            media=media,
            language=_optional_text(data.get("language") or data.get("lang")),
        )


@dataclass
class SessionContext:
    tenant_id: str
    language: str = "en"
    menu_stack: list[str] = field(default_factory=list)
    active_submenu_id: Optional[str] = None
    last_entity: Optional[str] = None
    last_place: Optional[str] = None
    last_topic: Optional[str] = None
    handover_active: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_mapping(cls, payload: dict | None) -> "SessionContext":
        data = payload or {}
        stack = data.get("menu_stack") or data.get("submenu_stack") or []
        if not isinstance(stack, list):
            stack = []
        language = str(data.get("language") or data.get("preferred_lang") or "en").strip().lower()
        if language not in {"en", "hi", "bn"}:
            language = "en"
        return cls(
            tenant_id=str(data.get("tenant_id") or "").strip(),
            language=language,
            menu_stack=[str(item).strip() for item in stack if str(item).strip()],
            active_submenu_id=_optional_text(data.get("active_submenu_id")),
            last_entity=_optional_text(data.get("last_entity")),
            last_place=_optional_text(data.get("last_place")),
            last_topic=_optional_text(data.get("last_topic")),
            handover_active=bool(data.get("handover_active") or data.get("human_handover")),
        )


@dataclass
class EntityResolution:
    entity: Optional[str] = None
    place: Optional[str] = None
    topic: Optional[str] = None
    source: str = "none"
    needs_clarification: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RuntimeResult:
    route: str
    text: str = ""
    media_url: str = ""
    media_type: str = ""
    interactive: Optional[dict] = None
    evidence: list[dict] = field(default_factory=list)
    trace_id: str = ""
    state_patch: dict = field(default_factory=dict)
    entity: Optional[EntityResolution] = None
    needs_clarification: bool = False

    def to_dict(self) -> dict:
        payload = asdict(self)
        return payload
