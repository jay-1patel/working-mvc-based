"""Nested WhatsApp list menus driven by ``menu.submenus`` / ``opens_submenu``.

Home menu stays flat (``menu.buttons``). Tapping a row with ``opens_submenu``
sends the nested list; leaf rows still use intent answers as usual.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("services.menu_hierarchy")


def _clean_title(text: str) -> str:
    cleaned = re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]",
        "",
        str(text or ""),
    )
    return " ".join(cleaned.strip().lower().split())


def _plain_body(text: str) -> str:
    """Strip WhatsApp markdown that some gateways reject in interactive bodies."""
    return re.sub(r"[*_~`]", "", str(text or "")).strip() or "Choose an option:"


def _submenu_as_text(header: str, rows: list[dict]) -> str:
    """Reliable plain-text submenu when interactive list/buttons fail."""
    lines = [f"*{header}*", ""]
    for i, row in enumerate(rows, 1):
        title = str(row.get("title") or "").strip() or f"Option {i}"
        desc = str(row.get("description") or "").strip()
        lines.append(f"{i}. {title}")
        if desc:
            lines.append(f"   {desc}")
    lines.append("")
    lines.append("Type an option name to continue.")
    return "\n".join(lines)


def _profile(tenant_id: str | None, wa_id: str = ""):
    try:
        from shared.tenancy.loader import get_tenant_profile
        tid = str(tenant_id or "").strip()
        if not tid:
            return None
        return get_tenant_profile(tid)
    except Exception:
        logger.debug("menu_hierarchy profile load failed", exc_info=True)
        return None


def _iter_all_buttons(profile) -> list:
    menu = getattr(profile, "menu", None)
    if menu is None:
        return []
    out = list(getattr(menu, "buttons", None) or [])
    submenus = getattr(menu, "submenus", None) or {}
    if isinstance(submenus, dict):
        for rows in submenus.values():
            out.extend(list(rows or []))
    return out


def _find_button(profile, pressed_id: str = "", message: str = ""):
    raw_id = str(pressed_id or "").strip()
    title = _clean_title(message)
    for b in _iter_all_buttons(profile):
        bid = str(getattr(b, "id", "") or "").strip()
        if raw_id and bid == raw_id:
            return b
    if not title:
        return None
    for b in _iter_all_buttons(profile):
        if _clean_title(getattr(b, "title", "") or "") == title:
            return b
    return None


def resolve_submenu_id(profile, pressed_id: str = "", message: str = "") -> Optional[str]:
    """Return submenu key to open for this tap, or None."""
    btn = _find_button(profile, pressed_id=pressed_id, message=message)
    if btn is None:
        return None
    key = str(getattr(btn, "opens_submenu", None) or "").strip()
    if not key:
        return None
    menu = getattr(profile, "menu", None)
    submenus = getattr(menu, "submenus", None) or {}
    if key not in submenus:
        return None
    return key


async def _deliver_submenu(
    wa_id: str,
    *,
    header: str,
    body: str,
    section_title: str,
    list_rows: list[dict],
    tenant_id: str | None,
    sender,
) -> bool:
    """Send submenu choices: buttons (<=3) -> list -> numbered text."""
    body = _plain_body(body)
    tid = tenant_id

    # <=3 rows: Cloud reply buttons are more reliable than list (#131009).
    if len(list_rows) <= 3:
        buttons = [{"id": r["id"], "title": str(r["title"])[:20]} for r in list_rows]
        try:
            if await sender.send_button_message(wa_id, body, buttons, tenant_id=tid):
                return True
        except Exception:
            logger.exception("submenu buttons failed | wa=%s", wa_id)

    sections = [{"title": (section_title or "Options")[:24], "rows": list_rows}]
    try:
        if await sender.send_list_menu(
            wa_id, header[:60], body, "Options", sections, tenant_id=tid,
        ):
            return True
    except Exception:
        logger.exception("submenu list failed | wa=%s", wa_id)

    # Last resort: plain text (titles remain tappable by typing the name).
    try:
        return bool(
            await sender.send_text_message(
                wa_id, _submenu_as_text(header, list_rows), tenant_id=tid,
            )
        )
    except Exception:
        logger.exception("submenu text fallback failed | wa=%s", wa_id)
        return False


async def handle_submenu_action(
    wa_id: str,
    message: str = "",
    *,
    tenant_id: str | None = None,
    pressed_id: str = "",
) -> Optional[dict[str, Any]]:
    """If the tap opens a nested list, send it and return handled result."""
    profile = _profile(tenant_id, wa_id)
    if profile is None:
        return None
    submenu_id = resolve_submenu_id(profile, pressed_id=pressed_id, message=message)
    if not submenu_id:
        return None

    features = getattr(profile, "features", None)
    try:
        rows = profile.menu.submenu_buttons(submenu_id, features)
    except Exception:
        rows = []
    if not rows:
        return None

    parent = _find_button(profile, pressed_id=pressed_id, message=message)
    header = (getattr(parent, "title", None) or "Options")[:60]
    section_title = (getattr(parent, "section", None) or header or "Options")[:24]
    body = f"Choose an option under {header}:"
    # Prefer localized body when conversation language is set.
    try:
        from services.conversation_language import (
            apply_localized_titles,
            get_preferred_lang,
            ui,
        )
    except ImportError:
        from backend.services.conversation_language import (
            apply_localized_titles,
            get_preferred_lang,
            ui,
        )
    preferred = get_preferred_lang(wa_id, tenant_id or profile.tenant_id)
    if preferred:
        rows = apply_localized_titles(rows, preferred)
        try:
            body = ui("choose_option", preferred)
        except Exception:
            pass

    list_rows = []
    for b in rows[:10]:
        bid = str(getattr(b, "id", "") or "")
        title = str(getattr(b, "title", "") or "")[:24]
        desc = str(getattr(b, "description", "") or "").replace("\u00b7", "-")[:72]
        if not bid or not title:
            continue
        row: dict[str, str] = {"id": bid, "title": title}
        if desc:
            row["description"] = desc
        list_rows.append(row)
    if not list_rows:
        return None

    try:
        try:
            from services import whatsapp_sender as sender
        except ImportError:
            from backend.services import whatsapp_sender as sender
        sent = await _deliver_submenu(
            wa_id,
            header=header,
            body=body,
            section_title=section_title,
            list_rows=list_rows,
            tenant_id=tenant_id or profile.tenant_id,
            sender=sender,
        )
    except Exception:
        logger.exception("submenu send failed | wa=%s submenu=%s", wa_id, submenu_id)
        return None

    if not sent:
        logger.error("submenu deliver failed | wa=%s submenu=%s", wa_id, submenu_id)
        return None

    return {
        "handled": True,
        "action": "submenu",
        "submenu_id": submenu_id,
        "trigger": pressed_id or message,
    }
