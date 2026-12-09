"""Generate a food-company onboarding kit PDF to test main + submenu bifurcation.

Designed like the spiritual kit hierarchy, but for a cloud-kitchen / QSR brand:

  1) Language selector (EN / HI)
  2) Category / place selector (Starters, Mains, Combos, Desserts, Beverages, Stores)
  3) Selected category → item / topic menus

Vertical target: ``ecommerce`` (closest registered vertical for food retail).

Outputs:
  - onboarding_kit_examples/food_company_onboarding_kit.pdf
  - onboarding_kit_examples/food_company_onboarding_kit_EXAMPLE.pdf
  - backend/static/templates/onboarding/food_company_onboarding_kit.pdf
  - backend/static/templates/onboarding/food_company_onboarding_kit_EXAMPLE.pdf

Section markers match ``backend/services/pdf_intake.py``.
"""
from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "onboarding_kit_examples"
TEMPLATES = ROOT / "backend" / "static" / "templates" / "onboarding"

HEADER = "AI WhatsApp Chatbot Onboarding Kit · Food &amp; Kitchen"
FOOTER = "Confidential · Upload to any ecommerce/food tenant to auto-build main + sub menus"


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "food_kit_title",
            parent=base["Heading1"],
            fontSize=13,
            leading=16,
            alignment=TA_CENTER,
            spaceAfter=4,
            textColor=colors.HexColor("#1a1a1a"),
        ),
        "sub": ParagraphStyle(
            "food_kit_sub",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
            alignment=TA_CENTER,
            spaceAfter=8,
            textColor=colors.HexColor("#333333"),
        ),
        "section": ParagraphStyle(
            "food_kit_section",
            parent=base["Heading2"],
            fontSize=11,
            leading=14,
            spaceBefore=10,
            spaceAfter=6,
            textColor=colors.HexColor("#7a2e0b"),
        ),
        "body": ParagraphStyle(
            "food_kit_body",
            parent=base["Normal"],
            fontSize=8.5,
            leading=11,
            alignment=TA_LEFT,
        ),
        "cell": ParagraphStyle(
            "food_kit_cell",
            parent=base["Normal"],
            fontSize=7.5,
            leading=9.5,
        ),
        "foot": ParagraphStyle(
            "food_kit_foot",
            parent=base["Normal"],
            fontSize=7,
            textColor=colors.HexColor("#666666"),
            alignment=TA_CENTER,
        ),
    }


def _table(rows: list[list], col_widths: list[float], styles: dict) -> Table:
    data = [
        [Paragraph(str(c).replace("\n", "<br/>"), styles["cell"]) for c in row]
        for row in rows
    ]
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#fde8d8")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4a574")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#fff8f2")],
                ),
            ]
        )
    )
    return t


def _brand_rows(*, filled: bool) -> list[list]:
    header = ["Field", "Value"]
    if not filled:
        return [header] + [["", ""] for _ in range(8)]
    return [
        header,
        ["Brand / Display Name", "SpiceRoute Kitchen"],
        ["Vertical", "ecommerce"],
        ["Industry", "Food · Cloud kitchen · Quick service restaurant"],
        ["Support Email", "hello@spiceroute.example"],
        ["Support Phone", "+91-98765-43210"],
        ["Business Hours", "11:00–23:00 IST · All days"],
        ["Cities / Kitchens", "Bengaluru · Hyderabad · Pune"],
        ["Website", "https://spiceroute.example"],
        [
            "About",
            "Homestyle Indian meals, combos, desserts, and beverages for "
            "delivery and takeaway. WhatsApp bot for menu browse, store "
            "hours, allergens, and order help.",
        ],
    ]


def _menu_rows(*, filled: bool) -> list[list]:
    """Home list only. Nested choosers are documented in 2-column tables below."""
    header = ["Button Title (<=24ch)", "Description (<=72ch)", "Section", "Action"]
    if not filled:
        return [header] + [["", "", "", ""] for _ in range(8)]
    return [
        header,
        ["English", "Continue in English", "Language", "set_language_en"],
        ["Hindi", "Continue in Hindi", "Language", "set_language_hi"],
        ["Starters", "Soups, chaat, kebabs", "Menu", "submenu"],
        ["Mains", "Curries, biryani, thalis", "Menu", "submenu"],
        ["Combos", "Meal boxes and family packs", "Menu", "submenu"],
        ["Desserts", "Sweets and ice cream", "Menu", "submenu"],
        ["Beverages", "Lassi, chai, soft drinks", "Menu", "submenu"],
        ["Stores", "Bengaluru, Hyderabad, Pune", "Stores", "submenu"],
        ["Track Order", "Check delivery status", "Support", "track_order"],
        ["Change Language", "English or Hindi", "Language", "language_menu"],
    ]


def _catalog_rows(*, filled: bool) -> list[list]:
    header = ["Item / Offering", "Category", "Price (INR)", "Notes", "Tags"]
    if not filled:
        return [header] + [["", "", "", "", ""] for _ in range(6)]
    return [
        header,
        [
            "Tomato Shorba",
            "Starters",
            "129",
            "Veg · mild spice · gluten-free option",
            "starters, soup, veg",
        ],
        [
            "Paneer Tikka",
            "Starters",
            "249",
            "Cottage cheese · tandoor · contains dairy",
            "starters, kebab, veg, dairy",
        ],
        [
            "Chicken Seekh",
            "Starters",
            "279",
            "Non-veg · medium spice",
            "starters, kebab, nonveg",
        ],
        [
            "Dal Tadka Bowl",
            "Mains",
            "199",
            "Homestyle lentils · veg",
            "mains, dal, veg",
        ],
        [
            "Butter Chicken",
            "Mains",
            "349",
            "Classic gravy · contains dairy · medium",
            "mains, chicken, dairy",
        ],
        [
            "Hyderabadi Biryani",
            "Mains",
            "399",
            "Chicken or veg · dum cooked",
            "mains, biryani",
        ],
        [
            "Executive Thali",
            "Mains",
            "329",
            "Dal + sabzi + rice + roti + sweet",
            "mains, thali, veg",
        ],
        [
            "Solo Meal Box",
            "Combos",
            "299",
            "1 starter + 1 main + beverage",
            "combos, lunch",
        ],
        [
            "Family Pack (4)",
            "Combos",
            "999",
            "2 starters + 2 mains + dessert + 4 drinks",
            "combos, family",
        ],
        [
            "Gulab Jamun (2pc)",
            "Desserts",
            "99",
            "Contains dairy · warm syrup",
            "desserts, sweet, dairy",
        ],
        [
            "Mango Ice Cream",
            "Desserts",
            "149",
            "Seasonal · contains dairy",
            "desserts, ice-cream, dairy",
        ],
        [
            "Masala Chai",
            "Beverages",
            "49",
            "Hot · contains dairy (oat milk on request)",
            "beverages, chai",
        ],
        [
            "Sweet Lassi",
            "Beverages",
            "89",
            "Cold · contains dairy",
            "beverages, lassi, dairy",
        ],
        [
            "Bengaluru Kitchen — Indiranagar",
            "Stores",
            "—",
            "Open 11:00–23:00 · delivery 4 km",
            "stores, bengaluru",
        ],
        [
            "Hyderabad Kitchen — Jubilee Hills",
            "Stores",
            "—",
            "Open 11:00–23:00 · delivery 5 km",
            "stores, hyderabad",
        ],
        [
            "Pune Kitchen — Baner",
            "Stores",
            "—",
            "Open 11:00–22:30 · delivery 4 km",
            "stores, pune",
        ],
    ]


def _faq_rows(*, filled: bool) -> list[list]:
    header = ["Customer Question", "Official Verified Answer", "Category"]
    if not filled:
        return [header] + [["", "", ""] for _ in range(6)]
    return [
        header,
        [
            "What can this bot help with?",
            "Browse Starters, Mains, Combos, Desserts, and Beverages; "
            "check store hours for Bengaluru, Hyderabad, and Pune; track "
            "orders; and get allergen or spice-level info from this kit.",
            "Overview",
        ],
        [
            "How do I change language?",
            "First screen is English or Hindi. Later, tap Change Language "
            "on the main menu to switch again.",
            "Language",
        ],
        [
            "Do you deliver to my area?",
            "Each kitchen has its own delivery radius (about 4–5 km). "
            "Pick Stores → your city kitchen for the exact coverage note. "
            "Do not invent pin codes.",
            "Delivery",
        ],
        [
            "Which items contain dairy or nuts?",
            "Paneer Tikka, Butter Chicken, Gulab Jamun, Mango Ice Cream, "
            "Masala Chai, and Sweet Lassi contain dairy. Nut traces may "
            "exist in dessert kitchen lines — say so if unsure.",
            "Allergens",
        ],
        [
            "How do I track my order?",
            "Tap Track Order and share your order id. If status is missing, "
            "offer Talk to Human — do not invent ETAs.",
            "Orders",
        ],
        [
            "Can I customize spice level?",
            "Yes for most mains (mild / medium / spicy). Starters like "
            "Seekh stay medium unless the kitchen confirms otherwise.",
            "Customization",
        ],
    ]


def _kb_rows(*, filled: bool) -> list[list]:
    header = ["Knowledge Article Title", "Category", "Article Content"]
    if not filled:
        return [header] + [["", "", ""] for _ in range(3)]
    return [
        header,
        [
            "How SpiceRoute WhatsApp menus work",
            "Menus",
            "# Menus Step 1 is English or Hindi. Step 2 is Starters, Mains, "
            "Combos, Desserts, Beverages, or Stores. Starters open soups and "
            "kebabs. Mains open dal, curries, biryani, thali. Combos open "
            "Solo Meal Box and Family Pack. Desserts open Gulab Jamun and "
            "ice cream. Beverages open chai and lassi. Stores open "
            "Bengaluru, Hyderabad, Pune kitchens with hours and delivery notes.",
        ],
        [
            "Allergen and dietary basics",
            "Safety",
            "# Safety Never invent allergens. Dairy items: Paneer Tikka, "
            "Butter Chicken, Gulab Jamun, Mango Ice Cream, Masala Chai, "
            "Sweet Lassi. Veg vs non-veg must match the catalog row. For "
            "severe allergy risk, escalate to a human.",
        ],
        [
            "Store hours and delivery radii",
            "Stores",
            "# Stores Bengaluru Indiranagar 11:00–23:00 delivery ~4 km. "
            "Hyderabad Jubilee Hills 11:00–23:00 delivery ~5 km. Pune Baner "
            "11:00–22:30 delivery ~4 km. Hours can change on festivals — "
            "say so if the live status is unknown.",
        ],
    ]


def _guardrail_rows(*, filled: bool) -> list[list]:
    if filled:
        return [
            ["Parameter", "Rule & Guideline"],
            ["Tone & Persona", "warm, concise, food-friendly — never pushy"],
            [
                "Welcome Message",
                "Welcome to SpiceRoute Kitchen. Choose a language, then "
                "browse Starters · Mains · Combos · Desserts · Beverages · Stores. "
                "Or type your question.",
            ],
            [
                "Never State (one per line)",
                "- invented prices or off-menu dishes\n"
                "- medical claims about food curing illness\n"
                "- guaranteed delivery times without order status\n"
                "- allergen clearance without catalog evidence",
            ],
            ["Forbidden Terms", "OTP, password, pay to personal UPI"],
            [
                "Escalate Keywords",
                "food poisoning, allergy emergency, wrong order, refund fraud, legal",
            ],
            ["Handoff Keywords", "human, agent, manager, kitchen manager"],
            [
                "Escalation Message",
                "Connecting you with SpiceRoute Kitchen support now.",
            ],
            [
                "Human Escalation Rule",
                "Pause bot and alert humans on handoff/escalate keywords "
                "or when allergen confidence is low.",
            ],
        ]
    return [
        ["Parameter", "Rule & Guideline"],
        ["Tone & Persona", ""],
        ["Welcome Message", ""],
        ["Never State (one per line)", ""],
        ["Forbidden Terms", ""],
        ["Escalate Keywords", ""],
        ["Handoff Keywords", ""],
        ["Escalation Message", ""],
        ["Human Escalation Rule", ""],
    ]


def _flow_tables(*, filled: bool) -> list[tuple[str, list[list]]]:
    """Nested menus. Two columns so they are not parsed as extra home buttons."""
    if not filled:
        return []
    return [
        (
            "Step 1 — Language (shown first)",
            [
                ["Choice", "What happens next"],
                ["English", "Menus and answers stay in English"],
                ["Hindi", "Menus and answers stay in Hindi"],
            ],
        ),
        (
            "Step 2 — Choose a category (after language)",
            [
                ["Button", "Opens"],
                ["Starters", "Soups and kebabs, then item details"],
                ["Mains", "Dal, curries, biryani, thali"],
                ["Combos", "Solo Meal Box · Family Pack"],
                ["Desserts", "Gulab Jamun · Mango Ice Cream"],
                ["Beverages", "Masala Chai · Sweet Lassi"],
                ["Stores", "Bengaluru · Hyderabad · Pune kitchens"],
                ["Track Order", "Order status flow"],
                ["Change Language", "Back to English / Hindi"],
            ],
        ),
        (
            "Step 3a — Starters",
            [
                ["#", "Item / topic"],
                ["1", "Tomato Shorba"],
                ["2", "Paneer Tikka"],
                ["3", "Chicken Seekh"],
                ["Then", "Price · spice · allergens · add to cart"],
            ],
        ),
        (
            "Step 3b — Mains",
            [
                ["#", "Item / topic"],
                ["1", "Dal Tadka Bowl"],
                ["2", "Butter Chicken"],
                ["3", "Hyderabadi Biryani"],
                ["4", "Executive Thali"],
                ["Then", "Price · spice customize · allergens"],
            ],
        ),
        (
            "Step 3c — Combos",
            [
                ["#", "Combo"],
                ["1", "Solo Meal Box"],
                ["2", "Family Pack (4)"],
                ["Then", "What’s included · price · swap rules"],
            ],
        ),
        (
            "Step 3d — Desserts",
            [
                ["#", "Dessert"],
                ["1", "Gulab Jamun (2pc)"],
                ["2", "Mango Ice Cream"],
                ["Then", "Price · dairy note · seasonal availability"],
            ],
        ),
        (
            "Step 3e — Beverages",
            [
                ["#", "Drink"],
                ["1", "Masala Chai"],
                ["2", "Sweet Lassi"],
                ["Then", "Hot/cold · dairy · oat-milk request"],
            ],
        ),
        (
            "Step 3f — Stores (place selector)",
            [
                ["Kitchen", "What opens next"],
                ["Bengaluru — Indiranagar", "Hours · delivery radius · popular items"],
                ["Hyderabad — Jubilee Hills", "Hours · delivery radius · popular items"],
                ["Pune — Baner", "Hours · delivery radius · popular items"],
            ],
        ),
    ]


def build_pdf(path: Path, *, filled: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    styles = _styles()
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=14 * mm,
        title="Food Company Onboarding Kit" + (" EXAMPLE" if filled else ""),
    )
    w = doc.width
    story: list = []

    story.append(Paragraph(HEADER, styles["title"]))
    story.append(Paragraph("SpiceRoute Kitchen · WhatsApp chatbot test kit", styles["sub"]))
    story.append(
        Paragraph(
            "Food / cloud-kitchen EXAMPLE for verifying that PDF upload builds "
            "<b>main menu + submenus</b> for any tenant.<br/>"
            "Register or use an <b>ecommerce</b> tenant, upload via onboarding "
            "stage (lane=<b>kit</b>), then publish and open WhatsApp.",
            styles["sub"],
        )
    )

    story.append(Paragraph("[SECTION: BRAND &amp; PROFILE]", styles["section"]))
    story.append(
        Paragraph(
            "Brand block so bifurcation locks vertical to ecommerce (food retail) "
            "and fills support/hours.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(_table(_brand_rows(filled=filled), [42 * mm, w - 42 * mm], styles))

    story.append(Paragraph("[SECTION: WHATSAPP MENU]", styles["section"]))
    story.append(
        Paragraph(
            "Only the 4-column table below is the home menu (language first, then "
            "categories). Later tables use two columns so they stay a map, not "
            "extra home buttons. WhatsApp shows at most 10 rows in one list.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        _table(_menu_rows(filled=filled), [38 * mm, w - 88 * mm, 28 * mm, 22 * mm], styles)
    )

    if filled:
        story.append(Spacer(1, 8))
        story.append(
            Paragraph(
                "<b>How the customer walks the bot</b><br/>"
                "1) Pick <b>English or Hindi</b>.<br/>"
                "2) Pick a category: <b>Starters, Mains, Combos, Desserts, "
                "Beverages, or Stores</b> (or Track Order / Change Language).<br/>"
                "3) Pick the dish or kitchen, then see price / allergens / hours. "
                "Answers must stay inside the selected category — never mix "
                "Bengaluru hours into a Hyderabad reply.<br/><br/>"
                "<b>Nested chooser map (documentation only — not home buttons)</b>",
                styles["body"],
            )
        )
        for title, rows in _flow_tables(filled=True):
            story.append(Spacer(1, 6))
            story.append(Paragraph(f"<b>{title}</b>", styles["body"]))
            story.append(Spacer(1, 2))
            story.append(_table(rows, [48 * mm, w - 48 * mm], styles))

    story.append(Paragraph("[SECTION: CATALOG &amp; OFFERINGS]", styles["section"]))
    story.append(
        Paragraph(
            "Structured food catalog. Categories become submenu groups when the "
            "home menu uses submenu actions or when offerings are promoted.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        _table(
            _catalog_rows(filled=filled),
            [36 * mm, 28 * mm, 22 * mm, w - 116 * mm, 30 * mm],
            styles,
        )
    )

    story.append(Paragraph("[SECTION: FAQS &amp; POLICIES]", styles["section"]))
    story.append(_table(_faq_rows(filled=filled), [48 * mm, w - 78 * mm, 30 * mm], styles))
    story.append(Spacer(1, 6))
    story.append(
        Paragraph("Knowledge Base Articles (indexed for chatbot retrieval)", styles["body"])
    )
    story.append(Spacer(1, 3))
    story.append(_table(_kb_rows(filled=filled), [48 * mm, 28 * mm, w - 76 * mm], styles))

    story.append(Paragraph("[SECTION: BOT PERSONA &amp; GUARDRAILS]", styles["section"]))
    story.append(_table(_guardrail_rows(filled=filled), [42 * mm, w - 42 * mm], styles))

    story.append(Spacer(1, 10))
    story.append(Paragraph(FOOTER, styles["foot"]))

    doc.build(story)
    print("wrote", path, "bytes", path.stat().st_size)


def main() -> int:
    blank = EXAMPLES / "food_company_onboarding_kit.pdf"
    example = EXAMPLES / "food_company_onboarding_kit_EXAMPLE.pdf"
    template = TEMPLATES / "food_company_onboarding_kit.pdf"
    build_pdf(blank, filled=False)
    build_pdf(example, filled=True)
    build_pdf(template, filled=False)
    build_pdf(TEMPLATES / "food_company_onboarding_kit_EXAMPLE.pdf", filled=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
