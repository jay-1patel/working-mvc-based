"""Per-vertical default profiles.

These are the *lowest* precedence layer: a tenant only writes what differs.
Data, not code — adding a vertical means adding an entry here, not a branch.

Prompt-facing hints (domain queries, support triggers, tone) live in
``routing/prompts.py::COMPANY_TYPE_CONFIGS`` and are fallback data only; the
runtime reads ``profile.vertical`` and looks the hints up there.
"""

from __future__ import annotations

import logging
import re
from copy import deepcopy
from typing import Any, Dict, List

logger = logging.getLogger("tenancy.defaults")

# vertical -> key in routing/prompts.py::COMPANY_TYPE_CONFIGS
VERTICAL_TO_COMPANY_TYPE = {
    "ecommerce": "ecommerce",
    "it_software": "it",
    "tours_travel": "travel",
    "banking": "banking",
    "finance": "finance",
    "healthcare": "healthcare",
    "real_estate": "generic",
    "automotive": "automotive",
    "spiritual": "spiritual",
    "generic": "generic",
}

DEFAULT_TENANT_ID = "default"


# ── shared intent fragments ────────────────────────────────────────────────

def _intents(*specs: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [dict(s) for s in specs]


_GREETING = {
    "name": "greeting",
    "examples": ["hi", "hello", "hey there", "good morning"],
    "keywords": ["hi", "hello", "hey", "good morning", "good evening"],
}

_CONTACT_HUMAN = {
    "name": "contact_human",
    "examples": ["talk to a human", "connect me to an agent", "is a person available?"],
    # No bare "someone" — it matched "someone used my card" (fraud!) and any
    # sentence containing the word. Phrases only.
    "keywords": ["human", "agent", "person", "executive", "manager", "speak to someone"],
    "requires_feature": "human_handover",
    "flow": "book_callback",
}

_COMPLAINT = {
    "name": "complaint",
    "examples": ["I have a complaint", "this is unacceptable", "I want to escalate"],
    "keywords": ["complaint", "unacceptable", "terrible", "escalate", "bad experience"],
    "requires_feature": "complaints",
    "flow": "raise_ticket",
}

_PRICING = {
    "name": "pricing_enquiry",
    "examples": ["how much does it cost", "what is the price", "share your rates"],
    "keywords": ["price", "pricing", "cost", "rate", "rates", "charges", "budget",
                 "fees", "fee", "interest rate"],
}

_SUPPORT = {
    "name": "support_request",
    "examples": ["I need help", "something is not working", "support please"],
    "keywords": ["help", "support", "issue", "problem", "not working", "stuck",
                 "wrong with", "not right", "broken"],
}

# Company info-page intents for Software & IT only (sidebar + WhatsApp menu:
# Projects / Technologies / Careers / Benefits). Other verticals must not inherit
# these — a bank should not show Technologies or Careers.
_INFO_TECHNOLOGIES = {
    "name": "technologies",
    "examples": ["what technologies do you use", "what is your tech stack", "tools you work with"],
    "keywords": ["technologies", "technology", "tech stack", "stack", "framework", "tools",
                 "systems", "platform"],
    "answer": (
        "• Here's how we work with technology:\n"
        "• We use modern tools and platforms suited to each engagement.\n"
        "• Ask about a specific product, project, or service and we'll share the relevant stack.\n"
        "• Tap *Request a Callback* if you'd like a detailed walkthrough."
    ),
}
_INFO_PROJECTS = {
    "name": "projects",
    "examples": ["show me your projects", "what have you delivered", "case studies", "portfolio"],
    "keywords": ["projects", "project", "portfolio", "case study", "case studies", "our work",
                 "clients", "experience"],
    "answer": (
        "• A snapshot of the work we deliver:\n"
        "• Browse our catalog for live offerings, or ask for examples in your industry.\n"
        "• Detailed case studies are shared on request with client permission.\n"
        "• Tap *Get a Quote* or *Request a Callback* to discuss a similar engagement."
    ),
}
_INFO_CAREERS = {
    "name": "careers",
    "examples": ["are you hiring", "job openings", "careers", "internship"],
    "keywords": ["career", "careers", "job", "hiring", "vacancy", "internship", "open role"],
    "answer": (
        "• We're glad you're interested in joining us:\n"
        "• Share your CV and the role you're targeting with our team.\n"
        "• Internships and full-time openings are posted as they open.\n"
        "• Tap *Customer Support* or ask for HR contact details to apply."
    ),
}
_INFO_BENEFITS = {
    "name": "benefits",
    "examples": ["why should we work with you", "what are the benefits", "why choose you"],
    "keywords": ["benefits", "why choose you", "why work with you", "advantages", "perks",
                 "what makes you different"],
    "answer": (
        "• Why teams choose us:\n"
        "• Clear communication and a dedicated point of contact\n"
        "• Transparent delivery and documented outcomes\n"
        "• Support after go-live / purchase as scoped in your agreement\n"
        "• Ask us what matters most for your use case — we'll tailor the answer."
    ),
}
_COMPANY_INFO_PAGES = (_INFO_TECHNOLOGIES, _INFO_PROJECTS, _INFO_CAREERS, _INFO_BENEFITS)


# ── ecommerce (TrooGood) ───────────────────────────────────────────────────

_ECOMMERCE = {
    "vertical": "ecommerce",
    "display_name": "TrooGood",
    "prompt": {
        # Faithful to the legacy COMPANY_TYPE_CONFIGS['ecommerce'] entry so
        # TrooGood's classifier behaviour is unchanged by this migration.
        "name": "E-commerce Brand",
        "tone": "customer-friendly",
        "industry": "retail",
        "domain_specific_queries": "products, pricing, availability, shipping, or return policies",
        "domain_specific_topics": "products, pricing, availability, shipping, delivery times, return policies",
        "support_trigger_topics": "order tracking, product complaints, return requests, refund issues",
        "complex_topics": "bulk orders, custom products, enterprise pricing, distribution inquiries",
        "listing_type": "products or catalog items",
        "keywords": [
            "product", "price", "order", "shipping", "delivery", "cart", "checkout",
            "catalog", "catalogue", "stock", "refund", "return", "pack size", "snack",
        ],
    },
    "features": {
        "cart": True,
        "buy_now": True,
        "orders": True,
        "payments": True,
        "track_order": True,
        "returns": True,
        "brochure_pdf": True,
        "distributors": True,
        "offerings": True,
        "offering_details": True,
        "lead_capture": True,
        "quote": False,
        "callback": False,
        "book_appointment": False,
        "handoff": True,
        "faq": True,
        "kb": True,
        "complaints": True,
        "campaigns": True,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "products",
        "item_noun_singular": "product",
        "browse_label": "View Products",
        "catalog_label": "Brochure",
        "catalog_noun": "brochure",
        "order_noun": "order",
        "order_noun_plural": "orders",
        "cart_noun": "cart",
        "checkout_label": "Checkout",
        "brochure_label": "Brochure",
        "brochure_noun": "brochure",
        "offer_noun": "offer",
        "offer_noun_plural": "offers",
        "lead_noun": "enquiry",
        "enquiry_label": "Enquire",
        "quote_label": "Request a Quote",
        "callback_label": "Request a Callback",
        "support_label": "Raise Complaint",
        "track_label": "Track Order",
    },
    "menu": {
        "key": "kb_main",
        # TrooGood keeps the exact greeting copy the live bot used before the
        # profile system, so migrating the menu changes nothing a shopper sees.
        "body": "What would you like to explore today?",
        "footer": "Or type your question directly",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_products", "title": "View Products", "description": "Browse all products",
             "section": "🛍️ Products", "icon": "🛍️", "sort_order": 0, "requires_feature": "products",
             "intent": "product_details"},
            {"id": "menu_catalogue", "title": "Brochure", "description": "Download the brochure PDF",
             "section": "🛍️ Products", "icon": "📄", "sort_order": 1, "requires_feature": "brochure_pdf",
             "intent": "catalogue_request"},
            {"id": "menu_new_arrivals", "title": "New Releases", "description": "Fresh releases this month",
             "section": "🛍️ Products", "icon": "✨", "sort_order": 2, "intent": "new_arrivals"},
            {"id": "menu_about", "title": "Policies", "description": "About us & company policies",
             "section": "ℹ️ Info", "icon": "🏢", "sort_order": 3, "intent": "policy_query"},
            {"id": "menu_discounts", "title": "Offers", "description": "Current deals & bulk discounts",
             "section": "ℹ️ Info", "icon": "🎁", "sort_order": 4, "intent": "offer_discount"},
            {"id": "menu_gst", "title": "GST Info", "description": "GST number & tax invoice details",
             "section": "ℹ️ Info", "icon": "🧾", "sort_order": 5, "intent": "policy_query"},
            {"id": "menu_credit_policy", "title": "Credit Policy", "description": "Credit period & payment terms",
             "section": "ℹ️ Info", "icon": "💳", "sort_order": 6, "intent": "policy_query"},
            {"id": "menu_complaint", "title": "Raise Complaint", "description": "Report a problem with your order",
             "section": "🆘 Support", "icon": "📝", "sort_order": 7, "requires_feature": "complaints",
             "flow": "raise_ticket"},
            {"id": "menu_view_cart", "title": "View Cart", "description": "See items in your cart",
             "section": "🆘 Support", "icon": "🛒", "sort_order": 8, "requires_feature": "cart"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our support team",
             "section": "🆘 Support", "icon": "🙋", "sort_order": 9, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "catalogue_request", "examples": ["send me the brochure", "download the price list"],
         "keywords": ["catalogue", "catalog", "brochure", "price list"], "requires_feature": "brochure_pdf"},
        {"name": "new_arrivals", "examples": ["what is new", "latest releases"],
         "keywords": ["new arrival", "new arrivals", "new launch", "new release", "new releases", "latest product", "fresh drops"]},
        {"name": "offer_discount", "examples": ["any discounts?", "current offers"],
         "keywords": ["offer", "offers", "discount", "deal", "coupon", "promotion", "scheme"]},
        {"name": "policy_query", "examples": ["what is your return policy", "shipping charges?"],
         "keywords": ["policy", "policies", "return", "refund", "exchange", "cancellation", "terms", "privacy",
                      "shipping policy", "payment terms", "gst", "credit period"]},
        {"name": "product_details", "examples": ["what is in the peanut chikki", "ingredients?"],
         "keywords": ["ingredients", "nutrition", "protein", "shelf life", "specification", "flavour",
                      "pack size", "tell me about", "recipe", "how to use"], "requires_feature": "offering_details"},
        {"name": "pricing_enquiry", "examples": ["price of the jaggery chikki", "how much is it?",
                                                  "what are your bulk rates"],
         "keywords": ["price", "cost", "rate", "mrp", "bulk rate", "pricing"], "requires_feature": "offering_details"},
        {"name": "place_order", "examples": ["I want to order", "place an order", "buy now"],
         "keywords": ["place order", "order now", "buy now", "purchase", "i want to buy", "checkout"],
         "requires_feature": "buy_now", "flow": "place_order"},
        {"name": "order_status", "examples": ["where is my order", "track my order"],
         "keywords": ["track order", "order status", "where is my order", "delivery status"],
         "requires_feature": "track_order", "flow": "track_order"},
        {"name": "return_refund", "examples": ["I want a refund", "return this product"],
         "keywords": ["refund", "return", "exchange", "replacement"], "requires_feature": "returns"},
        _COMPLAINT,
        {"name": "bulk_enquiry", "examples": ["I want to become a distributor", "bulk rates?"],
         "keywords": ["distributor", "dealer", "wholesale", "bulk", "moq", "franchise", "reseller",
                      "margin", "credit terms"], "requires_feature": "distributors", "flow": "enquire"},
        _CONTACT_HUMAN,
        _SUPPORT,
        {"name": "careers", "examples": ["are you hiring", "job openings"],
         "keywords": ["career", "job", "hiring", "vacancy", "internship"]},
        {"name": "company_about", "examples": ["about troogood", "who are you"],
         "keywords": ["about company", "about us", "about troogood", "brand story"]},
    ),
}


# ── it_software ───────────────────────────────────────────────────────────

_IT_SOFTWARE = {
    "vertical": "it_software",
    # Neutral template name — never a live brand. Real tenants overwrite via
    # registry display_name / clients/<id>/config.json / published DB layer.
    "display_name": "IT Services",
    "prompt": {
        "name": "IT/Software Company",
        "tone": "professional",
        "industry": "software and IT services",
        "domain_specific_queries": (
            "services, technologies, packages, pricing, implementation timelines, "
            "or ongoing support"
        ),
        "domain_specific_topics": (
            "services, technologies, pricing, timelines, implementation, or support"
        ),
        "support_trigger_topics": (
            "project quotes, enterprise solutions, urgent production issues, "
            "project timelines, pricing negotiations"
        ),
        "complex_topics": (
            "custom development requirements, enterprise architecture, complex "
            "integrations, project management"
        ),
        "listing_type": "services or solutions",
        "keywords": [
            "software", "development", "technical", "it", "technology", "solution",
            "service", "website", "mobile app", "cloud", "support", "maintenance",
        ],
    },
    "features": {
        "cart": False,
        "buy_now": False,
        "orders": False,
        "track_order": False,
        "returns": False,
        "brochure_pdf": True,
        "distributors": False,
        "offerings": True,
        "offering_details": True,
        "lead_capture": True,
        "quote": True,
        "callback": True,
        "book_appointment": True,
        "handoff": True,
        "faq": True,
        "kb": True,
        "complaints": True,
        "campaigns": False,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "services",
        "item_noun_singular": "service",
        "browse_label": "Our Services",
        "catalog_label": "Service Brochure",
        "catalog_noun": "service brochure",
        "order_noun": "engagement",
        "order_noun_plural": "engagements",
        "cart_noun": "shortlist",
        "checkout_label": "Request a Quote",
        "brochure_label": "Service Brochure",
        "brochure_noun": "service brochure",
        "offer_noun": "offering",
        "offer_noun_plural": "offerings",
        "lead_noun": "enquiry",
        "enquiry_label": "Enquire",
        "quote_label": "Get a Quote",
        "callback_label": "Book a Callback",
        "support_label": "Support",
        "track_label": "Track Request",
    },
    "menu": {
        "key": "kb_main",
        "body": "How can we help you today?",
        "footer": "Or type your question",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_services", "title": "Our Services", "description": "What we build and deliver",
             "section": "🛠️ Services", "icon": "🛠️", "sort_order": 0, "requires_feature": "services",
             "intent": "service_enquiry"},
            {"id": "menu_technologies", "title": "Technologies", "description": "Our tech stack & expertise",
             "section": "🛠️ Services", "icon": "💻", "sort_order": 1, "requires_feature": "offering_details",
             "intent": "technologies"},
            {"id": "menu_projects", "title": "Projects", "description": "Work we have delivered",
             "section": "🏢 Company", "icon": "📁", "sort_order": 2, "intent": "projects"},
            {"id": "menu_brochure", "title": "Brochure", "description": "Download our brochure",
             "section": "🏢 Company", "icon": "📄", "sort_order": 3, "requires_feature": "brochure_pdf",
             "intent": "brochure_request"},
            {"id": "menu_careers", "title": "Careers", "description": "Open roles & hiring process",
             "section": "🏢 Company", "icon": "💼", "sort_order": 4, "intent": "careers"},
            {"id": "menu_benefits", "title": "Benefits", "description": "Why work with us",
             "section": "🏢 Company", "icon": "🎁", "sort_order": 5, "intent": "benefits"},
            {"id": "menu_quote", "title": "Get Quote", "description": "Tell us about your project",
             "section": "📞 Talk To Us", "icon": "📝", "sort_order": 6, "requires_feature": "quote",
             "flow": "get_quote"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "📞 Talk To Us", "icon": "📞", "sort_order": 7, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_support", "title": "Support", "description": "Existing client support",
             "section": "📞 Talk To Us", "icon": "🆘", "sort_order": 8, "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "📞 Talk To Us", "icon": "🙋", "sort_order": 9, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "service_enquiry", "examples": ["what services do you offer", "do you build mobile apps"],
         "keywords": ["service", "services", "what do you do", "capability", "capabilities",
                      "offerings", "solution", "expertise"], "requires_feature": "offerings",
         "answer": ("• Here are the core services we provide:\n"
                    "• *Custom Web Development:* Scalable web apps, portals & SaaS platforms\n"
                    "• *Mobile App Development:* High-performance iOS and Android apps\n"
                    "• *Enterprise Software:* Cloud integrations, microservices & APIs\n"
                    "• *UI/UX Design:* Modern, responsive interfaces & design systems\n"
                    "• *DevOps & Cloud:* AWS, GCP, Azure infrastructure & CI/CD automation\n"
                    "• Tap *Get a Quote* or *Book a Callback* to discuss your requirement!")},
        {"name": "technologies", "examples": ["what technologies do you work with", "what is your tech stack"],
         "keywords": ["technologies", "technology", "tech stack", "stack", "framework", "tools",
                      "programming languages"],
         "answer": ("• Here's the stack we build with:\n"
                    "• *Frontend:* modern JavaScript frameworks and UI systems\n"
                    "• *Backend:* Node.js, Python, PHP and .NET services\n"
                    "• *Mobile:* cross-platform and native iOS / Android\n"
                    "• *Cloud & DevOps:* AWS, Azure, Docker and CI/CD pipelines\n"
                    "• *Databases:* SQL and NoSQL stores chosen per project\n"
                    "• Tell us what you're building and we'll match the right stack for it.")},
        {"name": "package_details", "examples": ["tell me about website development", "what is in the mobile app package"],
         "keywords": ["package", "mobile app", "ecommerce website", "detail", "details"],
         "requires_feature": "offering_details"},
        _PRICING,
        {"name": "demo_request", "examples": ["can I see a demo", "book a demo call"],
         "keywords": ["demo", "demonstration", "walkthrough", "live demo", "sample", "trial"],
         "requires_feature": "book_appointment", "flow": "get_quote"},
        {"name": "projects", "examples": ["show me your work", "who have you built for"],
         "keywords": ["projects", "project", "portfolio", "your work", "case study", "case studies", "clients", "experience"],
         "answer": ("• A snapshot of the work we deliver:\n"
                    "• *Web platforms:* e-commerce, portals and internal systems\n"
                    "• *Mobile apps:* customer and field-force apps on iOS and Android\n"
                    "• *Enterprise:* CRM, ERP integrations and workflow automation\n"
                    "• *Industries:* retail, healthcare, finance, logistics and education\n"
                    "• We share client names and detailed case studies only with their permission — our team can walk you through relevant examples on a call.")},
        {"name": "engagement_model", "examples": ["how do you work with clients", "what are your engagement models"],
         "keywords": ["engagement model", "process", "workflow", "milestone", "retainer", "onboarding",
                      "how do you work", "methodology"]},
        {"name": "quote_request", "examples": ["I need a quote", "how much for a website"],
         "keywords": ["quote", "quotation", "estimate", "proposal", "pricing", "get a quote"],
         "requires_feature": "quote", "flow": "get_quote"},
        {"name": "callback_request", "examples": ["call me back", "arrange a call", "book a callback", "schedule a meeting", "google meet"],
         "keywords": ["call back", "callback", "phone call", "speak to someone", "arrange a call", "book a callback", "book callback", "schedule call", "schedule meeting", "google meet", "google meeting", "meeting"],
         "requires_feature": "callback", "flow": "book_callback"},
        {"name": "brochure_request", "examples": ["send me your brochure", "company profile pdf"],
         "keywords": ["brochure", "company profile", "pdf", "capability statement"],
         "requires_feature": "brochure_pdf",
         "answer": ("• 📄 *Company Brochure & Profile*\n"
                    "• Ask for our latest company profile and service capabilities deck, or tap *Get a Quote*.\n"
                    "• Or request a customized proposal and case study presentation by tapping *Get a Quote*.")},
        {"name": "careers", "examples": ["are you hiring", "job openings at your company"],
         "keywords": ["career", "careers", "job", "hiring", "vacancy", "internship", "open role"],
         "answer": ("• We're always glad to hear from good people:\n"
                    "• *Roles we hire for:* frontend, backend and mobile developers, QA, DevOps and designers\n"
                    "• *Internships:* available for final-year students and fresh graduates\n"
                    "• *How to apply:* send your CV to our team with the role in the subject line\n"
                    "• Shortlisted candidates hear from us within a few days.")},
        {"name": "benefits", "examples": ["why should we work with you", "what are the benefits"],
         "keywords": ["benefits", "why choose you", "why work with you", "advantages", "perks",
                      "what makes you different"],
         "answer": ("• Why teams choose to work with us:\n"
                    "• *Dedicated point of contact* for every engagement\n"
                    "• *Agile delivery* in short, transparent sprints\n"
                    "• *Regular demos and reports* — you always know where things stand\n"
                    "• *Post-launch support and maintenance* options\n"
                    "• *Your IP stays yours* — code and assets are handed over\n"
                    "• NDA and clear contracts on request.")},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["prices", "costs", "delivery dates", "deadlines", "client names",
                        "project start dates", "discounts"],
        "never_state_notes": {
            "prices": "Prices are confirmed by the team after scoping. Never quote a number.",
            "delivery dates": "Timelines are agreed in the proposal, never stated by the bot.",
            "client names": "Never name clients without explicit written consent.",
        },
        "escalate_keywords": ["urgent", "production down", "site is down", "outage", "data loss",
                              "security breach", "critical bug", "not working", "blocked"],
        "escalation_message": "This needs a human — I'm connecting you with our support team now.",
        "forbidden_terms": ["cart", "checkout", "add to cart", "buy now", "place order",
                            "track order", "shipping", "delivery charge", "mrp"],
    },
}


# ── tours_travel ───────────────────────────────────────────────────────────

_TOURS_TRAVEL = {
    "vertical": "tours_travel",
    "display_name": "Wanderly Travel",
    "prompt": {
        "name": "Travel Agency",
        "tone": "friendly and reassuring",
        "industry": "travel and tourism",
        "domain_specific_queries": "destinations, packages, pricing, dates, visa requirements, or booking policies",
        "domain_specific_topics": "destinations, packages, pricing, itineraries, visa documents, booking policy",
        "support_trigger_topics": "group bookings, custom itineraries, visa issues, cancellations, urgent travel changes",
        "complex_topics": "multi-country itineraries, group travel, corporate travel, visa complications",
        "listing_type": "destinations or packages",
        "keywords": [
            "travel", "trip", "tour", "package", "destination", "itinerary", "visa",
            "flight", "hotel", "booking", "holiday", "vacation", "passport",
        ],
    },
    "features": {
        "cart": False,
        "buy_now": False,
        "orders": False,
        "track_order": False,
        "returns": False,
        "brochure_pdf": True,
        "distributors": False,
        "offerings": True,
        "offering_details": True,
        "lead_capture": True,
        "quote": True,
        "callback": True,
        "book_appointment": True,
        "handoff": True,
        "faq": True,
        "kb": True,
        "complaints": True,
        "campaigns": True,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "packages",
        "item_noun_singular": "package",
        "browse_label": "Our Packages",
        "catalog_label": "Travel Brochure",
        "catalog_noun": "travel brochure",
        "order_noun": "booking",
        "order_noun_plural": "bookings",
        "cart_noun": "shortlist",
        "checkout_label": "Start Booking",
        "brochure_label": "Travel Brochure",
        "brochure_noun": "travel brochure",
        "offer_noun": "offer",
        "offer_noun_plural": "offers",
        "lead_noun": "enquiry",
        "enquiry_label": "Enquire",
        "quote_label": "Get a Quote",
        "callback_label": "Book a Callback",
        "support_label": "Support",
        "track_label": "Track Booking",
    },
    "menu": {
        "key": "kb_main",
        "body": "Where would you like to go?",
        "footer": "Or type your question directly",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_destinations", "title": "Destinations", "description": "Places we take you to",
             "section": "✈️ Travel", "icon": "🗺️", "sort_order": 0, "requires_feature": "offerings",
             "intent": "destination_details"},
            {"id": "menu_packages", "title": "Packages", "description": "Holidays & tour packages",
             "section": "✈️ Travel", "icon": "🎒", "sort_order": 1, "requires_feature": "offerings",
             "intent": "package_details"},
            {"id": "menu_brochure", "title": "Brochure", "description": "Download our brochure",
             "section": "✈️ Travel", "icon": "📄", "sort_order": 2, "requires_feature": "brochure_pdf",
             "intent": "brochure_request"},
            {"id": "menu_booking_policy", "title": "Booking Policy", "description": "Cancellations & payments",
             "section": "ℹ️ Info", "icon": "📋", "sort_order": 3, "intent": "booking_policy"},
            {"id": "menu_visa", "title": "Visa Docs", "description": "What you need to travel",
             "section": "ℹ️ Info", "icon": "🛂", "sort_order": 4, "intent": "visa_documents"},
            {"id": "menu_quote", "title": "Enquire", "description": "Plan a trip with us",
             "section": "📞 Talk To Us", "icon": "📝", "sort_order": 5, "requires_feature": "lead_capture",
             "flow": "enquire"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "📞 Talk To Us", "icon": "📞", "sort_order": 6, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_support", "title": "Support", "description": "Existing booking support",
             "section": "📞 Talk To Us", "icon": "🆘", "sort_order": 7, "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "📞 Talk To Us", "icon": "🙋", "sort_order": 8, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "destination_details", "examples": ["tell me about Bali", "which places do you cover"],
         "keywords": ["destination", "destinations", "places", "city", "country", "where", "location",
                      "attraction", "attractions"], "requires_feature": "offerings"},
        {"name": "package_details", "examples": ["what is included in the Bali package", "5 day itinerary"],
         "keywords": ["package", "packages", "tour", "tours", "itinerary", "days", "nights", "included",
                      "excluded", "hotel", "flight"], "requires_feature": "offering_details"},
        _PRICING,
        {"name": "booking_inquiry", "examples": ["I want to book a trip", "availability for December"],
         "keywords": ["want to book", "book a trip", "book a tour", "availability", "reserve",
                      "reservation", "group booking", "family tour", "honeymoon"],
         "requires_feature": "book_appointment", "flow": "enquire"},
        {"name": "visa_documents", "examples": ["do you help with visa", "what documents are needed"],
         "keywords": ["visa", "passport", "documents", "paperwork", "visa assistance", "travel insurance",
                      "permits"], "requires_feature": "faq"},
        {"name": "booking_policy", "examples": ["cancellation policy", "how far in advance should I book"],
         "keywords": ["cancellation", "cancel", "refund", "policy", "policies", "payment terms",
                      "advance booking", "reschedule"], "requires_feature": "faq"},
        {"name": "quote_request", "examples": ["I need a quote for a trip", "get me a package price"],
         "keywords": ["quote", "quotation", "estimate", "proposal"], "requires_feature": "quote",
         "flow": "get_quote"},
        {"name": "callback_request", "examples": ["call me back", "arrange a call"],
         "keywords": ["call back", "callback", "phone call", "speak to someone"],
         "requires_feature": "callback", "flow": "book_callback"},
        {"name": "brochure_request", "examples": ["send me the travel brochure"],
         "keywords": ["brochure", "pdf", "itinerary pdf"], "requires_feature": "brochure_pdf"},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["package prices", "availability without confirmation", "visa guarantees",
                        "flight schedules", "hotel names without confirmation"],
        "never_state_notes": {
            "package prices": "Package pricing varies by date and group size. Share details and let the team quote.",
        },
        "escalate_keywords": ["urgent", "cancelled", "lost luggage", "missed flight", "emergency",
                              "visa denied", "no-show"],
        "escalation_message": "Let me get you to a travel specialist right away.",
        "forbidden_terms": ["add to cart", "buy now", "checkout", "product price", "mrp", "place order"],
    },
}


# ── banking ───────────────────────────────────────────────────────────────

_BANKING = {
    "vertical": "banking",
    "display_name": "Meridian Bank",
    "prompt": {
        "name": "Bank",
        "tone": "formal, reassuring, and precise",
        "industry": "banking and financial services",
        "domain_specific_queries": "accounts, cards, loans, eligibility, fees, or branch information",
        "domain_specific_topics": "accounts, cards, loans, interest rates, eligibility, fees, branches",
        "support_trigger_topics": "fraud reports, lost cards, disputed transactions, account locks, grievances",
        "complex_topics": "loan applications, account closures, fraud investigations, regulatory queries",
        "listing_type": "banking products",
        "keywords": [
            "account", "card", "loan", "branch", "atm", "deposit", "interest rate",
            "emi", "kyc", "net banking", "upi", "fraud",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": False, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": False, "callback": True, "book_appointment": True,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": True,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "products", "item_noun_singular": "product",
        "browse_label": "Banking Products", "catalog_label": "Product Brochure",
        "catalog_noun": "product brochure",
        "order_noun": "request", "order_noun_plural": "requests",
        "cart_noun": "shortlist", "checkout_label": "Apply",
        "brochure_label": "Product Brochure", "brochure_noun": "product brochure",
        "offer_noun": "offer", "offer_noun_plural": "offers",
        "lead_noun": "enquiry", "enquiry_label": "Enquire",
        "quote_label": "Check Eligibility", "callback_label": "Request a Callback",
        "support_label": "Raise a Complaint", "track_label": "Track Request",
    },
    "menu": {
        "key": "kb_main",
        "body": "How can we help you today?",
        "footer": "Or type your question",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_products", "title": "Products", "description": "Accounts, cards & loans",
             "section": "🏦 Products", "icon": "🏦", "sort_order": 0, "requires_feature": "products_schemes",
             "intent": "product_details"},
            {"id": "menu_cards", "title": "Cards", "description": "Credit & debit card help",
             "section": "🏦 Products", "icon": "💳", "sort_order": 1, "requires_feature": "offering_details",
             "intent": "product_details"},
            {"id": "menu_loans", "title": "Loans", "description": "Personal, home & business loans",
             "section": "🏦 Products", "icon": "🏠", "sort_order": 2, "requires_feature": "offering_details",
             "intent": "product_details"},
            {"id": "menu_eligibility", "title": "Eligibility", "description": "Get a quick check",
             "section": "📞 Talk To Us", "icon": "✅", "sort_order": 3, "requires_feature": "lead_capture",
             "flow": "enquire"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "📞 Talk To Us", "icon": "📞", "sort_order": 4, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_grievance", "title": "Complaint", "description": "Register a grievance",
             "section": "🆘 Support", "icon": "📝", "sort_order": 5, "requires_feature": "complaints",
             "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "🆘 Support", "icon": "🙋", "sort_order": 6, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        # Operational intents come FIRST: on keyword ties, a lost card must
        # outrank a product question. Informational intents sit last.
        {"name": "service_request", "examples": ["how do I activate my card", "net banking is not working"],
         "keywords": ["activate", "block", "unblock", "card pin", "reset pin", "net banking", "mobile banking",
                      "upi", "transfer", "statement", "not working", "failed"],
         "requires_feature": "faq", "flow": "raise_ticket"},
        {"name": "grievance", "examples": ["I want to file a complaint", "my issue is not resolved"],
         "keywords": ["complaint", "grievance", "unhappy", "escalate", "not resolved"],
         "requires_feature": "complaints", "flow": "raise_ticket"},
        {"name": "fraud_report", "examples": ["someone used my card", "report fraud"],
         "keywords": ["fraud", "fraud transaction", "fraudulent", "used my card", "without permission",
                      "stolen", "unauthorised", "unauthorized", "suspicious", "scam", "lost card"],
         "requires_feature": "handoff", "flow": "raise_ticket"},
        {"name": "eligibility_check", "examples": ["am I eligible for a loan", "check my eligibility"],
         "keywords": ["eligible", "eligibility", "pre-approved", "apply", "application"],
         "requires_feature": "lead_capture", "flow": "enquire"},
        {"name": "callback_request", "examples": ["call me back", "arrange a call"],
         "keywords": ["call back", "callback", "phone call", "speak to someone"],
         "requires_feature": "callback", "flow": "book_callback"},
        _PRICING,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["interest rate offers", "account balances", "loan approvals", "OTP or PIN values",
                        "Aadhaar/PAN numbers", "guaranteed approval"],
        "never_state_notes": {
            "interest rate offers": "Rates change. Never state a rate; point to the current product page or offer a callback.",
            "account balances": "The bot can never see or state an account balance.",
        },
        "escalate_keywords": ["fraud", "unauthorised", "unauthorized", "stolen", "lost card", "account frozen",
                              "complaint not resolved", "urgent", "harassment"],
        "escalation_message": "This needs a banking specialist — connecting you now.",
        "forbidden_terms": ["add to cart", "buy now", "checkout", "place order", "track order", "shipping"],
    },
    "business_hours": {
        "timezone": "Asia/Kolkata", "always_open": False,
        "open": "09:00", "close": "18:00", "open_days": [0, 1, 2, 3, 4, 5],
    },
}


# ── finance ───────────────────────────────────────────────────────────────

_FINANCE = {
    "vertical": "finance",
    "display_name": "Northwind Capital",
    "prompt": {
        "name": "Financial Advisory",
        "tone": "professional and measured",
        "industry": "finance and investment advisory",
        "domain_specific_queries": "services, fees, returns, compliance, risk, or proposal requests",
        "domain_specific_topics": "services, fees, expected returns, risk, compliance, portfolio review",
        "support_trigger_topics": "large allocations, compliance questions, disputes, account issues, withdrawal requests",
        "complex_topics": "portfolio restructuring, tax planning, multi-jurisdiction holdings, compliance reviews",
        "listing_type": "services or advisory offerings",
        "keywords": [
            "investment", "advisory", "portfolio", "returns", "fee", "compliance",
            "risk", "wealth", "capital", "proposal", "roi",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": True, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": True, "callback": True, "book_appointment": True,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": True,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "services", "item_noun_singular": "service",
        "browse_label": "Our Services", "catalog_label": "Services Brochure",
        "catalog_noun": "services brochure",
        "order_noun": "mandate", "order_noun_plural": "mandates",
        "cart_noun": "shortlist", "checkout_label": "Start Enquiry",
        "brochure_label": "Services Brochure", "brochure_noun": "services brochure",
        "offer_noun": "product", "offer_noun_plural": "products",
        "lead_noun": "enquiry", "enquiry_label": "Enquire",
        "quote_label": "Request a Proposal", "callback_label": "Book a Callback",
        "support_label": "Support", "track_label": "Track Enquiry",
    },
    "menu": {
        "key": "kb_main",
        "body": "How can we help you today?",
        "footer": "Or type your question",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_services", "title": "Our Services", "description": "What we offer",
             "section": "💼 Services", "icon": "💼", "sort_order": 0, "requires_feature": "services",
             "intent": "service_enquiry"},
            {"id": "menu_brochure", "title": "Brochure", "description": "Download our brochure",
             "section": "💼 Services", "icon": "📄", "sort_order": 1, "requires_feature": "brochure_pdf",
             "intent": "brochure_request"},
            {"id": "menu_faq", "title": "FAQs", "description": "Common questions answered",
             "section": "ℹ️ Info", "icon": "❓", "sort_order": 2, "requires_feature": "faq",
             "intent": "compliance_query"},
            {"id": "menu_proposal", "title": "Proposal", "description": "Tell us about your goals",
             "section": "📞 Talk To Us", "icon": "📝", "sort_order": 3, "requires_feature": "quote",
             "flow": "get_quote"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "📞 Talk To Us", "icon": "📞", "sort_order": 4, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_support", "title": "Support", "description": "Existing client support",
             "section": "📞 Talk To Us", "icon": "🆘", "sort_order": 5, "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "📞 Talk To Us", "icon": "🙋", "sort_order": 6, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        # package_details before service_enquiry: "scope of your compliance
        # service" is a package question, and on the "service" keyword tie the
        # earlier intent wins.
        {"name": "package_details", "examples": ["tell me about your tax planning package", "what is in the audit service"],
         "keywords": ["package", "detail", "details", "scope of", "deliverable", "deliverables", "included"],
         "requires_feature": "offering_details"},
        {"name": "service_enquiry", "examples": ["what do you do", "do you do tax planning"],
         # No bare "tax"/"compliance" — those belong to compliance_query; a
         # service question mentioning them still routes there, correctly.
         "keywords": ["service", "services", "what do you do", "advisory", "consulting", "planning",
                      "wealth", "audit"], "requires_feature": "offerings"},
        _PRICING,
        {"name": "roi_query", "examples": ["what returns do you typically see", "how much can I save on tax"],
         "keywords": ["roi", "return", "returns", "save", "saving", "benefit", "impact", "growth",
                      "portfolio", "market"], "requires_feature": "offering_details"},
        {"name": "quote_request", "examples": ["I need a proposal", "get me a quote"],
         "keywords": ["proposal", "quote", "quotation", "estimate", "engagement letter"],
         "requires_feature": "quote", "flow": "get_quote"},
        {"name": "callback_request", "examples": ["call me back", "arrange a consultation"],
         "keywords": ["call back", "callback", "phone call", "consultation", "speak to advisor"],
         "requires_feature": "callback", "flow": "book_callback"},
        # "compliance" appears only in phrases — the bare word scored 0.9 and
        # swallowed package/quote questions that happened to mention it.
        {"name": "compliance_query", "examples": ["what are the GST deadlines", "do you handle TDS"],
         "keywords": ["compliance calendar", "compliance query", "deadline",
                      "gst", "tds", "filing", "return filing", "notice", "tax", "advance tax"],
         "requires_feature": "faq"},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["returns or projections", "fee commitments", "tax outcomes", "client names",
                        "regulatory advice"],
        "never_state_notes": {
            "returns or projections": "Never project returns. Financial outcomes require a signed proposal.",
        },
        "escalate_keywords": ["urgent", "notice from income tax", "assessment", "audit", "deadline today",
                              "fraud", "complaint"],
        "escalation_message": "This needs an advisor — connecting you now.",
        "forbidden_terms": ["add to cart", "buy now", "checkout", "place order", "track order", "shipping"],
    },
    "business_hours": {
        "timezone": "Asia/Kolkata", "always_open": False,
        "open": "09:30", "close": "18:30", "open_days": [0, 1, 2, 3, 4, 5],
    },
}


# ── healthcare ────────────────────────────────────────────────────────────

_HEALTHCARE = {
    "vertical": "healthcare",
    "display_name": "CareBridge",
    "prompt": {
        "name": "Healthcare Provider",
        "tone": "compassionate and professional",
        "industry": "healthcare",
        "domain_specific_queries": "services, appointments, treatments, or general health information",
        "domain_specific_topics": "services, appointments, treatments, general health information, consultations",
        "support_trigger_topics": "medical emergencies, appointment scheduling, urgent clinical questions",
        "complex_topics": "treatment plans, chronic condition management, specialist referrals",
        "listing_type": "services or treatments",
        "keywords": [
            "appointment", "doctor", "treatment", "medical", "health", "clinic",
            "hospital", "consultation", "prescription", "symptom",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": False, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": False, "callback": True, "book_appointment": True,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": False,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "treatments", "item_noun_singular": "treatment",
        "browse_label": "Treatments", "catalog_label": "Treatment Guide",
        "catalog_noun": "treatment guide",
        "order_noun": "appointment", "order_noun_plural": "appointments",
        "cart_noun": "shortlist", "checkout_label": "Book Appointment",
        "brochure_label": "Treatment Guide", "brochure_noun": "treatment guide",
        "offer_noun": "service", "offer_noun_plural": "services",
        "lead_noun": "enquiry", "enquiry_label": "Enquire",
        "quote_label": "Get a Cost Estimate", "callback_label": "Request a Callback",
        "support_label": "Support", "track_label": "Track Appointment",
    },
    "menu": {
        "key": "kb_main",
        "body": "How can we help you today?",
        "footer": "Or type your question",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_treatments", "title": "Treatments", "description": "What we treat",
             "section": "🩺 Care", "icon": "🩺", "sort_order": 0, "requires_feature": "offerings", "intent": "treatments"},
            {"id": "menu_specialities", "title": "Specialities", "description": "Our departments",
             "section": "🩺 Care", "icon": "🏥", "sort_order": 1, "requires_feature": "offering_details", "intent": "specialities"},
            {"id": "menu_appointment", "title": "Book Appt", "description": "See a doctor",
             "section": "📞 Talk To Us", "icon": "📅", "sort_order": 2, "requires_feature": "book_appointment",
             "flow": "book_appointment"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "📞 Talk To Us", "icon": "📞", "sort_order": 3, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_grievance", "title": "Feedback", "description": "Share feedback or a complaint",
             "section": "🆘 Support", "icon": "📝", "sort_order": 4, "requires_feature": "complaints",
             "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "🆘 Support", "icon": "🙋", "sort_order": 5, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "treatments", "examples": ["what treatments do you offer", "treatments list", "view treatments"],
         "keywords": ["treatments", "treatment", "procedures", "surgeries", "care"],
         "requires_feature": "offerings",
         "answer": "🩺 *Treatments & Medical Care*\n\nWe provide specialized medical care across disciplines:\n• *Outpatient Consultations & Diagnostics*\n• *Preventive Health Checkups & Screenings*\n• *Surgical & Minimally Invasive Procedures*\n• *Rehabilitation & Physiotherapy*\n\n_Tap 'Book Appointment' to schedule a consultation with our doctors._"},
        {"name": "specialities", "examples": ["what specialities do you have", "departments", "departments list"],
         "keywords": ["specialities", "speciality", "departments", "department", "doctors", "clinics"],
         "requires_feature": "offering_details",
         "answer": "🏥 *Medical Specialities & Departments*\n\n• *General Medicine & Family Health*\n• *Cardiology & Heart Care*\n• *Orthopaedics & Joint Care*\n• *Paediatrics & Child Health*\n• *Neurology & Spine Care*\n• *Gynaecology & Obstetrics*\n\n_Tap 'Book Appointment' or 'Request a Callback' to connect with our specialists._"},
        {"name": "service_enquiry", "examples": ["do you treat knee pain", "what is physiotherapy"],
         "keywords": ["treat", "treatment", "do you treat", "symptom", "condition", "speciality",
                      "physiotherapy", "consultation"], "requires_feature": "offerings"},
        {"name": "package_details", "examples": ["what is included in the health checkup", "how long is the surgery"],
         "keywords": ["included", "procedure", "duration", "recovery", "pre-op", "post-op", "detail"],
         "requires_feature": "offering_details"},
        _PRICING,
        {"name": "booking_inquiry", "examples": ["I want to book a doctor", "appointment for tomorrow"],
         "keywords": ["appointment", "book", "booking", "doctor", "slot", "available", "schedule"],
         "requires_feature": "book_appointment", "flow": "book_appointment"},
        {"name": "emergency", "examples": ["this is an emergency", "someone collapsed"],
         "keywords": ["emergency", "urgent", "collapsed", "unconscious", "bleeding", "chest pain",
                      "breathing", "severe pain", "ambulance", "critical"], "requires_feature": "handoff",
         "flow": "raise_ticket"},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["diagnoses", "treatment costs", "outcomes", "medication advice", "doctor names without consent"],
        "never_state_notes": {
            "diagnoses": "Never diagnose. Route to a doctor.",
            "treatment costs": "Costs vary by case. Share details and let the team confirm.",
        },
        "escalate_keywords": ["emergency", "chest pain", "collapsed", "unconscious", "bleeding heavily",
                              "breathing difficulty", "suicidal", "suicide", "overdose"],
        "escalation_message": "This sounds urgent — please call our 24x7 helpline. I'm also alerting a doctor now.",
        "forbidden_terms": ["add to cart", "buy now", "checkout", "place order", "track order", "shipping"],
    },
    "business_hours": {"timezone": "Asia/Kolkata", "always_open": True},
}


# ── generic ───────────────────────────────────────────────────────────────

_GENERIC = {
    "vertical": "generic",
    "display_name": "Support",
    "prompt": {
        # Matches the legacy COMPANY_TYPE_CONFIGS['generic'] entry.
        "name": "Generic",
        "tone": "helpful",
        "industry": "business",
        "domain_specific_queries": "products, services, pricing, or support",
        "domain_specific_topics": "products, services, pricing, support, information",
        "support_trigger_topics": "custom requests, complex inquiries, urgent issues",
        "complex_topics": "custom requirements, enterprise needs, complex issues",
        "listing_type": "products, services, or information",
        "keywords": ["product", "service", "price", "support", "information", "help"],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": False, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": False, "callback": True, "book_appointment": False,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": False,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "offerings", "item_noun_singular": "offering",
        "browse_label": "Options", "catalog_label": "Brochure",
        "catalog_noun": "brochure",
        "order_noun": "request", "order_noun_plural": "requests",
        "cart_noun": "shortlist", "checkout_label": "Get Started",
        "brochure_label": "Brochure", "brochure_noun": "brochure",
        "offer_noun": "offer", "offer_noun_plural": "offers",
        "lead_noun": "enquiry", "enquiry_label": "Enquire",
        "quote_label": "Get a Quote", "callback_label": "Request a Callback",
        "support_label": "Support", "track_label": "Track Request",
    },
    "menu": {
        "key": "kb_main",
        "body": "What would you like help with?",
        "footer": "Or type your question directly",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_faq", "title": "FAQs", "description": "Common questions",
             "section": "General", "icon": "❓", "sort_order": 0, "requires_feature": "faq"},
            {"id": "menu_callback", "title": "Callback", "description": "Have us call you back",
             "section": "Talk To Us", "icon": "📞", "sort_order": 1, "requires_feature": "callback",
             "flow": "book_callback"},
            {"id": "menu_complaint", "title": "Complaint", "description": "Tell us what went wrong",
             "section": "Support", "icon": "📝", "sort_order": 2, "requires_feature": "complaints",
             "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Human", "description": "Chat with our team",
             "section": "Support", "icon": "🙋", "sort_order": 3, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "service_enquiry", "examples": ["what do you offer", "tell me about your services"],
         "keywords": ["service", "services", "offer", "offerings", "what do you do"],
         "requires_feature": "offerings"},
        {"name": "faq", "examples": ["how does this work", "what are your timings"],
         "keywords": ["how", "what", "when", "policy", "policies", "faq"], "requires_feature": "faq"},
        {"name": "callback_request", "examples": ["call me back", "arrange a call"],
         "keywords": ["call back", "callback", "phone call", "speak to someone"],
         "requires_feature": "callback", "flow": "book_callback"},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
}


# ── real estate ───────────────────────────────────────────────────────────

_REAL_ESTATE = {
    "vertical": "real_estate",
    "display_name": "Skyline Realty",
    "prompt": {
        "name": "Real Estate Advisor",
        "tone": "consultative, polished, and professional",
        "industry": "real estate & property development",
        "domain_specific_queries": "properties, floor plans, pricing, possession dates, amenities, or site visits",
        "domain_specific_topics": "residential apartments, luxury villas, commercial offices, floor plans, possession, pricing, payment plans, site visits, RERA",
        "support_trigger_topics": "booking issues, documentation disputes, refund requests, construction delays",
        "complex_topics": "custom payment plans, loan approvals, stamp duty and registration, joint ownership, legal title verification",
        "listing_type": "properties or projects",
        "keywords": [
            "property", "flat", "apartment", "villa", "bhk", "sqft", "possession",
            "rera", "site visit", "amenities", "floor plan", "price", "emi",
            "residential", "commercial", "luxury", "penthouse",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": True, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": True, "callback": True, "book_appointment": True,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": True,
        "human_handover": True,
    },
    "vocabulary": {
        "item_noun": "properties", "item_noun_singular": "property",
        "browse_label": "Featured Properties", "catalog_label": "Project Brochure",
        "catalog_noun": "project brochure",
        "order_noun": "booking", "order_noun_plural": "bookings",
        "cart_noun": "shortlist", "checkout_label": "Book Unit",
        "brochure_label": "Project Brochure", "brochure_noun": "project brochure",
        "offer_noun": "offer", "offer_noun_plural": "offers",
        "lead_noun": "site visit", "enquiry_label": "Schedule Site Visit",
        "quote_label": "Price & Payment Plan", "callback_label": "Request a Callback",
        "support_label": "Customer Support", "track_label": "Track Booking",
    },
    "menu": {
        "key": "kb_main",
        "body": "Welcome to Skyline Realty! How can we assist with your dream property today?",
        "footer": "Or type your question directly",
        "button_text": "Explore Options",
        "buttons": [
            {"id": "menu_properties", "title": "Properties", "description": "2, 3 & 4 BHK apartments & villas",
             "section": "🏢 Properties", "icon": "🏙️", "sort_order": 0, "requires_feature": "offerings", "intent": "property_listings"},
            {"id": "menu_projects", "title": "Projects", "description": "Prime locations & specifications",
             "section": "🏢 Properties", "icon": "🏗️", "sort_order": 1, "requires_feature": "offering_details", "intent": "project_details"},
            {"id": "menu_brochure", "title": "Brochure", "description": "Download e-brochure & floor plans",
             "section": "🏢 Properties", "icon": "📄", "sort_order": 2, "requires_feature": "brochure_pdf", "intent": "brochure_request"},
            {"id": "menu_site_visit", "title": "Site Visit", "description": "Free cab pick-up & guided site tour",
             "section": "📞 Bookings", "icon": "🚗", "sort_order": 3, "requires_feature": "book_appointment", "flow": "book_callback"},
            {"id": "menu_pricing_plan", "title": "Pricing", "description": "Flexible payment schemes & home loans",
             "section": "📞 Bookings", "icon": "💳", "sort_order": 4, "requires_feature": "quote", "intent": "pricing_plan"},
            {"id": "menu_rera_legal", "title": "RERA & Legal", "description": "Approvals, titles & RERA registration",
             "section": "ℹ️ Info", "icon": "📜", "sort_order": 5, "intent": "rera_approvals"},
            {"id": "menu_callback", "title": "Callback", "description": "Connect with property advisor",
             "section": "📞 Bookings", "icon": "📞", "sort_order": 6, "requires_feature": "callback", "flow": "book_callback"},
            {"id": "menu_support", "title": "Support", "description": "Existing buyer queries & tickets",
             "section": "🆘 Support", "icon": "🆘", "sort_order": 7, "requires_feature": "complaints", "flow": "raise_ticket"},
            {"id": "menu_human", "title": "Talk to Sales", "description": "Chat with our sales team",
             "section": "🆘 Support", "icon": "🙋", "sort_order": 8, "requires_feature": "human_handover", "flow": "book_callback"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "property_listings", "examples": ["what apartments do you have", "show 3 bhk flats", "villa options"],
         "keywords": ["property", "properties", "apartment", "apartments", "flat", "flats", "bhk", "villa", "villas", "residence", "penthouse"],
         "requires_feature": "offerings",
         "answer": ("• 🏙️ *Featured Properties & Residences:*\n"
                    "• *Skyline Elegance:* 2 & 3 BHK Premium Apartments (1,150 – 1,680 sq.ft.) starting from ₹68 Lakhs.\n"
                    "• *Skyline Grandeur:* 4 BHK Ultra-Luxury Residences & Penthouses (2,450 – 3,200 sq.ft.) starting from ₹1.45 Cr.\n"
                    "• *Skyline Business Park:* Grade-A Commercial Office Suites & Retail Shops (500 – 4,500 sq.ft.) starting from ₹42 Lakhs.\n"
                    "• *Skyline Orchard:* Exclusive Gated Villa Plots starting from ₹35 Lakhs.\n"
                    "• Tap *Schedule Site Visit* or *Request a Callback* to view available units!")},
        {"name": "project_details", "examples": ["where is the project located", "what amenities are provided", "possession date"],
         "keywords": ["project", "location", "amenities", "clubhouse", "gym", "swimming pool", "possession", "specifications", "master plan"],
         "requires_feature": "offering_details",
         "answer": ("• 🏗️ *Project Highlights & World-Class Amenities:*\n"
                    "• *Prime Connectivity:* Centrally situated on SG Highway, 5 mins from metro, 15 mins from airport.\n"
                    "• *50,000 sq.ft. Luxury Clubhouse:* Temperature-controlled infinity pool, fully equipped gym & spa.\n"
                    "• *Open Greenery:* 75% open landscaped spaces with jogging track & children's themed park.\n"
                    "• *Eco-Friendly & Smart:* EV charging bays, solar rooftop power, rainwater harvesting, 3-tier smart security.\n"
                    "• *Possession:* Tower A & B Ready-to-Move; Tower C & D possession by December 2026.\n"
                    "• Tap *Project Brochure* to get full architectural drawings!")},
        {"name": "pricing_plan", "examples": ["what are the payment plans", "is there a subvention scheme", "down payment required"],
         "keywords": ["pricing", "price", "payment plan", "payment scheme", "down payment", "cost", "installment", "subvention"],
         "requires_feature": "quote",
         "answer": ("• 💳 *Flexible Payment Schemes & Financing:*\n"
                    "• *Construction Linked Plan (CLP):* Pay in transparent milestones tied to floor slab casting.\n"
                    "• *Special 10:90 Scheme:* Pay 10% now, nothing until possession for eligible units.\n"
                    "• *Home Loan Approvals:* Pre-approved by SBI, HDFC Bank, ICICI Bank, and Meridian Bank with lowest interest rates.\n"
                    "• *Transparent Pricing:* Zero hidden charges. All inclusive quotation provided upfront.\n"
                    "• Tap *Request a Callback* to get a customized cost sheet and loan eligibility check!")},
        {"name": "rera_approvals", "examples": ["is the project rera approved", "what is the rera number", "legal title clear"],
         "keywords": ["rera", "rera approved", "rera number", "legal", "approval", "approvals", "title", "completion certificate", "oc"],
         "answer": ("• 📜 *RERA & Legal Compliance:*\n"
                    "• *RERA Registration:* PR/GJ/AHMEDABAD/RESIDENTIAL/RAA09876/2024.\n"
                    "• *Clear Land Titles:* 100% freehold land with all municipal approvals and environmental clearance.\n"
                    "• *All Nationalized Bank Approved:* Clear legal search report conducted by leading financial institutions.\n"
                    "• *Full Transparency:* View all registered approvals, title deed and environmental certificates on site or in our sales gallery.")},
        {"name": "brochure_request", "examples": ["send project brochure", "download floor plans"],
         "keywords": ["brochure", "pdf", "floor plan", "catalog", "e-brochure"],
         "requires_feature": "brochure_pdf",
         "answer": ("• 📄 *Skyline Realty Digital Brochure & Floor Plans*\n"
                    "• Download our comprehensive project brochure with 3D floor plans and master layout directly on WhatsApp.\n"
                    "• Tap *Schedule Site Visit* to tour our actual furnished show flats!")},
        {"name": "site_visit", "examples": ["schedule site visit", "book site tour", "visit project"],
         "keywords": ["site visit", "visit", "see flats", "show flat", "sample flat", "pick up", "location visit"],
         "requires_feature": "book_appointment",
         "flow": "book_callback"},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": ["guaranteed price appreciation", "unconfirmed discounts", "guaranteed rental yield without contract", "non-RERA details"],
        "never_state_notes": {
            "guaranteed price appreciation": "Property appreciation depends on market conditions. Never state guaranteed numbers.",
        },
        "escalate_keywords": ["legal dispute", "refund advance", "court", "rera complaint", "builder delay", "police", "fraud"],
        "escalation_message": "Let me connect you directly with our Senior Customer Care Director.",
        "forbidden_terms": ["add to cart", "buy now", "checkout", "shipping charge", "delivery boy", "dispatch"],
    },
    "business_hours": {
        "timezone": "Asia/Kolkata", "always_open": False,
        "open": "09:30", "close": "19:00", "open_days": [0, 1, 2, 3, 4, 5, 6],
    },
}


# ── automotive (OEM / dealer support — Honda-style MVP taxonomies) ────────

_AUTOMOTIVE_INTELLIGENCE = {
    "message_types": [
        {
            "id": "complaint",
            "label": "Complaint",
            "keywords": [
                "complaint", "complain", "issue", "problem", "not working", "fault",
                "defect", "defective", "broken", "failed", "failure", "unacceptable",
                "frustrated", "angry", "disappointed", "shikayat",
            ],
            "examples": ["My battery keeps dying", "This is the third time brakes feel soft"],
        },
        {
            "id": "question",
            "label": "Question",
            "keywords": [
                "how", "what", "when", "where", "why", "which", "can i", "does it",
                "tell me", "explain", "?", "information", "details",
            ],
            "examples": ["What is the service interval for City?", "How do I book a service?"],
        },
        {
            "id": "praise",
            "label": "Praise",
            "keywords": [
                "thank", "thanks", "great", "excellent", "awesome", "love", "happy",
                "satisfied", "good job", "appreciate", "wonderful", "amazing",
            ],
            "examples": ["Service was excellent", "Thanks for the quick fix"],
        },
        {
            "id": "service_request",
            "label": "Service request",
            "keywords": [
                "service", "book service", "appointment", "workshop", "repair",
                "maintenance", "schedule", "pickup", "drop", "rsa", "roadside",
            ],
            "examples": ["Book a service for my Jazz", "Need roadside assistance"],
        },
    ],
    "topics": [
        {"id": "engine", "label": "Engine", "keywords": ["engine", "motor", "rpm", "overheat", "oil leak", "check engine", "misfire"]},
        {"id": "battery", "label": "Battery", "keywords": ["battery", "dead battery", "jump start", "charging", "won't start", "will not start"]},
        {"id": "brakes", "label": "Brakes", "keywords": ["brake", "brakes", "braking", "abs", "pedal soft", "squeal", "squeaking"]},
        {"id": "transmission", "label": "Transmission", "keywords": ["transmission", "gear", "gearbox", "cvt", "clutch", "shifting"]},
        {"id": "steering", "label": "Steering", "keywords": ["steering", "power steering", "alignment", "pulling left", "pulling right"]},
        {"id": "ac_climate", "label": "AC / Climate", "keywords": ["ac", "a/c", "air conditioning", "cooling", "heater", "climate"]},
        {"id": "electrical", "label": "Electrical", "keywords": ["electrical", "wiring", "fuse", "light", "sensor", "ecu"]},
        {"id": "tyres_wheels", "label": "Tyres / Wheels", "keywords": ["tyre", "tire", "wheel", "puncture", "alignment", "balancing"]},
        {"id": "body_interior", "label": "Body / Interior", "keywords": ["dent", "scratch", "paint", "seat", "dashboard", "door", "mirror"]},
        {"id": "infotainment", "label": "Infotainment", "keywords": ["infotainment", "touchscreen", "bluetooth", "android auto", "carplay", "radio"]},
    ],
    "safety": {
        "escalate": True,
        "escalate_flow": "human_handover",
        "response_message": (
            "This sounds like a safety concern. Please stop driving if unsafe — "
            "I'm alerting our team to help you right away."
        ),
        "labels": [
            {
                "id": "braking_failure",
                "label": "Braking failure",
                "severity": "critical",
                "keywords": [
                    "brake failed", "brakes failed", "no brakes", "brake failure",
                    "brakes not working", "cannot stop", "can't stop",
                ],
            },
            {
                "id": "fire",
                "label": "Fire / smoke",
                "severity": "critical",
                "keywords": ["fire", "smoke", "burning smell", "flames", "on fire", "smouldering"],
            },
            {
                "id": "steering_loss",
                "label": "Steering problem",
                "severity": "critical",
                "keywords": [
                    "steering locked", "lost steering", "steering failed",
                    "cannot steer", "can't steer", "steering not working",
                ],
            },
            {
                "id": "airbag",
                "label": "Airbag warning",
                "severity": "high",
                "keywords": ["airbag", "srs light", "air bag"],
            },
            {
                "id": "accident",
                "label": "Accident / collision",
                "severity": "critical",
                "keywords": ["accident", "collision", "crash", "hit another", "ran into"],
            },
        ],
    },
    "repeat_detection": {
        "entity_keys": ["wa_id", "vehicle_id"],
        "window_days": 90,
        "min_repeats": 2,
        "surge_threshold": 10,
    },
    "sentiment_labels": ["positive", "neutral", "negative"],
}

_AUTOMOTIVE = {
    "vertical": "automotive",
    "display_name": "Auto Brand",
    "prompt": {
        "name": "Automotive Support",
        "tone": "professional, calm, and safety-first",
        "industry": "automotive OEM and dealer support",
        "domain_specific_queries": "vehicle models, service booking, warranty, spare parts, or roadside help",
        "domain_specific_topics": "engine, battery, brakes, transmission, service intervals, warranty, RSA",
        "support_trigger_topics": "repeat defects, safety failures, warranty disputes, service delays",
        "complex_topics": "VIN lookup, campaign recalls, goodwill repairs, dealer escalation",
        "listing_type": "models or service packages",
        "keywords": [
            "car", "vehicle", "service", "workshop", "warranty", "battery", "brake",
            "engine", "honda", "dealer", "rsa", "roadside",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": True, "distributors": False,
        "offerings": True, "offering_details": True,
        "lead_capture": True, "quote": True, "callback": True, "book_appointment": True,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": True,
        "human_handover": True,
        "message_intelligence": True,
        "topic_tagging": True,
        "safety_escalation": True,
        "repeat_issue_detection": True,
    },
    "vocabulary": {
        "item_noun": "cars", "item_noun_singular": "car",
        "browse_label": "Our Cars", "catalog_label": "Brochure",
        "catalog_noun": "brochure",
        "order_noun": "test drive", "order_noun_plural": "test drives",
        "cart_noun": "shortlist", "checkout_label": "Test Drive",
        "brochure_label": "Brochure", "brochure_noun": "brochure",
        "offer_noun": "offer", "offer_noun_plural": "offers",
        "lead_noun": "sales enquiry", "enquiry_label": "Test Drive",
        "quote_label": "On-Road Price", "callback_label": "Test Drive",
        "support_label": "Customer Care", "track_label": "Track Service",
    },
    "menu": {
        "key": "kb_main",
        "body": "Welcome! How can we help with your vehicle today?",
        "footer": "Or type your question / complaint directly",
        "button_text": "Show Options",
        "buttons": [
            {"id": "menu_models", "title": "Our Cars", "description": "Sedan, SUV, compact & more",
             "section": "Cars", "icon": "🚗", "sort_order": 0, "requires_feature": "offerings", "intent": "model_enquiry"},
            {"id": "menu_brochure", "title": "Brochure", "description": "Download model brochure",
             "section": "Cars", "icon": "📄", "sort_order": 1, "requires_feature": "brochure_pdf", "intent": "brochure_request"},
            {"id": "menu_test_drive", "title": "Test Drive", "description": "Free test drive at showroom or home",
             "section": "Sales", "icon": "🔑", "sort_order": 2, "requires_feature": "callback", "flow": "book_callback"},
            {"id": "menu_onroad_price", "title": "On-Road Price", "description": "Written on-road quote for your city",
             "section": "Sales", "icon": "💰", "sort_order": 3, "requires_feature": "quote", "flow": "get_quote"},
            {"id": "menu_human", "title": "Talk to Sales", "description": "Chat with our sales team",
             "section": "Sales", "icon": "🙋", "sort_order": 4, "requires_feature": "human_handover", "flow": "book_callback"},
            {"id": "menu_customer_care", "title": "Customer Care", "description": "Service desk phone & email",
             "section": "Support", "icon": "🆘", "sort_order": 5, "intent": "support_request"},
        ],
    },
    "intents": _intents(
        _GREETING,
        {"name": "model_enquiry", "examples": ["show me your cars", "City features", "what models do you have"],
         "keywords": ["model", "models", "car", "cars", "vehicle", "sedan", "suv", "city", "jazz", "amaze", "elevate",
                      "our cars"],
         "requires_feature": "offerings"},
        {"name": "brochure_request", "examples": ["send brochure", "pdf specs"],
         "keywords": ["brochure", "pdf", "catalog", "catalogue", "specs sheet"],
         "requires_feature": "brochure_pdf"},
        {"name": "test_drive", "examples": ["book a test drive", "I want a test drive", "home test drive"],
         "keywords": ["test drive", "testdrive", "demo drive", "trial drive"],
         "requires_feature": "callback", "flow": "book_callback"},
        {"name": "onroad_price", "examples": ["get on road price", "on-road price", "ex showroom vs on road"],
         "keywords": ["on road", "on-road", "onroad", "on road price", "ex showroom", "quotation"],
         "requires_feature": "quote", "flow": "get_quote"},
        {"name": "warranty", "examples": ["is this under warranty", "warranty claim"],
         "keywords": ["warranty", "guarantee", "goodwill", "extended warranty"]},
        _COMPLAINT,
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "intelligence": _AUTOMOTIVE_INTELLIGENCE,
    "guardrails": {
        "never_state": ["guaranteed repair time", "legal liability admission", "unauthorized recall status"],
        "escalate_keywords": [
            "brake failed", "fire", "smoke", "accident", "airbag", "cannot steer", "lost steering",
        ],
        "escalation_message": (
            "This sounds urgent for your safety. Please stay safe — I'm connecting you with our team now."
        ),
        "forbidden_terms": ["add to cart", "buy now", "checkout"],
    },
    "business_hours": {
        "timezone": "Asia/Kolkata",
        "open": "09:00", "close": "19:00", "open_days": [0, 1, 2, 3, 4, 5, 6],
    },
}


# ── spiritual (melas / yatras / pilgrimages / temples) ────────────────────

def _spiritual_topic_rows(
    prefix: str,
    place: str,
    *,
    exclude: frozenset[str] | None = None,
    specs: List[tuple] | None = None,
) -> List[Dict[str, Any]]:
    """Leaf topics under one mela / yatra / pilgrimage / temple group."""
    skip = exclude or frozenset()
    topic_specs = specs or [
        ("guide", "Spiritual Guide", f"Guidance for {place}"),
        ("darshan", "Temple Darshan", f"Darshan at {place}"),
        ("arti", "Temple Arti", f"Arti timings at {place}"),
        ("stay", "Accommodation", f"Stay near {place}"),
        ("travel", "Travel Assist", f"Travel help for {place}"),
        ("bathing", "Holy Bathing", f"Bathing / rituals at {place}"),
        ("calendar", "Calendar", f"Dates & calendar for {place}"),
        ("emergency", "Emergency", f"Emergency help at {place}"),
    ]
    rows: List[Dict[str, Any]] = []
    for i, (suffix, title, desc) in enumerate(topic_specs):
        if suffix in skip:
            continue
        intent = f"{prefix}_{suffix}"
        rows.append({
            "id": f"menu_{intent}",
            "title": title[:20],
            "description": desc[:72],
            "section": "Topics",
            "icon": "",
            "sort_order": i,
            "enabled": True,
            "intent": intent,
        })
    return rows


def _spiritual_topic_intents(
    prefix: str,
    place: str,
    *,
    exclude: frozenset[str] | None = None,
    labels: Dict[str, str] | None = None,
) -> List[Dict[str, Any]]:
    skip = exclude or frozenset()
    label_map = labels or {
        "guide": "Spiritual Guide",
        "darshan": "Temple Darshan",
        "arti": "Temple Arti",
        "stay": "Accommodation",
        "travel": "Travel Assistance",
        "bathing": "Holy Bathing",
        "calendar": "Calendar",
        "emergency": "Emergency Help",
    }
    out: List[Dict[str, Any]] = []
    for suffix, label in label_map.items():
        if suffix in skip:
            continue
        name = f"{prefix}_{suffix}"
        # Never use bare topic tags ("travel", "prasad", "Spiritual Guide") as
        # free-text keywords — they collide across every entity and pull the
        # wrong temple/product into answers. Scope keywords to the place.
        out.append({
            "name": name,
            "examples": [f"{place} {label}", f"{place} {suffix}", label],
            "keywords": [
                f"{place.lower()} {suffix}",
                f"{place.lower()} {label.lower()}",
                place.lower(),
            ],
            "answer": (
                f"*{place} — {label}*\n\n"
                f"Ask your question about {label.lower()} at {place}, e.g.\n"
                f"_{place} {label.lower()} timings_ or _{place} how to reach_."
            ),
            "enabled": True,
        })
    return out


# Char Dham / Sapta Puri leaf topics (no calendar / holy bathing).
_PILGRIMAGE_TOPIC_LABELS: Dict[str, str] = {
    "guide": "Spiritual Guide",
    "darshan": "Temple Darshan",
    "arti": "Temple Arti",
    "stay": "Accommodation",
    "travel": "Travel Assist",
    "history": "History",
    "nearby": "Nearby Places",
    "emergency": "Emergency Helpline",
}


def _pilgrimage_topic_specs(place: str) -> List[tuple]:
    """Topic rows for Char Dham temples and Sapta Puri cities."""
    return [
        ("guide", "Spiritual Guide", f"Guidance for {place}"),
        ("darshan", "Temple Darshan", f"Darshan at {place}"),
        ("arti", "Temple Arti", f"Arti timings at {place}"),
        ("stay", "Accommodation", f"Stay near {place}"),
        ("travel", "Travel Assist", f"Travel help for {place}"),
        ("history", "History", f"History of {place}"),
        ("nearby", "Nearby Places", f"Nearby places to visit around {place}"),
        (
            "emergency",
            "Emergency Helpline",
            f"Emergency helpline & services at {place}",
        ),
    ]


# Extra Melas from Mela.pdf (keep Kumbh + Gangasagar untouched; add these 8).
_EXTRA_MELAS: List[tuple] = [
    ("ardha_kumbh", "Ardha Kumbh Mela", "Prayagraj / Haridwar · half Kumbh"),
    ("purna_kumbh", "Purna Kumbh Mela", "Full 12-year Kumbh cycle"),
    ("magh", "Magh Mela", "Prayagraj Magh bathing fair"),
    ("pushkar", "Pushkar Mela", "Pushkar camel fair · Rajasthan"),
    ("sonepur", "Sonepur Mela", "Harihar Kshetra fair · Bihar"),
    ("ambubachi", "Ambubachi Mela", "Kamakhya Temple · Assam"),
    ("bhavnath", "Bhavnath Mela", "Bhavnath Mahadev · Junagadh"),
    ("nauchandi", "Nauchandi Mela", "Nauchandi fair · Meerut"),
]


def _extra_mela_chooser_rows() -> List[Dict[str, Any]]:
    """Melas list rows for the 8 PDF melas (after Kumbh + Gangasagar)."""
    rows: List[Dict[str, Any]] = []
    for i, (slug, title, desc) in enumerate(_EXTRA_MELAS):
        menu_id = f"menu_{slug}"
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": desc[:72],
            "section": "Melas",
            "icon": "",
            "sort_order": 2 + i,  # after Kumbh (0) and Gangasagar (1)
            "enabled": True,
            "opens_submenu": menu_id,
        })
    return rows


def _extra_mela_topic_submenus() -> Dict[str, List[Dict[str, Any]]]:
    """Per-mela topic leaves for the 8 PDF melas (same topics as Kumbh/Gangasagar)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for slug, title, _desc in _EXTRA_MELAS:
        out[f"menu_{slug}"] = _spiritual_topic_rows(slug, title)
    return out


def _extra_mela_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _EXTRA_MELAS:
        out.extend(_spiritual_topic_intents(slug, title))
    return out


# Char Dham — four abodes → per-temple topic menus (answers from FAQ/KB).
_CHAR_DHAM_TEMPLES: List[tuple] = [
    ("gangotri", "Gangotri Temple", "Gangotri Temple · Uttarakhand"),
    ("yamunotri", "Yamunotri Temple", "Yamunotri Temple · Uttarakhand"),
    ("kedarnath", "Kedarnath Temple", "Kedarnath Temple · Uttarakhand"),
    ("badrinath", "Badrinath Temple", "Badrinath Temple · Uttarakhand"),
]

# Sapta Puri — seven holy cities → per-city topic menus (answers from FAQ/KB).
_SAPTA_PURI_CITIES: List[tuple] = [
    ("ayodhya", "Ayodhya", "UP — Birthplace of Lord Ram & Ram Janmabhoomi"),
    ("mathura", "Mathura", "UP — Birthplace of Lord Krishna & Janmasthan"),
    ("haridwar", "Haridwar", "UK — Gateway to the Gods & Har Ki Pauri"),
    ("varanasi", "Varanasi", "UP — City of Shiva & Kashi Vishwanath"),
    ("kanchipuram", "Kanchipuram", "TN — City of 1,000 Temples (Shaiva & Vaishnava)"),
    ("ujjain", "Ujjain", "MP — City of Mahakaleshwar Jyotirlinga"),
    ("dwarka", "Dwarka", "Gujarat — Kingdom of Lord Krishna & Dwarkadhish"),
]


def _char_dham_submenus() -> Dict[str, List[Dict[str, Any]]]:
    """Char Dham → 4 temples → topic leaves (DB/LLM synthesis, not hardcoded)."""
    rows: List[Dict[str, Any]] = []
    out: Dict[str, List[Dict[str, Any]]] = {}
    for i, (slug, title, desc) in enumerate(_CHAR_DHAM_TEMPLES):
        menu_id = f"menu_cd_{slug}"
        place = title  # titles already carry the "Temple" suffix
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": desc[:72],
            "section": "Char Dham",
            "icon": "",
            "sort_order": i,
            "enabled": True,
            "opens_submenu": menu_id,
        })
        out[menu_id] = _spiritual_topic_rows(
            f"cd_{slug}", place, specs=_pilgrimage_topic_specs(place),
        )
    out["menu_char_dham"] = rows
    return out


def _sapta_puri_submenus() -> Dict[str, List[Dict[str, Any]]]:
    """Sapta Puri → 7 cities → topic leaves (DB/LLM synthesis, not hardcoded)."""
    rows: List[Dict[str, Any]] = []
    out: Dict[str, List[Dict[str, Any]]] = {}
    for i, (slug, title, desc) in enumerate(_SAPTA_PURI_CITIES):
        menu_id = f"menu_sp_{slug}"
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": desc[:72],
            "section": "Sapta Puri",
            "icon": "",
            "sort_order": i,
            "enabled": True,
            "opens_submenu": menu_id,
        })
        out[menu_id] = _spiritual_topic_rows(
            f"sp_{slug}", title, specs=_pilgrimage_topic_specs(title),
        )
    out["menu_sapta_puri"] = rows
    return out


def _char_dham_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _CHAR_DHAM_TEMPLES:
        out.extend(_spiritual_topic_intents(
            f"cd_{slug}", title, labels=_PILGRIMAGE_TOPIC_LABELS,
        ))
    return out


def _sapta_puri_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _SAPTA_PURI_CITIES:
        out.extend(_spiritual_topic_intents(
            f"sp_{slug}", title, labels=_PILGRIMAGE_TOPIC_LABELS,
        ))
    return out


# Additional default yatras under Melas → Yatras (besides Jagannath Rath).
# Same leaf-topic pattern as Rath Yatra: guide / darshan / arti / stay /
# travel / calendar / emergency — no Holy Bathing.
_EXTRA_YATRAS: List[tuple] = [
    # Row titles stay <= 20 chars (apply_localized_titles truncates to 20).
    ("kailash_yatra", "Kailash Mansarovar", "Kailash Mansarovar Yatra · Lake Mansarovar"),
    ("kanwar_yatra", "Kanwar Yatra", "Kanwar Yatra · sacred water offering"),
    ("amarnath_yatra", "Amarnath Yatra", "Amarnath Cave Yatra · Pahalgam"),
    ("shirdi_yatra", "Shirdi Sai Yatra", "Shirdi Sai Baba · darshan & stay"),
]


def _extra_yatra_rows() -> List[Dict[str, Any]]:
    """Chooser rows under ``menu_yatras`` (default yatras, incl. Rath Yatra)."""
    rows: List[Dict[str, Any]] = [
        {
            "id": "menu_rath_yatra",
            "title": "Jagannath Rath",
            "description": "Puri Rath Yatra",
            "section": "Yatras",
            "sort_order": 0,
            "enabled": True,
            "opens_submenu": "menu_rath_yatra",
        },
    ]
    for i, (slug, title, desc) in enumerate(_EXTRA_YATRAS, start=1):
        menu_id = f"menu_{slug}"
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": desc[:72],
            "section": "Yatras",
            "sort_order": i,
            "enabled": True,
            "opens_submenu": menu_id,
        })
    return rows


def _extra_yatra_submenus() -> Dict[str, List[Dict[str, Any]]]:
    """Per-yatra topic leaves (FAQ/KB + LLM synthesis, not hardcoded)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for slug, title, _desc in _EXTRA_YATRAS:
        out[f"menu_{slug}"] = _spiritual_topic_rows(
            slug, title, exclude=frozenset({"bathing"}),
        )
    return out


def _extra_yatra_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _EXTRA_YATRAS:
        out.extend(_spiritual_topic_intents(
            slug, title, exclude=frozenset({"bathing"}),
        ))
    return out


# Top 10 North / South temples (from top-10 north,south.pdf) → per-temple topics.
_NORTH_TEMPLES: List[tuple] = [
    ("kashi_vishwanath", "Kashi Vishwanath", "Varanasi, UP — Shri Kashi Vishwanath"),
    ("ram_janmabhoomi", "Ram Janmabhoomi", "Ayodhya, UP — Shri Ram Janmabhoomi Mandir"),
    ("banke_bihari", "Banke Bihari", "Vrindavan, UP — Banke Bihari Temple"),
    ("sankat_mochan", "Sankat Mochan", "Varanasi, UP — Sankat Mochan Hanuman"),
    ("vaishno_devi", "Vaishno Devi", "Katra, J&K — Mata Vaishno Devi"),
    ("amarnath", "Amarnath", "Pahalgam, J&K — Amarnath Cave Yatra"),
    ("krishna_janmabhoomi", "Krishna Janmasthan", "Mathura, UP — Shri Krishna Janmabhoomi"),
    ("shrinathji", "Shrinathji", "Nathdwara, Rajasthan — Shrinathji Temple"),
    ("akshardham", "Akshardham", "Delhi — Swaminarayan Akshardham"),
    ("brahma_pushkar", "Brahma Pushkar", "Pushkar, Rajasthan — Brahma Mandir"),
]

_SOUTH_TEMPLES: List[tuple] = [
    ("tirumala", "Tirumala Balaji", "Tirumala, AP — Sri Venkateswara Swami"),
    ("meenakshi", "Meenakshi", "Madurai, TN — Meenakshi Amman Temple"),
    ("udupi_krishna", "Udupi Krishna", "Udupi, Karnataka — Sri Krishna Matha"),
    ("padmanabhaswamy", "Padmanabhaswamy", "Thiruvananthapuram — Sree Padmanabhaswamy"),
    ("sabarimala", "Sabarimala", "Kerala — Sree Dharma Sastha"),
    ("brihadeeswarar", "Brihadeeswarar", "Thanjavur, TN — Big Temple"),
    ("ranganathaswamy", "Ranganathaswamy", "Srirangam, TN — Śrīrangam Temple"),
    ("guruvayur", "Guruvayur", "Kerala — Sri Krishna Temple"),
    ("kalahasti", "Kalahasti", "Srikalahasti, AP — Sri Kalahastiswara"),
    ("dharmasthala", "Dharmasthala", "Karnataka — Sri Manjunatha Temple"),
]


# North / South temple topics: merged darshan/arti; nearby + history (no bathing/calendar).
_REGION_TEMPLE_TOPIC_LABELS: Dict[str, str] = {
    "guide": "Spiritual Guide",
    "darshan_arti": "Darshan & Arti",
    "stay": "Accommodation",
    "travel": "Travel Assist",
    "nearby": "Nearby Places",
    "history": "History",
    "emergency": "Emergency",
}


def _region_temple_topic_specs(place: str) -> List[tuple]:
    return [
        ("guide", "Spiritual Guide", f"Guidance for {place}"),
        ("darshan_arti", "Darshan & Arti", f"Darshan & arti timings at {place}"),
        ("stay", "Accommodation", f"Stay near {place}"),
        ("travel", "Travel Assist", f"Travel help for {place}"),
        ("nearby", "Nearby Places", f"Nearby places to visit around {place}"),
        ("history", "History", f"History of {place}"),
        ("emergency", "Emergency", f"Emergency help at {place}"),
    ]


def _region_temple_submenus(
    parent_id: str,
    temples: List[tuple],
    *,
    prefix: str,
    section: str,
) -> Dict[str, List[Dict[str, Any]]]:
    """Region chooser → temple list → topic leaves (FAQ/KB + LLM)."""
    rows: List[Dict[str, Any]] = []
    out: Dict[str, List[Dict[str, Any]]] = {}
    for i, (slug, title, desc) in enumerate(temples):
        menu_id = f"menu_{prefix}_{slug}"
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": desc[:72],
            "section": section,
            "icon": "",
            "sort_order": i,
            "enabled": True,
            "opens_submenu": menu_id,
        })
        out[menu_id] = _spiritual_topic_rows(
            f"{prefix}_{slug}",
            title,
            specs=_region_temple_topic_specs(title),
        )
    out[parent_id] = rows
    return out


def _north_temple_submenus() -> Dict[str, List[Dict[str, Any]]]:
    return _region_temple_submenus(
        "menu_north_temples",
        _NORTH_TEMPLES,
        prefix="nt",
        section="North Temples",
    )


def _south_temple_submenus() -> Dict[str, List[Dict[str, Any]]]:
    return _region_temple_submenus(
        "menu_south_temples",
        _SOUTH_TEMPLES,
        prefix="st",
        section="South Temples",
    )


def _north_temple_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _NORTH_TEMPLES:
        out.extend(_spiritual_topic_intents(
            f"nt_{slug}", title, labels=_REGION_TEMPLE_TOPIC_LABELS,
        ))
    return out


def _south_temple_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, _desc in _SOUTH_TEMPLES:
        out.extend(_spiritual_topic_intents(
            f"st_{slug}", title, labels=_REGION_TEMPLE_TOPIC_LABELS,
        ))
    return out


# 12 Jyotirlingas — temple list + per-temple topic menus (defaults only; answers
# come from tenant FAQ/KB via synthesis, same as other spiritual stubs).
_JYOTIRLING_TEMPLES: List[tuple] = [
    ("somnath", "Somnath", "Gujarat"),
    ("mallikarjuna", "Mallikarjuna", "Andhra Pradesh"),
    ("mahakaleshwar", "Mahakaleshwar", "Madhya Pradesh"),
    ("omkareshwar", "Omkareshwar", "Madhya Pradesh"),
    ("kedarnath", "Kedarnath", "Uttarakhand"),
    ("bhimashankar", "Bhimashankar", "Maharashtra"),
    ("kashi_vishwanath", "Kashi Vishwanath", "Uttar Pradesh"),
    ("trimbakeshwar", "Trimbakeshwar", "Maharashtra"),
    ("vaidyanath", "Vaidyanath", "Jharkhand"),
    ("nageshwar", "Nageshwar", "Gujarat"),
    ("ramanathaswamy", "Ramanathaswamy", "Tamil Nadu"),
    ("grishneshwar", "Grishneshwar", "Maharashtra"),
]

_JYOTIRLING_TOPIC_SPECS: List[tuple] = [
    ("overview", "Temple Guide", "Overview & location"),
    ("reach", "How to Reach", "Airport · rail · road"),
    ("stay", "Stay", "Nearby accommodation"),
    ("prasad", "Prasad", "Prasad & portals"),
    ("nearby", "Nearby Places", "Places to visit"),
    ("senior", "Senior Help", "Elderly facilities"),
    ("history", "History", "Legend & history"),
]


def _jyotirling_temple_rows(
    temples: List[tuple] | None = None,
    *,
    sort_start: int = 0,
) -> List[Dict[str, Any]]:
    """Temple name rows for one WhatsApp list (max 10 per menu)."""
    rows: List[Dict[str, Any]] = []
    for i, (slug, title, state) in enumerate(temples or _JYOTIRLING_TEMPLES):
        menu_id = f"menu_jy_{slug}"
        rows.append({
            "id": menu_id,
            "title": title[:24],
            "description": f"{state} · {title} Jyotirlinga"[:72],
            "section": "Jyotirlingas",
            "icon": "",
            "sort_order": sort_start + i,
            "enabled": True,
            "opens_submenu": menu_id,
        })
    return rows


def _jyotirling_topic_rows(slug: str, place: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for i, (suffix, title, desc) in enumerate(_JYOTIRLING_TOPIC_SPECS):
        intent = f"jy_{slug}_{suffix}"
        rows.append({
            "id": f"menu_{intent}",
            "title": title[:20],
            "description": desc[:72],
            "section": "Topics",
            "icon": "",
            "sort_order": i,
            "enabled": True,
            "intent": intent,
        })
    return rows


def _jyotirling_submenus() -> Dict[str, List[Dict[str, Any]]]:
    """12 Jyotirlingas → chooser (2 menus) → temple lists → per-temple topics."""
    first_ten = _JYOTIRLING_TEMPLES[:10]
    rest = _JYOTIRLING_TEMPLES[10:]
    out: Dict[str, List[Dict[str, Any]]] = {
        # Tap "12 Jyotirlingas" first shows these two menus (WhatsApp 10-row cap).
        "menu_jyotirling": [
            {
                "id": "menu_jyotirling_set1",
                "title": "Jyotirlingas 1-10",
                "description": "Somnath to Nageshwar",
                "section": "Jyotirlingas",
                "icon": "",
                "sort_order": 0,
                "enabled": True,
                "opens_submenu": "menu_jyotirling_set1",
            },
            {
                "id": "menu_jyotirling_more",
                "title": "More Jyotirlingas",
                "description": "Rameswaram · Grishneshwar",
                "section": "Jyotirlingas",
                "icon": "",
                "sort_order": 1,
                "enabled": True,
                "opens_submenu": "menu_jyotirling_more",
            },
        ],
        "menu_jyotirling_set1": _jyotirling_temple_rows(first_ten, sort_start=0),
        "menu_jyotirling_more": _jyotirling_temple_rows(rest, sort_start=10),
    }
    for slug, title, _state in _JYOTIRLING_TEMPLES:
        out[f"menu_jy_{slug}"] = _jyotirling_topic_rows(slug, f"{title} Jyotirlinga")
    return out


def _jyotirling_intents() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for slug, title, state in _JYOTIRLING_TEMPLES:
        place = f"{title} Jyotirlinga"
        for suffix, label, _desc in _JYOTIRLING_TOPIC_SPECS:
            out.append({
                "name": f"jy_{slug}_{suffix}",
                "examples": [f"{title} {label}", f"{place} {suffix}", label],
                # Place-scoped keywords only — bare "prasad"/"reach"/"stay"
                # previously matched Somnath (or any Jyotirlinga) for every temple.
                "keywords": [
                    f"{title.lower()} {suffix}",
                    f"{title.lower()} {label.lower()}",
                    f"{place.lower()} {suffix}",
                    title.lower(),
                    slug.replace("_", " "),
                ],
                "answer": (
                    f"*{place} — {label}*\n\n"
                    f"Ask your question about {label.lower()} at {place}, e.g.\n"
                    f"_{place} {label.lower()}_ or _{place} how to reach_."
                ),
                "enabled": True,
            })
    return out


_SPIRITUAL = {
    "vertical": "spiritual",
    "display_name": "Universal Spiritual AI",
    "brand": {
        "name": "Universal Spiritual AI",
        "bot_name": "Aastha",
        "tagline": "AI companion for Melas, Yatras and pilgrimage places",
        "signature": "May peace and blessings be with you. — Aastha",
    },
    "prompt": {
        "name": "Spiritual Guide",
        "tone": "warm, respectful, and clear",
        "industry": "spiritual travel, pilgrimage and temple guidance",
        "domain_specific_queries": (
            "melas, yatras, pilgrimages, temples, darshan, arti, bathing, "
            "travel, stay, calendar, or emergency help"
        ),
        "domain_specific_topics": (
            "Kumbh Mela, Gangasagar, Rath Yatra, Char Dham, Sapta Puri, "
            "Jyotirlingas, temple darshan, arti timings, how to reach, stay"
        ),
        "support_trigger_topics": (
            "lost and found, medical emergency, crowd issues, booking disputes, refunds"
        ),
        "complex_topics": (
            "multi-stop yatra planning, group pilgrimage logistics, special darshan, "
            "accessibility needs"
        ),
        "listing_type": "melas, yatras, pilgrimages, or temples",
        "keywords": [
            "mela", "yatra", "pilgrimage", "temple", "darshan", "arti", "kumbh",
            "gangasagar", "jyotirling", "char dham", "spiritual", "tirth",
        ],
    },
    "features": {
        "cart": False, "buy_now": False, "orders": False, "track_order": False,
        "returns": False, "brochure_pdf": False, "distributors": False,
        "offerings": False, "offering_details": False,
        "lead_capture": True, "quote": False, "callback": True, "book_appointment": False,
        "handoff": True, "faq": True, "kb": True, "complaints": True, "campaigns": False,
        "human_handover": True,
        # Opt-in: most tenants want English-only. Enable for EN/HI/BN picker.
        "language_menu": False,
    },
    "vocabulary": {
        "item_noun": "paths", "item_noun_singular": "path",
        "browse_label": "Options", "catalog_label": "Guide",
        "catalog_noun": "guide",
        "order_noun": "request", "order_noun_plural": "requests",
        "cart_noun": "shortlist", "checkout_label": "Continue",
        "brochure_label": "Guide", "brochure_noun": "guide",
        "offer_noun": "seva", "offer_noun_plural": "sevas",
        "lead_noun": "enquiry", "enquiry_label": "Enquire",
        "quote_label": "Get Details", "callback_label": "Request a Callback",
        "support_label": "Help", "track_label": "Track Request",
    },
    "menu": {
        "key": "kb_main",
        "body": "Namaste. Choose a path:\nMelas · Yatras · Pilgrimages · Temples\n\nOr type your question directly.",
        "footer": "Or type your question directly",
        "button_text": "Show Options",
        "buttons": [
            # lang_* + Change Language are injected by ensure_language_menu().
            {
                "id": "menu_melas",
                "title": "Melas",
                "description": "Kumbh · Gangasagar · 8 more",
                "section": "Paths",
                "icon": "",
                "sort_order": 10,
                "enabled": True,
                "opens_submenu": "menu_melas",
            },
            {
                "id": "menu_yatras",
                "title": "Yatras",
                "description": "Jagannath Rath Yatra",
                "section": "Paths",
                "icon": "",
                "sort_order": 11,
                "enabled": True,
                "opens_submenu": "menu_yatras",
            },
            {
                "id": "menu_pilgrimages",
                "title": "Pilgrimages",
                "description": "Char Dham · Sapta Puri",
                "section": "Paths",
                "icon": "",
                "sort_order": 12,
                "enabled": True,
                "opens_submenu": "menu_pilgrimages",
            },
            {
                "id": "menu_temples",
                "title": "Temples",
                "description": "North · South · Jyotirling",
                "section": "Paths",
                "icon": "",
                "sort_order": 13,
                "enabled": True,
                "opens_submenu": "menu_temples",
            },
        ],
        "submenus": {
            "menu_melas": [
                {
                    "id": "menu_kumbh",
                    "title": "Kumbh Mela",
                    "description": "Sangam · bathing · stay",
                    "section": "Melas",
                    "sort_order": 0,
                    "enabled": True,
                    "opens_submenu": "menu_kumbh",
                },
                {
                    "id": "menu_gangasagar",
                    "title": "Gangasagar Mela",
                    "description": "Kapil Muni · bathing · stay",
                    "section": "Melas",
                    "sort_order": 1,
                    "enabled": True,
                    "opens_submenu": "menu_gangasagar",
                },
                *_extra_mela_chooser_rows(),
            ],
            # Default yatras: Jagannath Rath + Kailash Mansarovar / Kanwar /
            # Amarnath / Shirdi Sai (each opens its own topic submenu).
            "menu_yatras": _extra_yatra_rows(),
            "menu_pilgrimages": [
                {
                    "id": "menu_char_dham",
                    "title": "Char Dham",
                    "description": "Four sacred abodes",
                    "section": "Pilgrimages",
                    "sort_order": 0,
                    "enabled": True,
                    "opens_submenu": "menu_char_dham",
                },
                {
                    "id": "menu_sapta_puri",
                    "title": "Sapta Puri",
                    "description": "Seven holy cities",
                    "section": "Pilgrimages",
                    "sort_order": 1,
                    "enabled": True,
                    "opens_submenu": "menu_sapta_puri",
                },
            ],
            "menu_temples": [
                {
                    "id": "menu_north_temples",
                    "title": "North Temples",
                    "description": "North India temples",
                    "section": "Temples",
                    "sort_order": 0,
                    "enabled": True,
                    "opens_submenu": "menu_north_temples",
                },
                {
                    "id": "menu_south_temples",
                    "title": "South Temples",
                    "description": "South India temples",
                    "section": "Temples",
                    "sort_order": 1,
                    "enabled": True,
                    "opens_submenu": "menu_south_temples",
                },
                {
                    "id": "menu_jyotirling",
                    "title": "12 Jyotirlingas",
                    "description": "Jyotirling pilgrimage",
                    "section": "Temples",
                    "sort_order": 2,
                    "enabled": True,
                    "opens_submenu": "menu_jyotirling",
                },
            ],
            "menu_kumbh": _spiritual_topic_rows("kumbh", "Kumbh Mela"),
            "menu_gangasagar": _spiritual_topic_rows("gangasagar", "Gangasagar Mela"),
            # 8 additional melas from Mela.pdf (topics same as Kumbh/Gangasagar).
            **_extra_mela_topic_submenus(),
            # Rath Yatra has no Holy Bathing topic (pilgrim guide focuses on darshan/travel).
            "menu_rath_yatra": _spiritual_topic_rows(
                "rath_yatra",
                "Jagannath Rath Yatra",
                exclude=frozenset({"bathing"}),
            ),
            # Kailash Mansarovar / Kanwar / Amarnath / Shirdi Sai yatras.
            **_extra_yatra_submenus(),
            # Char Dham / Sapta Puri / North / South → places → topic leaves (FAQ/KB + LLM).
            **_char_dham_submenus(),
            **_sapta_puri_submenus(),
            **_north_temple_submenus(),
            **_south_temple_submenus(),
            # 12 Jyotirlingas → 2 menus (1-10 / more) → temples (WhatsApp 10-row cap).
            **_jyotirling_submenus(),
        },
    },
    "intents": _intents(
        _GREETING,
        *_spiritual_topic_intents("kumbh", "Kumbh Mela"),
        *_spiritual_topic_intents("gangasagar", "Gangasagar Mela"),
        *_extra_mela_intents(),
        *_spiritual_topic_intents(
            "rath_yatra",
            "Jagannath Rath Yatra",
            exclude=frozenset({"bathing"}),
        ),
        *_extra_yatra_intents(),
        *_char_dham_intents(),
        *_sapta_puri_intents(),
        *_north_temple_intents(),
        *_south_temple_intents(),
        *_jyotirling_intents(),
        _SUPPORT,
        _CONTACT_HUMAN,
    ),
    "guardrails": {
        "never_state": [
            "guaranteed darshan time",
            "guaranteed room availability",
            "medical diagnosis",
        ],
        "escalate_keywords": [
            "lost child", "medical emergency", "ambulance", "stampede", "crowd crush",
        ],
        "escalation_message": (
            "This sounds urgent. Please stay safe — I'm connecting you with our team now."
        ),
        "forbidden_terms": ["add to cart", "buy now", "checkout"],
    },
    "business_hours": {
        "timezone": "Asia/Kolkata",
        "open": "06:00", "close": "22:00", "open_days": [0, 1, 2, 3, 4, 5, 6],
    },
}


VERTICAL_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "ecommerce": _ECOMMERCE,
    "it_software": _IT_SOFTWARE,
    "tours_travel": _TOURS_TRAVEL,
    "banking": _BANKING,
    "finance": _FINANCE,
    "healthcare": _HEALTHCARE,
    "real_estate": _REAL_ESTATE,
    "automotive": _AUTOMOTIVE,
    "spiritual": _SPIRITUAL,
    "generic": _GENERIC,
}


# Verticals that ship Projects / Technologies / Careers / Benefits as first-class pages.
_VERTICALS_WITH_COMPANY_INFO = frozenset({"it_software"})


def ensure_company_info_page_intents(intents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Guarantee projects/technologies/careers/benefits exist (IT tenants only)."""
    by_name = {i.get("name"): dict(i) for i in intents if isinstance(i, dict) and i.get("name")}
    for page in _COMPANY_INFO_PAGES:
        name = page["name"]
        if name not in by_name:
            by_name[name] = dict(page)
            continue
        existing = by_name[name]
        # Fill missing answer / keywords / examples without wiping richer vertical copy
        for key in ("answer", "keywords", "examples"):
            if not existing.get(key) and page.get(key):
                existing[key] = deepcopy(page[key])
        existing.setdefault("enabled", True)
        by_name[name] = existing
    # Keep original order, append any newly added info pages at the end
    ordered: List[Dict[str, Any]] = []
    seen = set()
    for i in intents:
        n = i.get("name") if isinstance(i, dict) else None
        if n and n in by_name and n not in seen:
            ordered.append(by_name[n])
            seen.add(n)
    for page in _COMPANY_INFO_PAGES:
        if page["name"] not in seen:
            ordered.append(by_name[page["name"]])
            seen.add(page["name"])
    for n, i in by_name.items():
        if n not in seen:
            ordered.append(i)
    return ordered


def strip_company_info_page_intents(intents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop IT-only info-page intents from non-IT vertical configs."""
    drop = {p["name"] for p in _COMPANY_INFO_PAGES}
    return [i for i in intents if not (isinstance(i, dict) and i.get("name") in drop)]


def scrub_company_info_pages(layer: Dict[str, Any]) -> Dict[str, Any]:
    """Remove IT-only info pages (intents + menu buttons) from a profile layer.

    Used when resolving non-IT tenants so a prior kit upload or global ensure
    cannot leave Technologies / Careers on a banking menu.

    Only the standard IT menu row ids are dropped — never every button whose
    intent happens to be ``benefits`` / ``careers`` (PDF rows like "Why Us"
    with action ``benefits`` must survive publish).
    """
    if "intents" in layer and isinstance(layer["intents"], list):
        layer["intents"] = strip_company_info_page_intents(list(layer["intents"]))
    menu = layer.get("menu")
    if isinstance(menu, dict) and isinstance(menu.get("buttons"), list):
        _it_menu_ids = {
            "menu_technologies", "menu_projects", "menu_careers", "menu_benefits",
        }
        menu["buttons"] = [
            b for b in menu["buttons"]
            if not (isinstance(b, dict) and str(b.get("id") or "") in _it_menu_ids)
        ]
    return layer


def _vertical_default_button_ids(vertical: str) -> set[str]:
    layer = VERTICAL_DEFAULTS.get(vertical) or VERTICAL_DEFAULTS["generic"]
    menu = layer.get("menu") or {}
    buttons = menu.get("buttons") if isinstance(menu, dict) else None
    out: set[str] = set()
    if isinstance(buttons, list):
        for b in buttons:
            if isinstance(b, dict) and b.get("id"):
                out.add(str(b["id"]))
    return out


def _vertical_default_intent_names(vertical: str) -> set[str]:
    layer = VERTICAL_DEFAULTS.get(vertical) or VERTICAL_DEFAULTS["generic"]
    intents = layer.get("intents") or []
    out: set[str] = set()
    if isinstance(intents, list):
        for i in intents:
            if isinstance(i, dict) and i.get("name"):
                out.add(str(i["name"]))
    return out


def foreign_vertical_menu_button_ids(vertical: str | None) -> set[str]:
    """Menu button ids that belong only to other verticals' defaults.

    Shared ids (e.g. ``menu_callback``, ``menu_human``) appear in this vertical
    too and are kept. Custom ids that appear in no vertical pack are kept.
    """
    own = _vertical_default_button_ids(vertical or "generic")
    foreign_only: set[str] = set()
    for other in VERTICAL_DEFAULTS:
        if other == (vertical or "generic"):
            continue
        for bid in _vertical_default_button_ids(other):
            if bid not in own:
                foreign_only.add(bid)
    return foreign_only


def foreign_vertical_default_button_titles(vertical: str | None) -> Dict[str, str]:
    """Foreign default button id → one canned title (first seen; for tests/docs)."""
    multi = foreign_vertical_default_button_title_sets(vertical)
    return {bid: sorted(titles)[0] for bid, titles in multi.items() if titles}


def foreign_vertical_default_button_title_sets(vertical: str | None) -> Dict[str, set[str]]:
    """Foreign default button id → all canned titles used by other vertical kits."""
    own = _vertical_default_button_ids(vertical or "generic")
    out: Dict[str, set[str]] = {}
    for other, layer in VERTICAL_DEFAULTS.items():
        if other == (vertical or "generic"):
            continue
        menu = (layer.get("menu") or {}) if isinstance(layer, dict) else {}
        buttons = menu.get("buttons") if isinstance(menu, dict) else None
        if not isinstance(buttons, list):
            continue
        for b in buttons:
            if not isinstance(b, dict) or not b.get("id"):
                continue
            bid = str(b["id"])
            if bid in own:
                continue
            title = str(b.get("title") or "").strip()
            if title:
                out.setdefault(bid, set()).add(title)
    return out


def foreign_vertical_intent_names(vertical: str | None) -> set[str]:
    """Intent names that belong only to other verticals' defaults."""
    own = _vertical_default_intent_names(vertical or "generic")
    foreign_only: set[str] = set()
    for other in VERTICAL_DEFAULTS:
        if other == (vertical or "generic"):
            continue
        for name in _vertical_default_intent_names(other):
            if name not in own:
                foreign_only.add(name)
    return foreign_only


# Location / nearest-branch interactive rows are unused product-wide.
_LOCATION_MENU_BUTTON_IDS = frozenset({
    "menu_branch", "menu_location", "menu_nearest_branch", "share_location",
    "nearest_branch", "find_branch", "locate_us", "get_directions",
    "send_location", "share_your_location",
})
_LOCATION_MENU_INTENT_NAMES = frozenset({
    "branch_locator", "branch_support", "nearest_branch", "share_location",
})
_LOCATION_MENU_TITLE_RE = re.compile(
    r"\b("
    r"nearest\s+branch|share\s+(your\s+)?location|send\s+location|"
    r"find\s+(my\s+)?(nearest\s+)?branch|branch\s*&\s*support|"
    r"branch\s+and\s+support|locate\s+us|get\s+directions|"
    r"atm\s+locator|branch\s+locator"
    r")\b",
    re.IGNORECASE,
)


def _is_unused_location_menu_button(button: Dict[str, Any]) -> bool:
    bid = str(button.get("id") or "").strip().lower()
    intent = str(button.get("intent") or "").strip().lower()
    title = str(button.get("title") or "")
    if bid in _LOCATION_MENU_BUTTON_IDS or intent in _LOCATION_MENU_INTENT_NAMES:
        return True
    return bool(_LOCATION_MENU_TITLE_RE.search(title))


# Legacy allow-list kept for tests / docs. Runtime no longer forces this set —
# each tenant owns their home menu (add/update/delete via admin APIs).
_SPIRITUAL_MAIN_MENU_IDS = frozenset({
    "lang_en", "lang_hi", "lang_bn", "menu_change_language",
    "menu_melas", "menu_yatras", "menu_pilgrimages", "menu_temples",
})


def scrub_spiritual_main_menu(layer: Dict[str, Any]) -> Dict[str, Any]:
    """Pass-through: do not force Melas/Yatras/… on spiritual home.

    Older code dropped any home row outside ``_SPIRITUAL_MAIN_MENU_IDS``, which
    blocked per-tenant custom menus. Foreign-kit contamination is handled by
    ``scrub_foreign_vertical_artifacts`` instead. Vertical kit rows remain the
    optional starter; admins reshape via ``/menu/add|update|delete``.
    """
    return layer


_MENU_TITLE_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)


def _normalize_menu_button_title(title: str | None) -> str:
    """Strip emoji / zero-width joiners so '🛍️ View Products' == 'View Products'."""
    cleaned = _MENU_TITLE_EMOJI_RE.sub(" ", str(title or ""))
    return " ".join(cleaned.split()).casefold()


def scrub_foreign_vertical_artifacts(layer: Dict[str, Any], vertical: str | None = None) -> Dict[str, Any]:
    """Drop menu rows / intents that only exist on other vertical kits.

    Keyed merge unions button lists by id, so a contaminated publish (e.g.
    MakeMyTrip draft that once absorbed Leeway Softech / real-estate rows)
    can leave Technologies, Careers, Explore Properties on a tours menu.
    This runs after merge so runtime WhatsApp menus stay vertical-scoped.

    PDF-extracted rows that reuse a foreign id but keep a custom title
    (e.g. dealer "Why Us") are kept — only canned foreign titles are
    treated as contamination. Location / nearest-branch rows are always dropped.

    Emoji / icon prefixes on canned titles (``🛍️ View Products``) still count
    as contamination — otherwise spiritual menus keep ecommerce browse rows.
    """
    vert = str(vertical or layer.get("vertical") or "generic")
    drop_buttons = foreign_vertical_menu_button_ids(vert)
    foreign_title_sets = foreign_vertical_default_button_title_sets(vert)
    drop_intents = foreign_vertical_intent_names(vert) | _LOCATION_MENU_INTENT_NAMES
    # Common browse paraphrases that still mean the foreign kit row.
    _BROWSE_ALIASES = {
        "menu_properties": frozenset({
            "explore properties", "view properties", "our properties", "properties",
        }),
        "menu_products": frozenset({
            "view products", "browse products", "our products", "products",
            "all products",
        }),
        "menu_services": frozenset({
            "our services", "view services", "browse services", "services",
        }),
        "menu_packages": frozenset({
            "packages", "our packages", "tour packages", "browse packages",
        }),
    }

    def _is_foreign_contamination(button: Dict[str, Any]) -> bool:
        bid = str(button.get("id") or "")
        if bid not in drop_buttons:
            return False
        title = _normalize_menu_button_title(button.get("title") or "")
        canned_norms = {
            _normalize_menu_button_title(t)
            for t in (foreign_title_sets.get(bid) or set())
        }
        canned_norms.discard("")
        # Custom PDF title on a reused id → keep (e.g. dealer "Why Us").
        # Exact canned kit title (emoji-stripped) or known browse alias → drop.
        if title and title in canned_norms:
            return True
        if title and title in (_BROWSE_ALIASES.get(bid) or ()):
            return True
        if not title:
            return True
        if not canned_norms and bid in drop_buttons:
            return True
        return False

    menu = layer.get("menu")
    if isinstance(menu, dict) and isinstance(menu.get("buttons"), list):
        before = len(menu["buttons"])
        menu["buttons"] = [
            b for b in menu["buttons"]
            if not (
                isinstance(b, dict)
                and (
                    _is_foreign_contamination(b)
                    or _is_unused_location_menu_button(b)
                )
            )
        ]
        removed = before - len(menu["buttons"])
        if removed:
            logger.info(
                "SCRUB_FOREIGN_MENU | vertical=%s | removed=%d button(s)",
                vert, removed,
            )

    if isinstance(layer.get("intents"), list) and drop_intents:
        before = len(layer["intents"])
        layer["intents"] = [
            i for i in layer["intents"]
            if not (isinstance(i, dict) and str(i.get("name") or "") in drop_intents)
        ]
        removed = before - len(layer["intents"])
        if removed:
            logger.info(
                "SCRUB_FOREIGN_INTENTS | vertical=%s | removed=%d intent(s)",
                vert, removed,
            )
    return layer


def vertical_has_company_info_pages(vertical: str | None) -> bool:
    return (vertical or "") in _VERTICALS_WITH_COMPANY_INFO


# Shared conversation-language picker — every vertical / tenant gets these.
# Shown first until the user picks a language; content rows follow afterward.
LANGUAGE_MENU_BUTTONS: List[Dict[str, Any]] = [
    {
        "id": "lang_en",
        "title": "English",
        "description": "Continue in English",
        "section": "Language",
        "icon": "",
        "sort_order": -30,
        "enabled": True,
        "requires_feature": "language_menu",
        "intent": "set_language_en",
    },
    {
        "id": "lang_hi",
        "title": "Hindi",
        "description": "हिन्दी में जारी रखें",
        "section": "Language",
        "icon": "",
        "sort_order": -29,
        "enabled": True,
        "requires_feature": "language_menu",
        "intent": "set_language_hi",
    },
    {
        "id": "lang_bn",
        "title": "Bengali",
        "description": "বাংলায় চালিয়ে যান",
        "section": "Language",
        "icon": "",
        "sort_order": -28,
        "enabled": True,
        "requires_feature": "language_menu",
        "intent": "set_language_bn",
    },
    {
        "id": "menu_change_language",
        "title": "Change Language",
        "description": "English · Hindi · Bengali",
        "section": "Language",
        "icon": "",
        "sort_order": 900,
        "enabled": True,
        "requires_feature": "language_menu",
        "intent": "change_language",
    },
]

LANGUAGE_INTENTS: List[Dict[str, Any]] = [
    {
        "name": "set_language_en",
        "examples": ["english", "lang english"],
        "keywords": ["english", "lang_en"],
        "answer": "",
        "enabled": True,
        "requires_feature": "language_menu",
    },
    {
        "name": "set_language_hi",
        "examples": ["hindi", "lang hindi"],
        "keywords": ["hindi", "lang_hi"],
        "answer": "",
        "enabled": True,
        "requires_feature": "language_menu",
    },
    {
        "name": "set_language_bn",
        "examples": ["bengali", "bangla", "lang bengali"],
        "keywords": ["bengali", "bangla", "lang_bn"],
        "answer": "",
        "enabled": True,
        "requires_feature": "language_menu",
    },
    {
        "name": "change_language",
        "examples": ["change language", "switch language"],
        "keywords": ["change language", "switch language"],
        "answer": "",
        "enabled": True,
        "requires_feature": "language_menu",
    },
]


def ensure_language_menu(layer: Dict[str, Any]) -> Dict[str, Any]:
    """Guarantee EN/HI/BN + Change Language exist on any profile/defaults layer.

    Rows are gated by ``features.language_menu`` (opt-in). Idempotent keyed
    upsert by button/intent id so published tenants pick them up on rebuild
    without wiping their own menu rows. Defaults ``language_menu`` to False
    when the features block omits it.
    """
    if not isinstance(layer, dict):
        return layer

    features = layer.get("features")
    if not isinstance(features, dict):
        features = {}
        layer["features"] = features
    features.setdefault("language_menu", False)

    menu = layer.get("menu")
    if not isinstance(menu, dict):
        menu = {"key": "kb_main", "buttons": []}
        layer["menu"] = menu
    buttons = list(menu.get("buttons") or [])
    by_id = {
        str(b.get("id") or ""): b
        for b in buttons
        if isinstance(b, dict) and str(b.get("id") or "").strip()
    }
    for btn in LANGUAGE_MENU_BUTTONS:
        bid = btn["id"]
        if bid in by_id:
            existing = by_id[bid]
            if isinstance(existing, dict):
                existing["enabled"] = True
                existing.setdefault("intent", btn.get("intent"))
                existing.setdefault("title", btn.get("title"))
                existing.setdefault("description", btn.get("description"))
                existing.setdefault("section", btn.get("section"))
                if "sort_order" not in existing:
                    existing["sort_order"] = btn.get("sort_order", 0)
        else:
            buttons.append(deepcopy(btn))
    menu["buttons"] = buttons

    intents = list(layer.get("intents") or [])
    by_name = {
        str(i.get("name") or ""): i
        for i in intents
        if isinstance(i, dict) and str(i.get("name") or "").strip()
    }
    for spec in LANGUAGE_INTENTS:
        name = spec["name"]
        if name in by_name and isinstance(by_name[name], dict):
            by_name[name]["enabled"] = True
            for key, value in spec.items():
                by_name[name].setdefault(key, value)
        else:
            intents.append(deepcopy(spec))
    layer["intents"] = intents
    return layer


def get_vertical_defaults(vertical: str) -> Dict[str, Any]:
    """Deep copy of the default layer for a vertical (safe to mutate)."""
    layer = deepcopy(VERTICAL_DEFAULTS.get(vertical, VERTICAL_DEFAULTS["generic"]))
    flows = deepcopy(DEFAULT_FLOWS)
    if layer.get("vertical") == "ecommerce":
        flows.extend(deepcopy(COMMERCE_FLOWS))
    if layer.get("vertical") == "tours_travel":
        flows.extend(deepcopy(TOURS_FLOWS))
    layer["flows"] = flows
    intents = list(layer.get("intents") or [])
    if layer.get("vertical") in _VERTICALS_WITH_COMPANY_INFO:
        layer["intents"] = ensure_company_info_page_intents(intents)
    else:
        # Never leak IT company pages into banking / ecommerce / etc.
        layer["intents"] = strip_company_info_page_intents(intents)
    return ensure_language_menu(layer)


def list_verticals() -> List[str]:
    return sorted(VERTICAL_DEFAULTS)


# ── default flows (data, identical for every tenant unless overridden) ─────
# Flows are the reusable conversational skeletons. A tenant references them from
# its intents/menu by name; a tenant can override any of them by shipping a
# flow with the same name in clients/<id>/config.json.

def _ask(step_id, key, prompt, validate="", invalid="", max_attempts=3, optional=False,
         prefill=False) -> Dict[str, Any]:
    return {
        "id": step_id, "type": "ask", "key": key, "prompt": prompt,
        "validate": validate, "invalid_message": invalid, "max_attempts": max_attempts,
        "optional": optional, "prefill": prefill,
    }


def _say(step_id, prompt) -> Dict[str, Any]:
    return {"id": step_id, "type": "say", "prompt": prompt}


_LEAD_STEPS = [
    _ask("ask_name", "name", "May I know your name?", validate="name:2",
         invalid="Could you share your name (at least 2 characters)?"),
    _ask("ask_phone", "phone", "What's your phone number?",
         validate="phone:10", invalid="Please enter a valid 10-digit phone number. Please try again."),
    _ask("ask_email", "email", "And your email address?",
         validate="email", invalid="That email doesn't look right. Please try again.", optional=True),
    _ask("ask_need", "need", "Briefly, what can we help you with?",
         validate="min_len:3", invalid="A few more words would help us route this correctly."),
]

_SAVE_LEAD = {
    "id": "save", "type": "save_lead",
    "collect_keys": ["name", "phone", "email", "need"],
    "lead_source": "",
    "next": "notify",
}

_NOTIFY = {
    "id": "notify", "type": "notify",
    "channels": [],   # empty = every active channel in profile.notifications
    "subject": "New enquiry from WhatsApp",
    "next": "done",
}

_DONE = {"id": "done", "type": "say", "prompt": "", "goto": ""}

# Booking enquiry for ONE tour package. The package name is usually already
# known (the user tapped a package row), so the "ask package" step is
# prefill=True: the flow runner skips it when the value was seeded at start.
_BOOK_PACKAGE_FLOW = {
    "name": "book_package",
    "intent": "package_booking",
    "requires_feature": "offering_details",
    "description": "Capture a booking enquiry for a specific tour package.",
    "start_message": "Great choice! Let me grab a few details so our travel team can confirm availability.",
    "success_message": (
        "Thanks! Your enquiry is with our travel team — they will call you shortly "
        "to confirm availability and pricing. 🙏"
    ),
    "steps": [
        _say("intro", "Great choice! Let me grab a few details so our travel team can confirm availability."),
        _ask("ask_name", "name", "May I know your name?", validate="name:2",
             invalid="Could you share your name (at least 2 characters)?"),
        _ask("ask_package", "package", "Which tour package would you like to book?",
             validate="min_len:2", prefill=True,
             invalid="Please tell me which package you'd like to book."),
        _ask("ask_phone", "phone", "What's the best phone number to reach you on?",
             validate="phone:10",
             invalid="Please enter a valid 10-digit phone number. Please try again."),
        {"id": "save", "type": "save_lead",
         "collect_keys": ["name", "package", "phone"],
         "lead_source": "package_booking", "next": "notify"},
        {"id": "notify", "type": "notify", "channels": [],
         "subject": "New tour package booking enquiry", "next": "handoff"},
        # escalate=True floats the conversation to the top of the admin live
        # inbox as a human-handover item.
        {"id": "handoff", "type": "handoff", "handoff_reason": "package_booking",
         "escalate": True, "store_context": True, "next": "done"},
        {"id": "done", "type": "say",
         "prompt": ("Thanks! Your enquiry is with our travel team — they will call you "
                    "shortly to confirm availability and pricing. 🙏")},
    ],
}

DEFAULT_FLOWS: List[Dict[str, Any]] = [
    {
        "name": "get_quote",
        "intent": "quote_request",
        "requires_feature": "quote",
        "description": "Collect project details and send them to sales for a quote.",
        "start_message": "Happy to help with a quote. A few quick questions and our team will get back to you.",
        "success_message": "Thanks! Our team has your details and will contact you shortly.",
        "out_of_hours_variant": "book_callback",
        "steps": [
            _say("intro", "Happy to help with a quote. A few quick questions and our team will get back to you."),
            *_LEAD_STEPS,
            _ask("ask_project", "project", "What kind of project is this, and is there a timeline you have in mind?",
                 validate="min_len:5", optional=True,
                 invalid="A little more detail helps our team prepare."),
            # Not the shared _SAVE_LEAD: this flow asks one more question, and
            # collect_keys is a whitelist — project must be listed or it is
            # silently dropped from the saved lead.
            {**_SAVE_LEAD, "collect_keys": ["name", "phone", "email", "need", "project"]},
            _NOTIFY,
            {"id": "done", "type": "say",
             "prompt": "Thanks! Our team has your details and will contact you shortly."},
        ],
    },
    {
        "name": "enquire",
        "intent": "service_enquiry",
        "requires_feature": "lead_capture",
        "description": "General enquiry capture — no quote language.",
        "start_message": "Happy to help. A few quick questions and our team will follow up.",
        "success_message": "Thanks! Our team has your details and will reach out shortly.",
        "out_of_hours_variant": "book_callback",
        "steps": [
            _say("intro", "Happy to help. A few quick questions and our team will follow up."),
            *_LEAD_STEPS,
            _SAVE_LEAD,
            _NOTIFY,
            {"id": "done", "type": "say",
             "prompt": "Thanks! Our team has your details and will reach out shortly."},
        ],
    },
    {
        "name": "raise_ticket",
        "intent": "complaint",
        "requires_feature": "complaints",
        "description": "Raise a support ticket with full context for the agent.",
        "start_message": "I'm sorry about that. Let me capture the details so the right person picks it up.",
        "success_message": "Ticket raised. Our support team will get back to you shortly.",
        "out_of_hours_variant": "book_callback",
        "steps": [
            _say("intro", "I'm sorry to hear that. Let me capture the details so our team can resolve your issue quickly."),
            _ask("ask_name", "name", "May I know your name?", validate="name:2",
                 invalid="Could you share your name (at least 2 characters)?"),
            _ask("ask_phone", "phone", "What's the best phone number to reach you on?",
                 validate="phone:10",
                 invalid="Please enter a valid 10-digit phone number. Please try again."),
            _ask("ask_email", "email", "And your email address? (Or type *skip*)",
                 validate="email", optional=True,
                 invalid="That email doesn't look right. Please try again or type *skip*."),
            _ask("ask_issue", "issue", "What exactly happened? Please share as much detail as you can.",
                 validate="min_len:4", invalid="A few more words will help us resolve this faster."),
            _ask("ask_urgency", "urgency", "How urgent is this? Reply *normal* or *urgent*.",
                 validate="min_len:3", optional=True, invalid="Just reply *normal* or *urgent*."),
            {"id": "save", "type": "save_lead",
             "collect_keys": ["name", "phone", "email", "issue", "urgency"],
             "lead_source": "complaint", "next": "notify"},
            {"id": "notify", "type": "notify", "channels": [],
             "subject": "Support ticket from WhatsApp", "next": "handoff"},
            # escalate=True parks the chat for a human while still letting the
            # customer type *hi* to keep using the bot before an agent joins.
            {"id": "handoff", "type": "handoff", "handoff_reason": "support_ticket",
             "escalate": True, "store_context": True, "next": "done"},
            {"id": "done", "type": "say",
             "prompt": "Ticket raised. Our support team will get back to you shortly."},
        ],
    },
    {
        "name": "book_callback",
        "intent": "callback_request",
        "requires_feature": "callback",
        "description": (
            "Collect a short callback request. Uses the customer's WhatsApp number "
            "as the contact phone. Creates a Google Meet only when they clearly "
            "ask for a video / virtual meeting."
        ),
        "start_message": (
            "Sure — I'll arrange a callback on this WhatsApp number. "
            "A couple of quick questions (type *exit* to cancel)."
        ),
        "success_message": "Done! Our team will call you back shortly.",
        "steps": [
            _say(
                "intro",
                "Sure — I'll arrange a callback on this WhatsApp number. "
                "A couple of quick questions (type *exit* to cancel).",
            ),
            # Name is skipped when already known from the customer profile.
            _ask(
                "ask_name",
                "name",
                "May I know your name?",
                validate="name:2",
                invalid="Could you share your name (at least 2 characters)?",
                prefill=True,
            ),
            # Phone is seeded from wa_id at flow start — never re-asked.
            _ask(
                "ask_phone",
                "phone",
                "What's the best number to reach you on?",
                validate="phone:10",
                invalid="Please enter a valid 10-digit phone number. Please try again.",
                prefill=True,
            ),
            _ask(
                "ask_time",
                "preferred_time",
                "When should we call you? (e.g., Tomorrow 4 PM, or type *skip*)",
                validate="min_len:2",
                optional=True,
                invalid="Any time works — please share a time or type *skip*.",
            ),
            _ask(
                "ask_need",
                "need",
                "What can we help you with?",
                validate="min_len:3",
                invalid="A few more words will help us route this correctly.",
            ),
            {
                "id": "consent",
                "type": "confirm",
                "key": "consent",
                "prompt": "May we use these details to arrange a callback and contact you about this request?",
                "yes_label": "Yes",
                "no_label": "No",
                "on": {"yes": "save", "no": "consent_declined"},
            },
            {
                "id": "consent_declined",
                "type": "say",
                "prompt": "No problem. I won't create a callback request without your consent.",
                "next": "done",
            },
            {
                "id": "save",
                "type": "save_lead",
                "collect_keys": ["name", "phone", "preferred_time", "need", "consent", "consent_at"],
                "lead_source": "callback",
                "next": "notify",
            },
            {
                "id": "notify",
                "type": "notify",
                "channels": [],
                "subject": "New callback request",
                "next": "handoff",
            },
            {
                "id": "handoff",
                "type": "handoff",
                "handoff_reason": "callback_request",
                "escalate": True,
                "store_context": True,
                "next": "done",
            },
            {
                "id": "done",
                "type": "say",
                "prompt": "Done! Our team will call you back shortly.",
            },
        ],
    },
    {
        # Talk to Human / Talk to Sales — park the chat for an agent.
        # Menu rows with id menu_human resolve here (not book_callback).
        "name": "human_handover",
        "intent": "contact_human",
        "requires_feature": "human_handover",
        "description": "Escalate the WhatsApp chat to a live agent.",
        "start_message": (
            "Connecting you with our team now. An advisor will continue this chat shortly."
        ),
        "success_message": (
            "You're connected with our team. Type *hi* anytime to continue with the chatbot."
        ),
        "steps": [
            {
                "id": "handoff",
                "type": "handoff",
                "handoff_reason": "human_request",
                "escalate": True,
                "store_context": True,
                "next": "done",
            },
            {
                "id": "done",
                "type": "say",
                "prompt": (
                    "Connecting you with our team now. An advisor will continue "
                    "this chat shortly.\n\nType *hi* anytime to continue with the chatbot."
                ),
            },
        ],
    },
    {
        "name": "book_appointment",
        "intent": "booking_inquiry",
        "requires_feature": "book_appointment",
        "description": "Book a slot — a save_lead + notify variant.",
        "start_message": "Happy to book you in. A few quick questions.",
        "success_message": "Booked! Our team will confirm your slot shortly.",
        "steps": [
            _say("intro", "Happy to book you in. A few quick questions."),
            *_LEAD_STEPS,
            _ask("ask_slot", "preferred_slot", "What date and time suits you?", validate="min_len:3",
                 invalid="Please share a rough date and time."),
            {"id": "save", "type": "save_lead",
             "collect_keys": ["name", "phone", "email", "need", "preferred_slot"],
             "lead_source": "appointment", "next": "notify"},
            _NOTIFY,
            {"id": "done", "type": "say", "prompt": "Booked! Our team will confirm your slot shortly."},
        ],
    },
    {
        "name": "place_order",
        "intent": "place_order",
        "requires_feature": "buy_now",
        "description": "Commerce order entry — delegates to the cart service.",
        "success_message": "Your order is confirmed!",
        "steps": [
            {"id": "handoff_to_cart", "type": "handoff", "handoff_reason": "cart_checkout",
             "store_context": True, "next": "done"},
            {"id": "done", "type": "say", "prompt": "Your order is confirmed!"},
        ],
    },
    {
        "name": "track_order",
        "intent": "order_status",
        "requires_feature": "track_order",
        "description": "Commerce order tracking — delegates to the order service.",
        "success_message": "",
        "steps": [
            {"id": "handoff_to_orders", "type": "handoff", "handoff_reason": "order_tracking",
             "store_context": True, "next": "done"},
            {"id": "done", "type": "say", "prompt": ""},
        ],
    },
]

# Flows that only make sense for a shop. Kept OUT of DEFAULT_FLOWS on purpose:
# inheriting a "cart_checkout" step is exactly the cross-tenant leak the profile
# system exists to prevent. lint.lint_forbidden_terms fails the build if a
# commerce term ever reaches a non-commerce profile again.
COMMERCE_FLOWS: List[Dict[str, Any]] = [
    f for f in DEFAULT_FLOWS if f["name"] in ("place_order", "track_order")
]
DEFAULT_FLOWS: List[Dict[str, Any]] = [
    f for f in DEFAULT_FLOWS if f["name"] not in ("place_order", "track_order")
]

# Flows that only make sense for a travel/tours tenant. Kept OUT of
# DEFAULT_FLOWS on purpose, same reason as COMMERCE_FLOWS: a generic tenant
# inheriting "book_package" would offer a tour booking it cannot serve.
TOURS_FLOWS: List[Dict[str, Any]] = [
    _BOOK_PACKAGE_FLOW,
]
