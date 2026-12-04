"""Nested WhatsApp list menus driven by ``menu.submenus`` / ``opens_submenu``.

Home menu stays flat (``menu.buttons``). Tapping a row with ``opens_submenu``
sends the nested list; leaf rows still use intent answers as usual.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("services.menu_hierarchy")

# Last opened nested list — used so shared topic titles ("Spiritual Guide")
# resolve to the place the user is actually browsing (Gangasagar vs Kumbh).
ACTIVE_SUBMENU_KEY = "active_submenu_id"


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


def _submenu_buttons(profile, submenu_id: str) -> list:
    key = str(submenu_id or "").strip()
    if not key:
        return []
    menu = getattr(profile, "menu", None)
    submenus = getattr(menu, "submenus", None) or {}
    if not isinstance(submenus, dict):
        return []
    return list(submenus.get(key) or [])


def get_active_submenu(wa_id: str, tenant_id: str | None = None) -> str:
    if not wa_id:
        return ""
    try:
        from database import get_user_state
        row = get_user_state(wa_id, tenant_id=tenant_id) or {}
        ctx = row.get("context_json") if isinstance(row.get("context_json"), dict) else {}
        return str(ctx.get(ACTIVE_SUBMENU_KEY) or "").strip()
    except Exception:
        logger.debug("active submenu load failed", exc_info=True)
        return ""


def set_active_submenu(
    wa_id: str,
    submenu_id: str,
    *,
    tenant_id: str | None = None,
) -> None:
    key = str(submenu_id or "").strip()
    if not wa_id or not key:
        return
    try:
        from database import update_user_context
        update_user_context(wa_id, {ACTIVE_SUBMENU_KEY: key}, tenant_id=tenant_id)
    except Exception:
        logger.debug("active submenu save failed", exc_info=True)


def _title_aliases(button_id: str, button_title: str) -> set[str]:
    """English + localized titles (WhatsApp truncates list titles to 20 chars)."""
    aliases: set[str] = set()
    for raw in (button_title, button_id):
        cleaned = _clean_title(raw)
        if cleaned:
            aliases.add(cleaned)
            aliases.add(cleaned[:20])
    try:
        try:
            from services.conversation_language import SUPPORTED_LANGS, localized_menu_title
        except ImportError:
            from backend.services.conversation_language import (
                SUPPORTED_LANGS,
                localized_menu_title,
            )
        for code in SUPPORTED_LANGS:
            loc = localized_menu_title(button_id, code, button_title or "")
            cleaned = _clean_title(loc)
            if cleaned:
                aliases.add(cleaned)
                aliases.add(cleaned[:20])
    except Exception:
        logger.debug("localized title alias lookup failed", exc_info=True)
    return {a for a in aliases if a}


def _match_button_by_title(buttons: list, title: str):
    if not title:
        return None
    for b in buttons or []:
        bid = str(getattr(b, "id", "") or "").strip()
        if bid and _clean_title(bid) == title:
            return b
    for b in buttons or []:
        bid = str(getattr(b, "id", "") or "").strip()
        btitle = str(getattr(b, "title", "") or "")
        if title in _title_aliases(bid, btitle):
            return b
    return None


def _find_button(
    profile,
    pressed_id: str = "",
    message: str = "",
    *,
    prefer_submenu: str = "",
):
    raw_id = str(pressed_id or "").strip()
    title = _clean_title(message)
    for b in _iter_all_buttons(profile):
        bid = str(getattr(b, "id", "") or "").strip()
        if raw_id and bid == raw_id:
            return b
    if not title:
        return None
    # Shared topic titles (Spiritual Guide / Temple Darshan / …) exist under
    # every mela. Prefer the submenu the user currently has open.
    prefer = str(prefer_submenu or "").strip()
    if prefer:
        scoped = _match_button_by_title(_submenu_buttons(profile, prefer), title)
        if scoped is not None:
            return scoped
    return _match_button_by_title(_iter_all_buttons(profile), title)


# Post-answer follow-up chip: "Back to Menu" re-opens the last submenu.
_BACK_MENU_TITLES = frozenset({"menu_back", "back to menu"})


def _is_back_to_menu_tap(pressed_id: str, message: str) -> bool:
    """True for the ``menu_back`` follow-up button (any language title)."""
    if str(pressed_id or "").strip().lower() == "menu_back":
        return True
    title = _clean_title(message)
    if not title:
        return False
    if title in _BACK_MENU_TITLES:
        return True
    try:
        try:
            from services.conversation_language import (
                SUPPORTED_LANGS,
                localized_menu_title,
            )
        except ImportError:
            from backend.services.conversation_language import (
                SUPPORTED_LANGS,
                localized_menu_title,
            )
        for code in SUPPORTED_LANGS:
            if title == _clean_title(localized_menu_title("menu_back", code, "")):
                return True
    except Exception:
        logger.debug("back-to-menu title alias lookup failed", exc_info=True)
    return False


def resolve_button_id(
    tenant_id: str | None,
    message: str = "",
    *,
    pressed_id: str = "",
    wa_id: str = "",
) -> str:
    """Map a Send2 list/button title (any language) to the stable ``menu_*`` id."""
    profile = _profile(tenant_id)
    if profile is None:
        return ""
    prefer = get_active_submenu(wa_id, tenant_id) if wa_id else ""
    btn = _find_button(
        profile,
        pressed_id=pressed_id,
        message=message,
        prefer_submenu=prefer,
    )
    if btn is None:
        return ""
    return str(getattr(btn, "id", "") or "").strip()

def resolve_submenu_id(
    profile,
    pressed_id: str = "",
    message: str = "",
    *,
    prefer_submenu: str = "",
) -> Optional[str]:
    """Return submenu key to open for this tap, or None."""
    btn = _find_button(
        profile,
        pressed_id=pressed_id,
        message=message,
        prefer_submenu=prefer_submenu,
    )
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


_LIST_ROW_LIMIT = 10  # WhatsApp interactive list hard cap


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
    """Send submenu choices: buttons (<=3) -> list (batched by 10) -> text."""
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

    # WhatsApp allows max 10 rows per list — send remaining in follow-up lists
    # (e.g. 12 Jyotirlingas → first 10, then last 2).
    batches = [
        list_rows[i : i + _LIST_ROW_LIMIT]
        for i in range(0, len(list_rows), _LIST_ROW_LIMIT)
    ] or [[]]
    any_sent = False
    for index, batch in enumerate(batches):
        if not batch:
            continue
        batch_header = header if index == 0 else f"More · {header}"
        batch_body = body if index == 0 else f"More options under {header}:"
        section = (section_title if index == 0 else "More")[:24]
        sections = [{"title": section or "Options", "rows": batch}]
        try:
            ok = await sender.send_list_menu(
                wa_id,
                batch_header[:60],
                batch_body,
                "Options",
                sections,
                tenant_id=tid,
            )
            if ok:
                any_sent = True
                continue
        except Exception:
            logger.exception(
                "submenu list failed | wa=%s | batch=%s/%s",
                wa_id, index + 1, len(batches),
            )

        # Fall back to text for this batch only.
        try:
            label = header if index == 0 else f"More · {header}"
            if await sender.send_text_message(
                wa_id, _submenu_as_text(label, batch), tenant_id=tid,
            ):
                any_sent = True
        except Exception:
            logger.exception("submenu text fallback failed | wa=%s", wa_id)

    return any_sent


async def _deliver_home_menu(
    wa_id: str,
    profile,
    tenant_id: str | None,
) -> Optional[dict[str, Any]]:
    """Send the flat home menu (used by "Back to Menu" with no history)."""
    menu = getattr(profile, "menu", None)
    rows_src = [
        b for b in (getattr(menu, "buttons", None) or [])
        if getattr(b, "enabled", True)
    ]
    list_rows: list[dict] = []
    for b in rows_src:
        bid = str(getattr(b, "id", "") or "")
        title = str(getattr(b, "title", "") or "")[:24]
        if not bid or not title:
            continue
        row: dict[str, str] = {"id": bid, "title": title}
        desc = str(getattr(b, "description", "") or "").replace("\u00b7", "-")[:72]
        if desc:
            row["description"] = desc
        list_rows.append(row)
    if not list_rows:
        return None

    header = "Menu"
    body = str(getattr(menu, "body", "") or "Choose an option:")
    try:
        try:
            from services.conversation_language import (
                apply_localized_titles,
                get_preferred_lang,
                localized_menu_title,
                ui,
            )
        except ImportError:
            from backend.services.conversation_language import (
                apply_localized_titles,
                get_preferred_lang,
                localized_menu_title,
                ui,
            )
        preferred = get_preferred_lang(
            wa_id, tenant_id or getattr(profile, "tenant_id", None),
        )
        if preferred:
            header = localized_menu_title("main_menu", preferred, header)[:60]
            body = ui("choose_option", preferred)
            list_rows = apply_localized_titles(list_rows, preferred)
    except Exception:
        logger.debug("home menu localize failed", exc_info=True)

    try:
        try:
            from services import whatsapp_sender as sender
        except ImportError:
            from backend.services import whatsapp_sender as sender
        sent = await _deliver_submenu(
            wa_id,
            header=header,
            body=body,
            section_title="Options",
            list_rows=list_rows,
            tenant_id=tenant_id or getattr(profile, "tenant_id", None),
            sender=sender,
        )
    except Exception:
        logger.exception("home menu send failed | wa=%s", wa_id)
        return None
    if not sent:
        logger.error("home menu deliver failed | wa=%s", wa_id)
        return None
    return {
        "handled": True,
        "action": "menu",
        "submenu_id": "home",
        "trigger": "menu_back",
    }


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

    # "Back to Menu" follow-up chip: re-open the last submenu the user was
    # browsing (a temple's Darshan / Arti / Accommodation list, a mela's
    # topics, …). With no browsing history it falls back to the home menu.
    if _is_back_to_menu_tap(pressed_id, message):
        active = get_active_submenu(
            wa_id, tenant_id or getattr(profile, "tenant_id", None),
        )
        if active:
            logger.info(
                "BACK_TO_MENU | wa=%s | reopening submenu=%s", wa_id, active,
            )
            pressed_id = active
            message = active
        else:
            return await _deliver_home_menu(wa_id, profile, tenant_id)

    prefer = get_active_submenu(wa_id, tenant_id or getattr(profile, "tenant_id", None))
    submenu_id = resolve_submenu_id(
        profile,
        pressed_id=pressed_id,
        message=message,
        prefer_submenu=prefer,
    )
    if not submenu_id:
        return None

    features = getattr(profile, "features", None)
    try:
        rows = profile.menu.submenu_buttons(submenu_id, features)
    except Exception:
        rows = []
    if not rows:
        return None

    parent = _find_button(
        profile,
        pressed_id=pressed_id,
        message=message,
        prefer_submenu=prefer,
    )
    header = (getattr(parent, "title", None) or "Options")[:60]
    section_title = (getattr(parent, "section", None) or header or "Options")[:24]
    body = f"Choose an option under {header}:"
    # Prefer localized titles/body when conversation language is set.
    try:
        from services.conversation_language import (
            apply_localized_titles,
            get_preferred_lang,
            localized_menu_title,
            ui,
        )
    except ImportError:
        from backend.services.conversation_language import (
            apply_localized_titles,
            get_preferred_lang,
            localized_menu_title,
            ui,
        )
    preferred = get_preferred_lang(wa_id, tenant_id or profile.tenant_id)
    if preferred:
        rows = apply_localized_titles(rows, preferred)
        parent_id = str(getattr(parent, "id", "") or "")
        if parent_id:
            header = localized_menu_title(parent_id, preferred, header)[:60]
            section_title = header[:24]
        try:
            body = ui("choose_option", preferred)
        except Exception:
            pass

    list_rows = []
    for b in rows:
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

    # Remember this nested list so the next title-only Send2 tap
    # ("Spiritual Guide") maps to THIS place, not the first mela (Kumbh).
    set_active_submenu(
        wa_id,
        submenu_id,
        tenant_id=tenant_id or getattr(profile, "tenant_id", None),
    )

    return {
        "handled": True,
        "action": "submenu",
        "submenu_id": submenu_id,
        "trigger": pressed_id or message,
    }
