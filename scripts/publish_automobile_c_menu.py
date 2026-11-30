"""Publish Automobile tenant ``c`` main menu."""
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

from shared.tenancy import cache as tenancy_cache  # noqa: E402
from shared.tenancy import store as tenancy_store  # noqa: E402
from shared.tenancy.loader import get_tenant_profile, reload_profile  # noqa: E402

TENANT_ID = "c"

BUTTONS = [
    {
        "id": "menu_models",
        "title": "Our Cars",
        "description": "Browse models & variants",
        "section": "Cars",
        "icon": "",
        "sort_order": 0,
        "enabled": True,
        "requires_feature": "offerings",
        "intent": "model_enquiry",
    },
    {
        "id": "menu_test_drive",
        "title": "Book Test Drive",
        "description": "Book a free test drive",
        "section": "Sales",
        "icon": "",
        "sort_order": 1,
        "enabled": True,
        "requires_feature": "callback",
        "flow": "book_callback",
    },
    {
        "id": "menu_onroad_price",
        "title": "On-Road Price",
        "description": "Get on-road price for your city",
        "section": "Sales",
        "icon": "",
        "sort_order": 2,
        "enabled": True,
        "requires_feature": "quote",
        "flow": "get_quote",
    },
    {
        "id": "menu_human",
        "title": "Talk to Sales",
        "description": "Chat with our sales team",
        "section": "Sales",
        "icon": "",
        "sort_order": 3,
        "enabled": True,
        "requires_feature": "human_handover",
        "flow": "book_callback",
    },
    {
        "id": "menu_customer_care",
        "title": "Customer Care",
        "description": "Service desk phone & email",
        "section": "Support",
        "icon": "",
        "sort_order": 4,
        "enabled": True,
        "intent": "support_request",
    },
    {
        # Use a tenant-local id — plain menu_complaint is scrubbed on automotive
        # when the title matches another vertical's canned "Raise Complaint".
        "id": "menu_raise_complaint",
        "title": "Raise Complaint",
        "description": "Report a problem",
        "section": "Support",
        "icon": "",
        "sort_order": 5,
        "enabled": True,
        "requires_feature": "complaints",
        "flow": "raise_ticket",
    },
    {
        "id": "menu_finance_options",
        "title": "Finance Options",
        "description": "EMI, loan & finance help",
        "section": "Sales",
        "icon": "",
        "sort_order": 6,
        "enabled": True,
        "intent": "finance_options",
    },
]

REMOVE = [
    {"id": "menu_brochure", "__remove__": True},
    {"id": "menu_faq", "__remove__": True},
    {"id": "menu_callback", "__remove__": True},
    {"id": "menu_catalogue", "__remove__": True},
    {"id": "menu_products", "__remove__": True},
    {"id": "browse_offerings", "__remove__": True},
    {"id": "menu_complaint", "__remove__": True},
    {"id": "menu_change_language", "__remove__": True},
    {"id": "lang_en", "__remove__": True},
    {"id": "lang_hi", "__remove__": True},
    {"id": "lang_bn", "__remove__": True},
]

INTENT_DEFS = {
    "model_enquiry": {
        "examples": ["show me your cars", "what models do you have", "our cars"],
        "keywords": ["model", "models", "car", "cars", "vehicle", "our cars"],
        "requires_feature": "offerings",
        "answer": "",
        "enabled": True,
    },
    "test_drive": {
        "examples": ["book a test drive", "I want a test drive"],
        "keywords": ["test drive", "testdrive", "book test drive", "demo drive"],
        "requires_feature": "callback",
        "flow": "book_callback",
        "answer": "",
        "enabled": True,
    },
    "onroad_price": {
        "examples": ["on-road price", "get on road price"],
        "keywords": ["on road", "on-road", "onroad", "on road price"],
        "requires_feature": "quote",
        "flow": "get_quote",
        "answer": "",
        "enabled": True,
    },
    "support_request": {
        "examples": ["customer care", "support", "helpline"],
        "keywords": ["customer care", "support", "helpline", "service desk"],
        "answer": "",
        "enabled": True,
    },
    "complaint": {
        "examples": ["I have a complaint", "raise complaint"],
        "keywords": ["complaint", "raise complaint", "escalate"],
        "requires_feature": "complaints",
        "flow": "raise_ticket",
        "answer": "",
        "enabled": True,
    },
    "finance_options": {
        "examples": ["finance options", "EMI", "car loan", "loan options"],
        "keywords": ["finance", "emi", "loan", "down payment", "interest", "finance options"],
        "answer": (
            "*Finance Options*\n\n"
            "• Flexible EMI plans\n"
            "• Bank & NBFC loan assistance\n"
            "• Exchange / down-payment guidance\n\n"
            "Tell us the model and city, or tap *Talk to Sales* for a personalized quote."
        ),
        "enabled": True,
    },
}


def main() -> int:
    profile = get_tenant_profile(TENANT_ID)
    draft = tenancy_store.get_draft(TENANT_ID) or {}
    base = dict(draft) if draft else {}
    if not base:
        if hasattr(profile, "model_dump"):
            base = profile.model_dump()
        elif hasattr(profile, "dict"):
            base = profile.dict()

    intents = list(base.get("intents") or [])
    by_name = {
        str(i.get("name")): i
        for i in intents
        if isinstance(i, dict) and i.get("name")
    }
    for name, spec in INTENT_DEFS.items():
        existing = by_name.get(name)
        if existing is None:
            intents.append({"name": name, **spec})
        else:
            existing.update(spec)

    features = dict(base.get("features") or {})
    features.update({
        "offerings": True,
        "callback": True,
        "quote": True,
        "human_handover": True,
        "complaints": True,
        "brochure_pdf": False,
        "language_menu": False,
    })

    brand = base.get("brand") if isinstance(base.get("brand"), dict) else {}
    header = brand.get("bot_name") or base.get("display_name") or "Automobile"

    payload = {
        **base,
        "vertical": "automotive",
        "display_name": base.get("display_name") or "Automobile",
        "features": features,
        "intents": intents,
        "menu": {
            "key": "kb_main",
            "header": header,
            "body": "Welcome! How can we help with your vehicle today?",
            "footer": "Or type your question / complaint directly",
            "button_text": "Show Options",
            "buttons": [*BUTTONS, *REMOVE],
        },
    }

    version = tenancy_store.publish_version(
        TENANT_ID, payload, published_by="automobile-c-menu-script",
    )
    tenancy_cache.purge(TENANT_ID)
    profile = reload_profile(TENANT_ID)
    print("published version", version)
    print("visible menu:")
    for b in profile.menu.visible_buttons(profile.features):
        print(
            f"  {b.sort_order}. {b.id} | {b.title} | "
            f"flow={getattr(b, 'flow', None)} intent={getattr(b, 'intent', None)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
