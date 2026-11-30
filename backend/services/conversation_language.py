"""Conversation language preference + text translation.

Generic (not spiritual-only): any tenant can publish ``lang_en`` / ``lang_hi`` /
``lang_bn`` menu rows. Once the user picks a language it is stored on the user
state and outbound replies can be generated/translated into that language.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("services.conversation_language")

SUPPORTED_LANGS = ("en", "hi", "bn", "gu")
LANG_BUTTON_PREFIX = "lang_"
CHANGE_LANGUAGE_ID = "menu_change_language"

LANG_META: dict[str, dict[str, str]] = {
    "en": {"code": "en", "title": "English", "name": "English"},
    "hi": {"code": "hi", "title": "Hindi", "name": "Hindi"},
    "bn": {"code": "bn", "title": "Bengali", "name": "Bengali"},
    "gu": {"code": "gu", "title": "Gujarati", "name": "Gujarati"},
}

# Static UI copy for menus / confirmations (avoid LLM for short fixed labels).
_UI: dict[str, dict[str, str]] = {
    "select_language": {
        "en": "Select your conversation language:",
        "hi": "कृपया बातचीत की भाषा चुनें:",
        "bn": "অনুগ্রহ করে কথোপকথনের ভাষা বেছে নিন:",
    },
    "language_set": {
        "en": "Language set to *{name}*. Conversation will continue in {name}.",
        "hi": "भाषा *{name}* पर सेट हो गई। आगे की बातचीत {name} में होगी।",
        "bn": "ভাষা *{name}* এ সেট হয়েছে। এখন থেকে কথোপকথন {name} এ চলবে।",
    },
    "choose_path": {
        "en": "Namaste. Choose a path:\nMelas · Yatras · Pilgrimages · Temples\n\nOr type your question directly.",
        "hi": "नमस्ते। एक पथ चुनें:\nमेले · यात्राएँ · तीर्थ · मंदिर\n\nया अपना प्रश्न सीधे लिखें।",
        "bn": "নমস্কার। একটি পথ বেছে নিন:\nমেলা · যাত্রা · তীর্থ · মন্দির\n\nঅথবা সরাসরি প্রশ্ন লিখুন।",
    },
    "choose_option": {
        "en": "What would you like help with?",
        "hi": "आप किस बारे में मदद चाहेंगे?",
        "bn": "আপনি কী বিষয়ে সাহায্য চান?",
    },
    "change_language": {
        "en": "Change Language",
        "hi": "भाषा बदलें",
        "bn": "ভাষা বদলান",
    },
}

_MENU_TITLE_I18N: dict[str, dict[str, str]] = {
    "menu_melas": {"en": "Melas", "hi": "मेले", "bn": "মেলা"},
    "menu_yatras": {"en": "Yatras", "hi": "यात्राएँ", "bn": "যাত্রা"},
    "menu_pilgrimages": {"en": "Pilgrimages", "hi": "तीर्थ यात्रा", "bn": "তীর্থযাত্রা"},
    "menu_temples": {"en": "Temples", "hi": "मंदिर", "bn": "মন্দির"},
    "menu_change_language": {
        "en": "Change Language",
        "hi": "भाषा बदलें",
        "bn": "ভাষা বদলান",
    },
    "lang_en": {"en": "English", "hi": "English", "bn": "English"},
    "lang_hi": {"en": "Hindi", "hi": "हिन्दी", "bn": "হিন্দি"},
    "lang_bn": {"en": "Bengali", "hi": "Bengali", "bn": "বাংলা"},
}

_CTX_KEY = "preferred_lang"


def _norm(text: str) -> str:
    cleaned = re.sub(r"[\W_]+", " ", str(text or "")).strip().lower()
    return re.sub(r"\s+", " ", cleaned)


def is_language_button_id(button_id: str | None) -> bool:
    raw = str(button_id or "").strip().lower()
    if raw == CHANGE_LANGUAGE_ID:
        return True
    if not raw.startswith(LANG_BUTTON_PREFIX):
        return False
    return raw[len(LANG_BUTTON_PREFIX) :] in SUPPORTED_LANGS


def parse_language_choice(text: str | None) -> Optional[str]:
    """Return ``en``/``hi``/``bn`` for a language menu tap or title, else None."""
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low == CHANGE_LANGUAGE_ID or _norm(raw) in {
        "change language", "change lang", "भाषा बदलें", "ভাষা বদলান",
    }:
        return "change"
    if low.startswith(LANG_BUTTON_PREFIX):
        code = low[len(LANG_BUTTON_PREFIX) :]
        return code if code in SUPPORTED_LANGS else None
    key = _norm(raw)
    aliases = {
        "english": "en",
        "en": "en",
        "hindi": "hi",
        "hi": "hi",
        "हिन्दी": "hi",
        "हिंदी": "hi",
        "bengali": "bn",
        "bangla": "bn",
        "bn": "bn",
        "বাংলা": "bn",
    }
    return aliases.get(key)


def ui(key: str, lang: str, **kwargs: Any) -> str:
    table = _UI.get(key) or {}
    code = lang if lang in SUPPORTED_LANGS else "en"
    text = table.get(code) or table.get("en") or key
    try:
        return text.format(**kwargs) if kwargs else text
    except Exception:
        return text


def localized_menu_title(button_id: str, lang: str, fallback: str = "") -> str:
    code = lang if lang in SUPPORTED_LANGS else "en"
    row = _MENU_TITLE_I18N.get(str(button_id or "").strip())
    if row:
        return (row.get(code) or row.get("en") or fallback or button_id)[:20]
    return (fallback or button_id)[:20]


def _state(wa_id: str, tenant_id: str | None) -> dict:
    try:
        from database import get_user_state
        return get_user_state(wa_id, tenant_id=tenant_id) or {}
    except Exception:
        logger.debug("conversation_language state load failed", exc_info=True)
        return {}


def get_preferred_lang(wa_id: str, tenant_id: str | None = None) -> Optional[str]:
    """Selected conversation language, or None if the user has not chosen yet."""
    row = _state(wa_id, tenant_id)
    ctx = row.get("context_json") if isinstance(row.get("context_json"), dict) else {}
    if not isinstance(ctx, dict):
        ctx = {}
    preferred = str(ctx.get(_CTX_KEY) or "").strip().lower()
    if preferred in SUPPORTED_LANGS:
        return preferred
    # Back-compat: explicit lang column only counts when preference was set.
    if ctx.get("preferred_lang_set"):
        lang = str(row.get("lang") or "").strip().lower()
        if lang in SUPPORTED_LANGS:
            return lang
    return None


def set_preferred_lang(wa_id: str, lang: str, *, tenant_id: str | None = None) -> bool:
    code = str(lang or "").strip().lower()
    if code not in SUPPORTED_LANGS:
        return False
    try:
        from database import get_user_state, set_user_state, update_user_context

        update_user_context(
            wa_id,
            {_CTX_KEY: code, "preferred_lang_set": True},
            tenant_id=tenant_id,
        )
        current = get_user_state(wa_id, tenant_id=tenant_id) or {}
        return set_user_state(
            wa_id,
            current.get("state") or "MAIN_MENU",
            current.get("context_json") or {},
            lang=code,
            tenant_id=tenant_id,
        )
    except Exception:
        logger.exception("set_preferred_lang failed | wa=%s lang=%s", wa_id, code)
        return False


def clear_preferred_lang(wa_id: str, *, tenant_id: str | None = None) -> bool:
    try:
        from database import update_user_context

        update_user_context(
            wa_id,
            {_CTX_KEY: "", "preferred_lang_set": False},
            tenant_id=tenant_id,
        )
        return True
    except Exception:
        logger.debug("clear_preferred_lang failed", exc_info=True)
        return False


def tenant_has_language_menu(tenant_id: str | None) -> bool:
    """True when the tenant has ``features.language_menu`` enabled.

    Language rows are present on every profile but hidden unless this flag is on.
    """
    tid = str(tenant_id or "").strip()
    if not tid:
        return False
    try:
        from shared.tenancy.loader import get_tenant_profile

        profile = get_tenant_profile(tid)
        if hasattr(profile, "feature_on"):
            return bool(profile.feature_on("language_menu"))
        return bool(getattr(getattr(profile, "features", None), "language_menu", False))
    except Exception:
        return False


def split_menu_buttons(buttons: list) -> tuple[list, list]:
    """Split profile menu buttons into (language_buttons, content_buttons).

    ``menu_change_language`` stays with content so it appears after a language
    is chosen. Pure ``lang_*`` rows are the first-screen picker only.
    """
    lang_btns: list = []
    content_btns: list = []
    for b in buttons or []:
        bid = str(getattr(b, "id", None) or (b.get("id") if isinstance(b, dict) else "") or "")
        if bid.startswith(LANG_BUTTON_PREFIX):
            lang_btns.append(b)
        else:
            content_btns.append(b)
    return lang_btns, content_btns


def apply_localized_titles(items: list, lang: str) -> list:
    """Return MenuItem-like objects / dicts with titles localized when known."""
    code = lang if lang in SUPPORTED_LANGS else "en"
    out = []
    for it in items or []:
        if hasattr(it, "id"):
            title = localized_menu_title(it.id, code, getattr(it, "title", "") or "")
            # MenuItem is typically a simple object — copy via type if possible
            try:
                from services.menu_service import MenuItem

                out.append(
                    MenuItem(
                        id=it.id,
                        title=title[:20],
                        description=(getattr(it, "description", None) or "")[:72],
                        section=getattr(it, "section", "Options") or "Options",
                        icon=getattr(it, "icon", "") or "",
                    )
                )
                continue
            except Exception:
                pass
        if isinstance(it, dict):
            bid = str(it.get("id") or "")
            row = dict(it)
            row["title"] = localized_menu_title(bid, code, str(it.get("title") or ""))[:20]
            out.append(row)
            continue
        out.append(it)
    return out


async def translate_text(text: str, lang: str) -> str:
    """Translate WhatsApp text into ``lang``. English / empty → unchanged."""
    raw = str(text or "").strip()
    code = str(lang or "en").strip().lower()
    if not raw or code == "en" or code not in SUPPORTED_LANGS:
        return text
    lang_name = LANG_META[code]["name"]
    system = (
        f"You are a precise translator for WhatsApp messages. "
        f"Translate the user's message into {lang_name}. "
        "Keep meaning, bullet points (•), and *bold* markers. "
        "Do not add new facts. Output ONLY the translation."
    )
    try:
        try:
            from faq.service import _generate_direct_llm_answer
        except ImportError:
            from backend.faq.service import _generate_direct_llm_answer
        translated = await _generate_direct_llm_answer(system, raw, "")
        out = str(translated or "").strip()
        return out if out else text
    except Exception:
        logger.exception("translate_text failed | lang=%s", code)
        return text


async def localize_reply(
    wa_id: str,
    text: str,
    *,
    tenant_id: str | None = None,
) -> str:
    """Rewrite outbound reply into the user's preferred language when set."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not lang or lang == "en":
        return text
    return await translate_text(text, lang)


def detect_script_lang(text: str) -> Optional[str]:
    """Detect language from Unicode script range."""
    for char in (text or ""):
        if '\u0A80' <= char <= '\u0AFF':
            return "gu"
        if '\u0900' <= char <= '\u097F':
            return "hi"
        if '\u0980' <= char <= '\u09FF':
            return "bn"
    return None


def reply_language_instruction(wa_id: str, tenant_id: str | None = None, message: str = "") -> str:
    """Snippet to append to LLM system prompts so answers are written in-lang."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not lang and message:
        detected = detect_script_lang(message)
        if detected:
            lang = detected
            try:
                set_preferred_lang(wa_id, detected, tenant_id=tenant_id)
            except Exception:
                pass
    if not lang or lang == "en":
        return ""
    meta = LANG_META.get(lang)
    if not meta:
        return ""
    name = meta["name"]
    return (
        f" CRITICAL: Write the entire reply in {name} only. "
        f"Do not use English except for proper nouns that have no common {name} form."
    )


async def handle_language_action(
    wa_id: str,
    message: str,
    *,
    tenant_id: str | None = None,
    pressed_id: str = "",
) -> Optional[dict[str, Any]]:
    """Handle language picker / change-language taps. Returns result if handled."""
    if not tenant_has_language_menu(tenant_id) and not is_language_button_id(pressed_id):
        # Still allow explicit lang_* ids even if profile temporarily stale.
        trigger = pressed_id or message
        if not is_language_button_id(trigger) and parse_language_choice(trigger) is None:
            return None
        if not is_language_button_id(trigger) and parse_language_choice(message) is None:
            return None

    trigger = (pressed_id or message or "").strip()
    choice = parse_language_choice(pressed_id) or parse_language_choice(message)
    if choice is None:
        return None

    try:
        from services import whatsapp_sender as sender
    except ImportError:
        from backend.services import whatsapp_sender as sender

    if choice == "change":
        clear_preferred_lang(wa_id, tenant_id=tenant_id)
        await _send_language_menu(wa_id, tenant_id=tenant_id, sender=sender)
        return {"handled": True, "action": "language_change_prompt"}

    set_preferred_lang(wa_id, choice, tenant_id=tenant_id)
    name = LANG_META[choice]["name"]
    confirm = ui("language_set", choice, name=name)
    await sender.send_text_message(wa_id, confirm, tenant_id=tenant_id)

    # Re-show main menu; get_main_menu will now emit content rows.
    try:
        from bots.customer_b2c.workflows import _send_main_menu
        await _send_main_menu(wa_id, tenant_id=tenant_id)
    except Exception:
        try:
            from app.services.whatsapp.flows.customer_b2c.workflows import _send_main_menu
            await _send_main_menu(wa_id, tenant_id=tenant_id)
        except Exception:
            logger.debug("post-language main menu send failed", exc_info=True)

    return {"handled": True, "action": "language_set", "lang": choice, "trigger": trigger}


async def _send_language_menu(wa_id: str, *, tenant_id: str | None, sender) -> None:
    rows = [
        {"id": f"lang_{code}", "title": LANG_META[code]["title"][:20], "description": ""}
        for code in SUPPORTED_LANGS
    ]
    body = ui("select_language", "en")
    await sender.send_list_menu(
        wa_id,
        "Language",
        body,
        "Languages",
        [{"title": "Languages", "rows": rows}],
        tenant_id=tenant_id,
    )
