"""Publish spiritual WhatsApp menu via the standard tenant profile path.

Main menu (until language chosen): English · Hindi · Bengali
After language: Melas · Yatras · Pilgrimages · Temples · Change Language

Taps use intent_answers / FAQ; language preference uses conversation_language.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

env_path = ROOT / "routing" / ".env"
for line in env_path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, val = line.partition("=")
    os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

os.environ.setdefault("DATABASE_BACKEND", "mongodb")

from shared.tenancy import store as tenancy_store  # noqa: E402
from shared.tenancy.loader import reload_profile  # noqa: E402

TENANT_ID = "spiritual"

REMOVE_DEFAULTS = [
    {"id": "menu_kumbh", "__remove__": True},
    {"id": "menu_gangasagar", "__remove__": True},
    {"id": "menu_rath_yatra", "__remove__": True},
    {"id": "menu_spiritual_guide", "__remove__": True},
    {"id": "menu_emergency", "__remove__": True},
    {"id": "menu_lost_found", "__remove__": True},
    {"id": "menu_seva", "__remove__": True},
    {"id": "menu_north_temples", "__remove__": True},
    {"id": "menu_south_temples", "__remove__": True},
    {"id": "menu_north_yatra", "__remove__": True},
    {"id": "menu_south_yatra", "__remove__": True},
    {"id": "menu_4_dham", "__remove__": True},
    {"id": "menu_gujarat", "__remove__": True},
    {"id": "menu_prasad", "__remove__": True},
    {"id": "menu_arti_time", "__remove__": True},
    {"id": "menu_how_to_reach", "__remove__": True},
    {"id": "menu_where_to_stay", "__remove__": True},
    {"id": "menu_advantage", "__remove__": True},
    {"id": "menu_history", "__remove__": True},
    {"id": "menu_vehicle_type", "__remove__": True},
    {"id": "menu_offerings", "__remove__": True},
    {"id": "browse_offerings", "__remove__": True},
    {"id": "menu_faq", "__remove__": True},
    {"id": "faq_temple", "__remove__": True},
    {"id": "contact_office", "__remove__": True},
    {"id": "menu_callback", "__remove__": True},
    {"id": "menu_complaint", "__remove__": True},
    {"id": "menu_human", "__remove__": True},
]

SPIRITUAL_BUTTONS = [
    {
        "id": "lang_en",
        "title": "English",
        "description": "Continue in English",
        "section": "Language",
        "icon": "",
        "sort_order": 0,
        "enabled": True,
        "intent": "set_language_en",
    },
    {
        "id": "lang_hi",
        "title": "Hindi",
        "description": "हिन्दी में जारी रखें",
        "section": "Language",
        "icon": "",
        "sort_order": 1,
        "enabled": True,
        "intent": "set_language_hi",
    },
    {
        "id": "lang_bn",
        "title": "Bengali",
        "description": "বাংলায় চালিয়ে যান",
        "section": "Language",
        "icon": "",
        "sort_order": 2,
        "enabled": True,
        "intent": "set_language_bn",
    },
    {
        "id": "menu_melas",
        "title": "Melas",
        "description": "Kumbh · Gangasagar",
        "section": "Options",
        "icon": "",
        "sort_order": 10,
        "enabled": True,
        "intent": "melas",
    },
    {
        "id": "menu_yatras",
        "title": "Yatras",
        "description": "Jagannath Rath Yatra",
        "section": "Options",
        "icon": "",
        "sort_order": 11,
        "enabled": True,
        "intent": "yatras",
    },
    {
        "id": "menu_pilgrimages",
        "title": "Pilgrimages",
        "description": "Char Dham · Sapta Puri",
        "section": "Options",
        "icon": "",
        "sort_order": 12,
        "enabled": True,
        "intent": "pilgrimages",
    },
    {
        "id": "menu_temples",
        "title": "Temples",
        "description": "North · South · Gujarat · Jyotirling",
        "section": "Options",
        "icon": "",
        "sort_order": 13,
        "enabled": True,
        "intent": "temples",
    },
    {
        "id": "menu_change_language",
        "title": "Change Language",
        "description": "English · Hindi · Bengali",
        "section": "Options",
        "icon": "",
        "sort_order": 14,
        "enabled": True,
        "intent": "change_language",
    },
]


def main() -> int:
    base = tenancy_store.get_current_payload(TENANT_ID) or {}
    if not isinstance(base, dict):
        base = {}

    brand = dict(base.get("brand") or {})
    brand.setdefault("bot_name", "Aastha")
    brand.setdefault(
        "signature",
        "May peace and blessings be with you. — Aastha",
    )
    if not str(brand.get("name") or "").strip() or brand.get("name") == "Brand":
        brand["name"] = "Universal Spiritual AI"
    brand["tagline"] = (
        brand.get("tagline")
        or "AI companion for Melas, Yatras and pilgrimage places"
    )
    brand.setdefault("location_name", brand.get("bot_name") or "Aastha")
    brand.setdefault(
        "location_address",
        brand.get("location_address")
        or "Update event venue address in brand profile",
    )

    intent_defs = {
        # Language intents are handled by conversation_language before panels;
        # keep empty answers so they never show as English panel text.
        "set_language_en": {
            "examples": ["english", "lang english"],
            "keywords": ["english", "lang_en"],
            "answer": "",
        },
        "set_language_hi": {
            "examples": ["hindi", "lang hindi"],
            "keywords": ["hindi", "lang_hi"],
            "answer": "",
        },
        "set_language_bn": {
            "examples": ["bengali", "bangla", "lang bengali"],
            "keywords": ["bengali", "bangla", "lang_bn"],
            "answer": "",
        },
        "change_language": {
            "examples": ["change language", "switch language"],
            "keywords": ["change language", "switch language"],
            "answer": "",
        },
        "melas": {
            "examples": ["melas", "mela", "kumbh", "gangasagar"],
            "keywords": ["mela", "kumbh", "gangasagar"],
            "answer": (
                "*Melas*\n\n"
                "• *Kumbh Mela* — bathing, travel, stay, calendar, emergency\n"
                "• *Gangasagar Mela* — darshan, arti, bathing, travel, stay\n\n"
                "Type the mela name and what you need, e.g.\n"
                "_Gangasagar temple darshan_ or _Kumbh how to reach_."
            ),
        },
        "yatras": {
            "examples": ["yatras", "yatra", "rath yatra", "jagannath"],
            "keywords": ["yatra", "rath yatra", "jagannath"],
            "answer": (
                "*Yatras*\n\n"
                "• *Jagannath Rath Yatra* — darshan, arti, travel, stay, calendar\n\n"
                "Type what you need, e.g. _Rath Yatra temple arti_ or "
                "_Jagannath travel assistance_."
            ),
        },
        "pilgrimages": {
            "examples": ["pilgrimages", "pilgrimage", "char dham", "sapta puri"],
            "keywords": ["pilgrimage", "char dham", "sapta puri", "chardham"],
            "answer": (
                "*Pilgrimages*\n\n"
                "• *Char Dham*\n"
                "• *Sapta Puri*\n\n"
                "Type the circuit and topic, e.g. _Char Dham travel_ or "
                "_Sapta Puri temple darshan_."
            ),
        },
        "temples": {
            "examples": ["temples", "temple", "jyotirling", "gujarat temples"],
            "keywords": ["temple", "jyotirling", "gujarat", "north", "south"],
            "answer": (
                "*Temples*\n\n"
                "• North India Temples\n"
                "• South India Temples\n"
                "• Best of Gujarat\n"
                "• 12 Jyotirlingas\n\n"
                "Type the group and topic, e.g. _Jyotirling darshan_ or "
                "_Gujarat temple arti timings_."
            ),
        },
        "kumbh_mela": {
            "examples": ["kumbh", "kumbh mela"],
            "keywords": ["kumbh", "sangam"],
            "answer": (
                "*Kumbh Mela*\n\n"
                "Ask about holy bathing, travel, stay, calendar, guidance, "
                "or emergency support — e.g. _Kumbh how to reach_."
            ),
        },
        "gangasagar_mela": {
            "examples": ["gangasagar", "gangasagar mela"],
            "keywords": ["gangasagar", "kapil muni"],
            "answer": (
                "*Gangasagar Mela*\n\n"
                "Ask about temple darshan, arti, bathing, travel, stay, "
                "or emergency — e.g. _Gangasagar temple arti_."
            ),
        },
        "rath_yatra": {
            "examples": ["rath yatra", "jagannath", "jagannath rath yatra"],
            "keywords": ["rath yatra", "jagannath", "puri"],
            "answer": (
                "*Jagannath Rath Yatra*\n\n"
                "Ask about temple darshan, arti, travel, stay, or calendar — "
                "e.g. _Rath Yatra darshan timings_."
            ),
        },
    }
    intents = list(base.get("intents") or [])
    by_name = {
        str(i.get("name")): i
        for i in intents
        if isinstance(i, dict) and i.get("name")
    }
    for name, spec in intent_defs.items():
        existing = by_name.get(name)
        if existing is None:
            intents.append({"name": name, "enabled": True, **spec})
        else:
            existing["enabled"] = True
            for key, value in spec.items():
                existing[key] = value

    vocabulary = dict(base.get("vocabulary") or {})
    vocabulary["browse_label"] = "Options"

    features = dict(base.get("features") or {})
    features["language_menu"] = True

    draft = {
        **base,
        "vertical": base.get("vertical") or "generic",
        "display_name": base.get("display_name") or "Universal Spiritual AI",
        "brand": brand,
        "vocabulary": vocabulary,
        "features": features,
        "intents": intents,
        "menu": {
            "key": "kb_main",
            "header": brand.get("bot_name") or "Aastha",
            "body": "Select your conversation language:",
            "footer": "Or type your question directly",
            "button_text": "Show Options",
            "buttons": [*SPIRITUAL_BUTTONS, *REMOVE_DEFAULTS],
        },
    }

    version = tenancy_store.publish_version(
        TENANT_ID,
        draft,
        published_by="spiritual-menu-script",
    )
    profile = reload_profile(TENANT_ID)
    print("published version", version)
    print("visible menu:")
    for b in profile.menu.visible_buttons(profile.features):
        print(f"  {b.sort_order}. {b.id} | {b.title} | {b.description}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
