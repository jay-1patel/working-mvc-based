"""Publish spiritual WhatsApp hierarchical menu from vertical defaults.

Menu 1 (language): English · Hindi · Bengali
Menu 2 (after pick): Melas · Yatras · Pilgrimages · Temples · Change Language
Melas → Kumbh / Gangasagar → guide, darshan, arti, stay, travel, …
Yatras → Jagannath Rath / Kailash Mansarovar / Kanwar / Amarnath / Shirdi Sai
  → guide, darshan, arti, stay, travel, calendar, emergency → FAQ/KB+LLM
Pilgrimages → Char Dham (Gangotri / Yamunotri / Kedarnath / Badrinath) /
  Sapta Puri (7 cities) →
  guide / darshan / arti / stay / travel / history / nearby / emergency → FAQ/KB+LLM
(Language-first UX is enforced in get_main_menu / conversation_language.)
"""
from __future__ import annotations

import os
import sys
from copy import deepcopy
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

from shared.tenancy import cache as tenancy_cache  # noqa: E402
from shared.tenancy import store as tenancy_store  # noqa: E402
from shared.tenancy.defaults import get_vertical_defaults  # noqa: E402
from shared.tenancy.loader import reload_profile  # noqa: E402

TENANT_ID = "spiritual"

_PLACEHOLDER_MARKERS = (
    "will be shared here",
    "details will be shared",
    "to be updated",
    "coming soon",
    "ask your question about",
)


def _is_placeholder(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    return any(m in low for m in _PLACEHOLDER_MARKERS)


def _merge_intents(default_intents: list, existing_intents: list) -> list:
    """Keep enriched KB answers when menu republish would otherwise stub them."""
    existing_by_name = {
        str(i.get("name")): i
        for i in (existing_intents or [])
        if isinstance(i, dict) and i.get("name")
    }
    merged: list = []
    seen: set[str] = set()
    for row in deepcopy(default_intents or []):
        if not isinstance(row, dict) or not row.get("name"):
            continue
        name = str(row["name"])
        seen.add(name)
        prev = existing_by_name.get(name)
        prev_answer = str((prev or {}).get("answer") or "")
        default_answer = str(row.get("answer") or "")
        # Place/temple topic stubs stay as defaults (FAQ/KB + LLM synthesis) —
        # do not re-attach removed hard-coded PDF bodies from older publishes.
        keep_prev = (
            not name.startswith(("jy_", "cd_", "sp_", "nt_", "st_"))
            and prev
            and prev_answer
            and not _is_placeholder(prev_answer)
            and (_is_placeholder(default_answer) or len(prev_answer) > len(default_answer))
        )
        if keep_prev:
            row = {**row, "answer": prev_answer}
            for key in ("examples", "keywords", "enabled"):
                if prev.get(key) not in (None, [], ""):
                    row[key] = prev.get(key)
        merged.append(row)
    for name, prev in existing_by_name.items():
        if name in seen:
            continue
        merged.append(deepcopy(prev))
    return merged


def main() -> int:
    defaults = get_vertical_defaults("spiritual")
    base = tenancy_store.get_current_payload(TENANT_ID) or {}
    if not isinstance(base, dict):
        base = {}

    brand = dict(base.get("brand") or {})
    brand.update({
        k: v for k, v in (defaults.get("brand") or {}).items()
        if not str(brand.get(k) or "").strip()
    })
    brand.setdefault("bot_name", "Aastha")
    brand.setdefault(
        "signature",
        "May peace and blessings be with you. — Aastha",
    )
    if not str(brand.get("name") or "").strip() or brand.get("name") == "Brand":
        brand["name"] = "Universal Spiritual AI"

    features = dict(base.get("features") or {})
    features.update(defaults.get("features") or {})
    features["language_menu"] = True

    payload = {
        **base,
        "vertical": "spiritual",
        "display_name": base.get("display_name") or defaults.get("display_name") or "Universal Spiritual AI",
        "brand": brand,
        "vocabulary": defaults.get("vocabulary") or base.get("vocabulary") or {},
        "prompt": defaults.get("prompt") or base.get("prompt") or {},
        "features": features,
        "intents": _merge_intents(
            defaults.get("intents") or [],
            base.get("intents") or [],
        ),
        "menu": deepcopy(defaults.get("menu") or {}),
        "guardrails": defaults.get("guardrails") or base.get("guardrails") or {},
        "business_hours": defaults.get("business_hours") or base.get("business_hours") or {},
    }

    version = tenancy_store.publish_version(
        TENANT_ID,
        payload,
        published_by="spiritual-menu-hierarchy-script",
    )
    tenancy_cache.purge(TENANT_ID)
    profile = reload_profile(TENANT_ID)
    print("published version", version)
    print("language_menu feature:", bool(profile.feature_on("language_menu")))
    visible = list(profile.menu.visible_buttons(profile.features))
    lang_ids = [b.id for b in visible if str(b.id).startswith("lang_")]
    path_ids = [b.id for b in visible if str(b.id).startswith("menu_") and b.id != "menu_change_language"]
    print("menu1 language rows:", lang_ids)
    print("menu2 path rows:", path_ids)
    print("main visible:")
    for b in visible:
        print(f"  {b.sort_order}. {b.id} | {b.title} | opens={b.opens_submenu}")
    print("menu3 melas:", [b.title for b in profile.menu.submenu_buttons("menu_melas", profile.features)])
    print(
        "menu4 gangasagar topics:",
        [b.title for b in profile.menu.submenu_buttons("menu_gangasagar", profile.features)],
    )
    print(
        "pushkar topics:",
        [b.title for b in profile.menu.submenu_buttons("menu_pushkar", profile.features)],
    )
    print(
        "char dham temples:",
        [b.title for b in profile.menu.submenu_buttons("menu_char_dham", profile.features)],
    )
    print(
        "yatras:",
        [b.title for b in profile.menu.submenu_buttons("menu_yatras", profile.features)],
    )
    print(
        "kailash yatra topics:",
        [b.title for b in profile.menu.submenu_buttons("menu_kailash_yatra", profile.features)],
    )
    print(
        "sapta puri cities:",
        [b.title for b in profile.menu.submenu_buttons("menu_sapta_puri", profile.features)],
    )
    print(
        "ayodhya topics:",
        [b.title for b in profile.menu.submenu_buttons("menu_sp_ayodhya", profile.features)],
    )
    print(
        "north temples:",
        [b.title for b in profile.menu.submenu_buttons("menu_north_temples", profile.features)],
    )
    print(
        "south temples:",
        [b.title for b in profile.menu.submenu_buttons("menu_south_temples", profile.features)],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
