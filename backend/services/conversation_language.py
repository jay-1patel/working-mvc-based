"""Conversation language preference + text translation.

For tenants with ``language_menu``: the first WhatsApp menu is language-only
(English / Hindi / Bengali). After the user picks one, content menus (Melas,
Yatras, …) and answers stay in that language until they tap Change Language.
Free-text questions never set the language.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("services.conversation_language")

SUPPORTED_LANGS = ("en", "hi", "bn")
DEFAULT_LANG = "en"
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
    "options": {
        "en": "Options",
        "hi": "विकल्प",
        "bn": "বিকল্প",
    },
    "menu": {
        "en": "Menu",
        "hi": "मेनू",
        "bn": "মেনু",
    },
    "languages": {
        "en": "Languages",
        "hi": "भाषाएँ",
        "bn": "ভাষা",
    },
    "show_options": {
        "en": "Show Options",
        "hi": "विकल्प देखें",
        "bn": "বিকল্প দেখুন",
    },
    "select_option": {
        "en": "Select Option",
        "hi": "विकल्प चुनें",
        "bn": "বিকল্প বেছে নিন",
    },
    "reply_with_number": {
        "en": "Reply with a number (*{lo}*-*{hi}*)",
        "hi": "एक नंबर से जवाब दें (*{lo}*-*{hi}*)",
        "bn": "একটি নম্বর দিয়ে উত্তর দিন (*{lo}*-*{hi}*)",
    },
}

# Common list/button chrome labels → ui() keys (case-insensitive).
_CHROME_LABELS = {
    "options": "options",
    "option": "options",
    "menu": "menu",
    "main menu": "menu",
    "languages": "languages",
    "language": "languages",
    "change language": "change_language",
    "show options": "show_options",
    "select option": "select_option",
    "select options": "show_options",
}

_INDIC_SCRIPT_RE = re.compile(r"[\u0900-\u097F\u0980-\u09FF]")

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
    "menu_back": {
        "en": "Back to Menu",
        "hi": "मेनू पर वापस",
        "bn": "মেনুতে ফিরে যান",
    },
    "lang_en": {"en": "English", "hi": "English", "bn": "English"},
    "lang_hi": {"en": "Hindi", "hi": "हिन्दी", "bn": "হিন্দি"},
    "lang_bn": {"en": "Bengali", "hi": "Bengali", "bn": "বাংলা"},
    "main_menu": {"en": "Main Menu", "hi": "मुख्य मेनू", "bn": "মূল মেনু"},
    "menu_kumbh": {"en": "Kumbh Mela", "hi": "कुंभ मेला", "bn": "কুম্ভ মেলা"},
    "menu_gangasagar": {"en": "Gangasagar Mela", "hi": "गंगासागर मेला", "bn": "গঙ্গাসাগর মেলা"},
    "menu_ardha_kumbh": {"en": "Ardha Kumbh Mela", "hi": "अर्ध कुंभ मेला", "bn": "অর্ধ কুম্ভ মেলা"},
    "menu_purna_kumbh": {"en": "Purna Kumbh Mela", "hi": "पूर्ण कुंभ मेला", "bn": "পূর্ণ কুম্ভ মেলা"},
    "menu_magh": {"en": "Magh Mela", "hi": "माघ मेला", "bn": "মাঘ মেলা"},
    "menu_pushkar": {"en": "Pushkar Mela", "hi": "पुष्कर मेला", "bn": "পুষ্কর মেলা"},
    "menu_sonepur": {"en": "Sonepur Mela", "hi": "सोनपुर मेला", "bn": "সোনপুর মেলা"},
    "menu_ambubachi": {"en": "Ambubachi Mela", "hi": "अम्बुबाची मेला", "bn": "অম্বুবাচী মেলা"},
    "menu_bhavnath": {"en": "Bhavnath Mela", "hi": "भावनाथ मेला", "bn": "ভাবনাথ মেলা"},
    "menu_nauchandi": {"en": "Nauchandi Mela", "hi": "नौचंदी मेला", "bn": "নৌচন্দী মেলা"},
    "menu_rath_yatra": {"en": "Jagannath Rath", "hi": "रथ यात्रा", "bn": "রথযাত্রা"},
    "menu_char_dham": {"en": "Char Dham", "hi": "चार धाम", "bn": "চার ধাম"},
    "menu_sapta_puri": {"en": "Sapta Puri", "hi": "सप्त पुरी", "bn": "সপ্ত পুরী"},
    "menu_north_temples": {"en": "North Temples", "hi": "उत्तर मंदिर", "bn": "উত্তর মন্দির"},
    "menu_south_temples": {"en": "South Temples", "hi": "दक्षिण मंदिर", "bn": "দক্ষিণ মন্দির"},
    "menu_jyotirling": {
        "en": "12 Jyotirlingas",
        "hi": "१२ ज्योतिर्लिंग",
        "bn": "১২ জ্যোতির্লিঙ্গ",
    },
    "menu_jyotirling_set1": {
        "en": "Jyotirlingas 1-10",
        "hi": "ज्योतिर्लिंग 1-10",
        "bn": "জ্যোতির্লিঙ্গ ১-১০",
    },
    "menu_jyotirling_more": {
        "en": "More Jyotirlingas",
        "hi": "और ज्योतिर्लिंग",
        "bn": "আরও জ্যোতির্লিঙ্গ",
    },
}

# Topic-row suffixes (menu_<place>_darshan → localized topic title).
_TOPIC_SUFFIX_I18N: dict[str, dict[str, str]] = {
    "_guide": {"en": "Spiritual Guide", "hi": "मार्गदर्शन", "bn": "নির্দেশনা"},
    # Longer merged suffix must precede `_darshan` / `_arti` (endswith match).
    "_darshan_arti": {"en": "Darshan & Arti", "hi": "दर्शन व आरती", "bn": "দর্শন ও আরতি"},
    "_darshan": {"en": "Temple Darshan", "hi": "मंदिर दर्शन", "bn": "মন্দির দর্শন"},
    "_arti": {"en": "Temple Arti", "hi": "मंदिर आरती", "bn": "মন্দির আরতি"},
    "_stay": {"en": "Accommodation", "hi": "आवास", "bn": "বাসস্থান"},
    "_travel": {"en": "Travel Assist", "hi": "यात्रा सहायता", "bn": "ভ্রমণ সহায়তা"},
    "_bathing": {"en": "Holy Bathing", "hi": "पवित्र स्नान", "bn": "পবিত্র স্নান"},
    "_calendar": {"en": "Calendar", "hi": "पंचांग", "bn": "ক্যালেন্ডার"},
    "_emergency": {"en": "Emergency Helpline", "hi": "आपातकाल", "bn": "জরুরি"},
    # 12 Jyotirlingas per-temple topics (from reference PDF)
    "_overview": {"en": "Temple Guide", "hi": "मंदिर गाइड", "bn": "মন্দির গাইড"},
    "_reach": {"en": "How to Reach", "hi": "कैसे पहुँचें", "bn": "কীভাবে যাবেন"},
    "_prasad": {"en": "Prasad", "hi": "प्रसाद", "bn": "প্রসাদ"},
    "_nearby": {"en": "Nearby Places", "hi": "नज़दीकी स्थान", "bn": "কাছের স্থান"},
    "_senior": {"en": "Senior Help", "hi": "वरिष्ठ सहायता", "bn": "বয়স্ক সহায়তা"},
    "_history": {"en": "History", "hi": "इतिहास", "bn": "ইতিহাস"},
}

_CTX_KEY = "preferred_lang"


def _norm(text: str) -> str:
    """Normalize labels for matching without destroying Indic scripts.

    Python's ``\\W`` treats Devanagari/Bengali matras as non-word, which used to
    turn ``भाषा बदलें`` into ``भ ष बदल`` and break Change Language taps.
    """
    raw = str(text or "")
    # Keep letters/digits/underscore + full Devanagari + Bengali blocks (incl. matras).
    cleaned = re.sub(
        r"[^\w\s\u0900-\u097F\u0980-\u09FF]+",
        " ",
        raw,
        flags=re.UNICODE,
    )
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _title_head(text: str) -> str:
    """First segment of a list title, ignoring description tails after — / -."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    return re.split(r"\s*[—\-–|]\s*", raw, maxsplit=1)[0].strip()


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
    head = _title_head(raw)
    low = head.lower()
    change_aliases = {
        "change language",
        "change lang",
        "menu change language",
        "भाषा बदलें",
        "ভাষা বদলান",
    }
    if low == CHANGE_LANGUAGE_ID or _norm(head) in change_aliases:
        return "change"
    if low.startswith(LANG_BUTTON_PREFIX):
        code = low[len(LANG_BUTTON_PREFIX) :]
        return code if code in SUPPORTED_LANGS else None
    key = _norm(head)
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
    bid = str(button_id or "").strip()
    row = _MENU_TITLE_I18N.get(bid)
    if not row:
        for suffix, translations in _TOPIC_SUFFIX_I18N.items():
            if bid.endswith(suffix):
                row = translations
                break
    if row:
        return (row.get(code) or row.get("en") or fallback or bid)[:20]
    return (fallback or bid)[:20]


def _state(wa_id: str, tenant_id: str | None) -> dict:
    try:
        from database import get_user_state
        return get_user_state(wa_id, tenant_id=tenant_id) or {}
    except Exception:
        logger.debug("conversation_language state load failed", exc_info=True)
        return {}


def get_preferred_lang(wa_id: str, tenant_id: str | None = None) -> Optional[str]:
    """Menu-selected language, or None when the user has not chosen yet (default English)."""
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


def effective_reply_lang(wa_id: str, tenant_id: str | None = None) -> str:
    """Language used for outbound replies: menu choice, else English."""
    return get_preferred_lang(wa_id, tenant_id) or DEFAULT_LANG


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
    """Split profile menu buttons into (lang_* picker rows, content rows).

    Before a language is chosen, the main menu shows ``lang_*`` only.
    After a choice, it shows content rows (paths + Change Language).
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


def needs_outbound_translation(text: str, lang: str | None) -> bool:
    """True when free text still looks English while conversation lang is HI/BN."""
    code = str(lang or "").strip().lower()
    raw = str(text or "").strip()
    if not raw or code not in SUPPORTED_LANGS or code == DEFAULT_LANG:
        return False
    if _INDIC_SCRIPT_RE.search(raw):
        return False
    return bool(re.search(r"[A-Za-z]{3,}", raw))


def localize_chrome_label(text: str, lang: str) -> str:
    """Map short English chrome labels (Options / Menu / …) into ``lang``."""
    key = _CHROME_LABELS.get(_norm(text))
    if not key:
        return text
    return ui(key, lang)


def localize_interactive_buttons(
    wa_id: str,
    buttons: list | None,
    *,
    tenant_id: str | None = None,
) -> list:
    """Force reply-button titles into the selected conversation language."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not lang or lang == DEFAULT_LANG or not buttons:
        return list(buttons or [])
    out: list = []
    for b in buttons:
        if not isinstance(b, dict):
            out.append(b)
            continue
        if isinstance(b.get("reply"), dict):
            nb = dict(b)
            nr = dict(b["reply"])
            bid = str(nr.get("id") or "")
            title = str(nr.get("title") or "")
            if bid:
                title = localized_menu_title(bid, lang, title)
            else:
                title = localize_chrome_label(title, lang)
            nr["title"] = str(title)[:20]
            nb["reply"] = nr
            out.append(nb)
            continue
        nb = dict(b)
        bid = str(nb.get("id") or "")
        title = str(nb.get("title") or "")
        if bid:
            title = localized_menu_title(bid, lang, title)
        else:
            title = localize_chrome_label(title, lang)
        nb["title"] = str(title)[:20]
        out.append(nb)
    return out


def localize_list_sections(
    wa_id: str,
    sections: list | None,
    *,
    tenant_id: str | None = None,
) -> list:
    """Force list-row titles into the selected conversation language."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not lang or lang == DEFAULT_LANG or not sections:
        return list(sections or [])
    out: list = []
    for sec in sections:
        if not isinstance(sec, dict):
            out.append(sec)
            continue
        ns = dict(sec)
        sec_title = str(ns.get("title") or "")
        if sec_title:
            ns["title"] = localize_chrome_label(sec_title, lang)[:24]
        rows = []
        for row in ns.get("rows") or []:
            if not isinstance(row, dict):
                rows.append(row)
                continue
            nr = dict(row)
            bid = str(nr.get("id") or "")
            title = str(nr.get("title") or "")
            if bid:
                title = localized_menu_title(bid, lang, title)
            nr["title"] = str(title)[:24]
            rows.append(nr)
        ns["rows"] = rows
        out.append(ns)
    return out


async def localize_outbound_text(
    wa_id: str,
    text: str,
    *,
    tenant_id: str | None = None,
) -> str:
    """Translate outbound free text into the selected language when still English."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not needs_outbound_translation(text, lang):
        # Still map known chrome one-liners without an LLM round-trip.
        if lang and lang != DEFAULT_LANG:
            mapped = localize_chrome_label(text, lang)
            if mapped != text:
                return mapped
        return text
    return await translate_text(text, lang)


def apply_localized_titles(items: list, lang: str) -> list:
    """Return MenuItem-like objects / dicts with titles localized when known."""
    code = lang if lang in SUPPORTED_LANGS else "en"
    out = []
    for it in items or []:
        if isinstance(it, dict):
            bid = str(it.get("id") or "")
            row = dict(it)
            row["title"] = localized_menu_title(bid, code, str(it.get("title") or ""))[:20]
            out.append(row)
            continue
        bid = str(getattr(it, "id", "") or "")
        if not bid:
            out.append(it)
            continue
        title = localized_menu_title(bid, code, getattr(it, "title", "") or "")[:20]
        if hasattr(it, "model_copy"):
            try:
                out.append(it.model_copy(update={"title": title}))
                continue
            except Exception:
                pass
        try:
            from services.menu_service import MenuItem

            out.append(
                MenuItem(
                    id=bid,
                    title=title,
                    description=(getattr(it, "description", None) or "")[:72],
                    section=getattr(it, "section", "Options") or "Options",
                    icon=getattr(it, "icon", "") or "",
                )
            )
            continue
        except Exception:
            pass
        out.append({
            "id": bid,
            "title": title,
            "description": (getattr(it, "description", None) or "")[:72],
            "section": getattr(it, "section", "Options") or "Options",
        })
    return out


async def _translate_with_llm(system: str, text: str) -> str:
    """Call the chat model with the translator prompt only.

    Answer generation adds a reply-language rule from the user text. A Hindi
    search query would then be forced back into Hindi, and the model answers
    the question instead of translating it.
    """
    try:
        try:
            from faq.service import _call_llm_provider, _get_ordered_providers
        except ImportError:
            from backend.faq.service import _call_llm_provider, _get_ordered_providers
    except Exception:
        logger.exception("translator LLM import failed")
        return ""
    for name, url, model, api_key, api_type in _get_ordered_providers():
        if not api_key:
            continue
        try:
            translated = await _call_llm_provider(
                name, url, model, api_key, api_type, system, text,
            )
            out = str(translated or "").strip()
            if out:
                return out
        except Exception:
            logger.warning("translator provider failed | provider=%s", name, exc_info=True)
            continue
    return ""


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
        out = await _translate_with_llm(system, raw)
        return out if out else text
    except Exception:
        logger.exception("translate_text failed | lang=%s", code)
        return text


_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_BENGALI_RE = re.compile(r"[\u0980-\u09FF]")


def query_needs_english_search(text: str, wa_id: str | None = None, tenant_id: str | None = None) -> bool:
    """True when search should run on an English translation (MiniLM-friendly).

    Trigger on Hindi (Devanagari) or Bengali script in the query. Latin-script
    English / Hinglish is left as-is to avoid an LLM round-trip on every turn.
    ``wa_id`` / ``tenant_id`` are accepted for callers but not required.
    """
    raw = str(text or "")
    if not raw.strip():
        return False
    return bool(_DEVANAGARI_RE.search(raw) or _BENGALI_RE.search(raw))


async def translate_to_english(text: str) -> str:
    """Translate text into English for embedding/search. Empty / failure → original."""
    raw = str(text or "").strip()
    if not raw:
        return text
    system = (
        "You are a precise translator. Translate the user's message into clear English "
        "for search/retrieval. Keep meaning, place names, and proper nouns. "
        "Do not add facts. Output ONLY the English translation."
    )
    try:
        out = await _translate_with_llm(system, raw)
        if not out:
            return text
        if _DEVANAGARI_RE.search(out) or _BENGALI_RE.search(out):
            logger.warning(
                "SEARCH_QUERY_TRANSLATION_REJECTED | reason=source_script_remains | from=%r -> to=%r",
                raw[:80], out[:80],
            )
            return text
        return out
    except Exception:
        logger.exception("translate_to_english failed")
        return text


async def translate_query_for_search(
    text: str,
    *,
    wa_id: str | None = None,
    tenant_id: str | None = None,
) -> str:
    """Translate HI/BN (or Indic-script) user text to English before FAQ/KB search.

    Leaves English queries unchanged. Embedding model stays all-MiniLM-L6-v2.
    """
    raw = str(text or "").strip()
    if not raw or not query_needs_english_search(raw, wa_id, tenant_id):
        return text
    out = await translate_to_english(raw)
    if out and out.strip() and out.strip() != raw:
        logger.info(
            "SEARCH_QUERY_TRANSLATED | wa=%s tenant=%s | from=%r -> to=%r",
            wa_id, tenant_id, raw[:80], out[:80],
        )
    return out


async def localize_reply(
    wa_id: str,
    text: str,
    *,
    tenant_id: str | None = None,
) -> str:
    """Rewrite outbound reply into the effective conversation language (default English)."""
    lang = effective_reply_lang(wa_id, tenant_id)
    if lang == DEFAULT_LANG:
        return text
    return await translate_text(text, lang)


def detect_script_lang(text: str) -> Optional[str]:
    """Detect language from Unicode script range (Gujarati, Hindi/Devanagari, Bengali)."""
    for char in (text or ""):
        if "\u0A80" <= char <= "\u0AFF":
            return "gu"
        if "\u0900" <= char <= "\u097F":
            return "hi"
        if "\u0980" <= char <= "\u09FF":
            return "bn"
    return None


def reply_language_instruction(
    wa_id: str, tenant_id: str | None = None, message: str = ""
) -> str:
    """Snippet to append to LLM system prompts so answers are written in-lang."""
    lang = get_preferred_lang(wa_id, tenant_id)
    if not lang and message:
        detected = detect_script_lang(message)
        if detected:
            lang = detected
            if detected in SUPPORTED_LANGS:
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


def _menu_as_chat_text(menu: dict | None) -> str:
    """Format an interactive menu the same way greeting/chat history does."""
    if not isinstance(menu, dict):
        return ""
    try:
        from routing.message import _menu_as_stored_text
        return str(_menu_as_stored_text(menu) or "").strip()
    except Exception:
        pass
    try:
        from routing.whatsapp import format_list_menu_as_text
        body = (menu.get("body") or menu.get("text") or "").strip()
        sections = menu.get("sections") or []
        if sections:
            return str(format_list_menu_as_text(body, sections, menu.get("footer")) or "").strip()
    except Exception:
        pass
    return (menu.get("body") or menu.get("text") or "").strip()


def _main_menu_stored_text(wa_id: str, tenant_id: str | None = None) -> str:
    """Numbered text of the live main menu (content or language picker)."""
    try:
        from bots.customer_b2c.menus import get_main_menu
        menu = get_main_menu(wa_id, tenant_id=tenant_id)
    except Exception:
        try:
            from app.services.whatsapp.flows.customer_b2c.menus import get_main_menu
            menu = get_main_menu(wa_id, tenant_id=tenant_id)
        except Exception:
            logger.debug("main menu lookup for chat history failed", exc_info=True)
            return ""
    return _menu_as_chat_text(menu if isinstance(menu, dict) else None)


def _language_picker_stored_text() -> str:
    """Fallback chat-history copy for the EN/HI/BN list when main menu is unavailable."""
    rows = [
        {"id": f"lang_{code}", "title": LANG_META[code]["title"][:20], "description": ""}
        for code in SUPPORTED_LANGS
    ]
    return _menu_as_chat_text({
        "header": "Language",
        "body": ui("select_language", "en"),
        "sections": [{"title": "Languages", "rows": rows}],
    })


async def prompt_language_if_needed(
    wa_id: str,
    *,
    tenant_id: str | None = None,
) -> Optional[dict[str, Any]]:
    """If language_menu is on and no language chosen yet, send the language picker.

    Blocks Melas / FAQ until the user picks English, Hindi, or Bengali.
    """
    if not tenant_has_language_menu(tenant_id):
        return None
    if get_preferred_lang(wa_id, tenant_id):
        return None
    try:
        from bots.customer_b2c.workflows import _send_main_menu
        await _send_main_menu(wa_id, tenant_id=tenant_id)
    except Exception:
        try:
            from app.services.whatsapp.flows.customer_b2c.workflows import _send_main_menu
            await _send_main_menu(wa_id, tenant_id=tenant_id)
        except Exception:
            try:
                from services import whatsapp_sender as sender
            except ImportError:
                from backend.services import whatsapp_sender as sender
            await _send_language_menu(wa_id, tenant_id=tenant_id, sender=sender)
    sent_text = _main_menu_stored_text(wa_id, tenant_id) or _language_picker_stored_text()
    return {"handled": True, "action": "language_required", "sent_text": sent_text}


async def handle_language_action(
    wa_id: str,
    message: str,
    *,
    tenant_id: str | None = None,
    pressed_id: str = "",
) -> Optional[dict[str, Any]]:
    """Handle Change Language + lang_* picker taps (and exact title labels).

    Meta webhooks send row ids (``lang_hi``). Send2 ``incoming-report`` often
    only has the row title (``Hindi``). Accept exact language titles while the
    user still owes a first pick; longer free-text never sets language.
    """
    pressed = str(pressed_id or "").strip()
    raw_message = str(message or "").strip()
    feature_on = tenant_has_language_menu(tenant_id)
    from_menu = is_language_button_id(pressed) or is_language_button_id(raw_message)

    # Prefer explicit language / change-language button ids (list row id).
    choice = None
    if is_language_button_id(pressed):
        choice = parse_language_choice(pressed)
    elif is_language_button_id(raw_message):
        choice = parse_language_choice(raw_message)
    elif feature_on:
        # Send2 list taps → title only. parse_language_choice matches exact
        # aliases ("Hindi") and rejects sentences ("Hindi temples near Ganga").
        title_choice = parse_language_choice(pressed or raw_message)
        awaiting = get_preferred_lang(wa_id, tenant_id) is None
        if title_choice == "change" or (title_choice and awaiting):
            choice = title_choice
            from_menu = True

    if choice is None:
        return None
    if not feature_on and not from_menu:
        return None

    try:
        from services import whatsapp_sender as sender
    except ImportError:
        from backend.services import whatsapp_sender as sender

    if choice == "change":
        clear_preferred_lang(wa_id, tenant_id=tenant_id)
        # Main menu is language-only when preference is cleared.
        try:
            from bots.customer_b2c.workflows import _send_main_menu
            await _send_main_menu(wa_id, tenant_id=tenant_id)
        except Exception:
            try:
                from app.services.whatsapp.flows.customer_b2c.workflows import _send_main_menu
                await _send_main_menu(wa_id, tenant_id=tenant_id)
            except Exception:
                await _send_language_menu(wa_id, tenant_id=tenant_id, sender=sender)
        sent_text = _main_menu_stored_text(wa_id, tenant_id) or _language_picker_stored_text()
        return {
            "handled": True,
            "action": "language_change_prompt",
            "sent_text": sent_text,
        }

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

    menu_text = _main_menu_stored_text(wa_id, tenant_id)
    # WhatsApp sends two separate messages (confirm, then menu). Keep them
    # separate for chat history so Past chats matches the phone.
    sent_messages = [confirm]
    if menu_text:
        sent_messages.append(menu_text)
    sent_text = "\n\n".join(sent_messages)
    trigger = pressed or raw_message
    return {
        "handled": True,
        "action": "language_set",
        "lang": choice,
        "history_label": name,
        "trigger": trigger,
        "sent_text": sent_text,
        "sent_messages": sent_messages,
    }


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
