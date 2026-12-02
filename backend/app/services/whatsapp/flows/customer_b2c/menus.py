"""
B2C WhatsApp menu definitions with dynamic multi-tenant profile resolution
and Smart Switch between Quick Reply buttons (<= 3 options) and List drawers (> 3 options).
"""

import logging
from typing import Optional
from services.menu_catalog import get_kb_main_menu
from services.menu_service import MenuItem, build_list_menu, personalize_header, resolve_menu_header

logger = logging.getLogger("b2c_menus")


def get_main_menu(wa_id: str = "", tenant_id: Optional[str] = None) -> dict:
    """Dynamic main menu for B2C customers.

    1. Resolves active tenant (testing override -> request context -> user mapping -> default).
    2. Loads the tenant's published profile menu buttons.
    3. Smart Switch:
       - <= 3 active options -> returns interactive Quick Reply buttons format (single tap).
       - > 3 active options -> returns full WhatsApp List Menu drawer.
    """
    # 1. Resolve tenant (active test override beats phone binding / user stamp)
    try:
        from shared.tenancy.resolver import resolve_effective_tenant_id
        resolved_tid = resolve_effective_tenant_id(wa_id, tenant_id)
    except Exception:
        resolved_tid = str(tenant_id or "default")

    # 2. Extract tenant-specific profile menu
    items = []
    # Always from the resolved active tenant — never a frozen global brand.
    header_title = resolve_menu_header(wa_id, resolved_tid)
    body_text = "What would you like to explore today?"
    button_text = "Show Options"

    try:
        from shared.tenancy.loader import get_tenant_profile
        p = get_tenant_profile(resolved_tid)
        if p:
            if p.menu and p.menu.body:
                body_text = p.menu.body
            if p.menu and p.menu.button_text:
                button_text = str(p.menu.button_text).strip() or button_text
            if p.menu and p.menu.buttons:
                # Honor feature gates (and skip title-less kit leftovers). One
                # section keeps WhatsApp under its 3-section limit.
                visible = p.menu.visible_buttons(p.features)
                for b in visible:
                    # Plain short titles only — emoji in title gets cut on WhatsApp.
                    title = (getattr(b, "title", None) or "").strip()[:20]
                    if not title:
                        continue
                    desc = (getattr(b, "description", None) or "").strip()[:72]
                    bid = getattr(b, "id", None) or f"menu_{title.lower().replace(' ', '_')}"
                    items.append(
                        MenuItem(
                            id=bid,
                            title=title,
                            description=desc,
                            section="Options",
                            icon="",
                        )
                    )
    except Exception as e:
        logger.warning(f"Could not load profile menu for tenant '{resolved_tid}': {e}")

    # Language-menu tenants: gate content behind an explicit language choice.
    # Menu 1 (no preference yet): English / Hindi / Bengali only — always a
    # list drawer (never quick-reply buttons), so "hi" opens a proper menu.
    # Menu 2+ (after choice): Melas / Yatras / … (+ Change Language), localized.
    force_list = False
    try:
        try:
            from services.conversation_language import (
                LANG_META,
                SUPPORTED_LANGS,
                apply_localized_titles,
                get_preferred_lang,
                split_menu_buttons,
                tenant_has_language_menu,
                ui,
            )
        except ImportError:
            from backend.services.conversation_language import (
                LANG_META,
                SUPPORTED_LANGS,
                apply_localized_titles,
                get_preferred_lang,
                split_menu_buttons,
                tenant_has_language_menu,
                ui,
            )
        if tenant_has_language_menu(resolved_tid):
            lang_items, content_items = split_menu_buttons(items)
            preferred = get_preferred_lang(wa_id, resolved_tid) if wa_id else None
            if not preferred:
                # First screen: language picker only (list menu).
                _LANG_DESC = {
                    "en": "Continue in English",
                    "hi": "हिन्दी में जारी रखें",
                    "bn": "বাংলায় চালিয়ে যান",
                }
                if not lang_items:
                    from services.menu_service import MenuItem as _MI
                    lang_items = [
                        _MI(
                            id=f"lang_{code}",
                            title=LANG_META[code]["title"][:20],
                            description=_LANG_DESC.get(code, "")[:72],
                            section="Language",
                            icon="",
                        )
                        for code in SUPPORTED_LANGS
                    ]
                items = apply_localized_titles(lang_items, "en")
                body_text = ui("select_language", "en")
                button_text = "Languages"
                header_title = "Language"
                force_list = True
            elif content_items:
                items = apply_localized_titles(content_items, preferred)
                content_ids = {
                    str(getattr(it, "id", None) or (it.get("id") if isinstance(it, dict) else "") or "")
                    for it in content_items
                }
                if "menu_melas" in content_ids:
                    body_text = ui("choose_path", preferred)
                else:
                    body_text = ui("choose_option", preferred)
                # Same list-drawer flow as English: localized chrome, brand header kept.
                button_text = ui("show_options", preferred)
    except Exception as e:
        logger.debug("language-aware main menu skipped: %s", e)

    # Fallback to code defaults if tenant has no buttons
    if not items:
        items = get_kb_main_menu(wa_id, tenant_id=resolved_tid)
        header_title = personalize_header(wa_id, user_type="b2c")

    logger.info(
        "MAIN_MENU | tenant=%s | n=%d | titles=%s | force_list=%s",
        resolved_tid,
        len(items),
        [it.title for it in items[:10]],
        force_list,
    )

    # 3. Smart Switch
    # Language picker always uses the list drawer. Otherwise ≤3 options →
    # quick-reply buttons; >3 → list menu.
    if (not force_list) and 1 <= len(items) <= 3:
        quick_buttons = []
        for it in items[:3]:
            # Never prepend icon — WhatsApp reply titles max 20 chars.
            btn_title = (it.title or "")[:20]
            quick_buttons.append({"id": it.id, "title": btn_title})
        return {
            "type": "buttons",
            "text": f"*{header_title}*\n\n{body_text}" if header_title else body_text,
            "buttons": quick_buttons,
            "tenant_id": resolved_tid,
        }

    # List menu (language picker, or >3 items)
    menu = build_list_menu(
        header=header_title[:60],
        body=body_text[:1024],
        button_text=button_text[:20],
        items=items[:10],
    )
    menu["type"] = "list"
    menu["tenant_id"] = resolved_tid
    return menu