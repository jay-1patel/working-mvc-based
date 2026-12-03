"""Generate Spiritual onboarding kit PDFs (blank template + filled EXAMPLE).

Outputs:
  - onboarding_kit_examples/spiritual_onboarding_kit.pdf
  - onboarding_kit_examples/spiritual_onboarding_kit_EXAMPLE.pdf
  - backend/static/templates/onboarding/spiritual_onboarding_kit.pdf

Section markers match ``backend/services/pdf_intake.py`` so stage/publish works.
"""
from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "onboarding_kit_examples"
TEMPLATES = ROOT / "backend" / "static" / "templates" / "onboarding"

HEADER = "AI WhatsApp Chatbot Onboarding Kit · Spiritual & Pilgrimage"
FOOTER = "Confidential · Fill & upload to configure your tenant bot automatically"


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "kit_title",
            parent=base["Heading1"],
            fontSize=13,
            leading=16,
            alignment=TA_CENTER,
            spaceAfter=4,
            textColor=colors.HexColor("#1a1a1a"),
        ),
        "sub": ParagraphStyle(
            "kit_sub",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
            alignment=TA_CENTER,
            spaceAfter=8,
            textColor=colors.HexColor("#333333"),
        ),
        "section": ParagraphStyle(
            "kit_section",
            parent=base["Heading2"],
            fontSize=11,
            leading=14,
            spaceBefore=10,
            spaceAfter=6,
            textColor=colors.HexColor("#0b3d5c"),
        ),
        "body": ParagraphStyle(
            "kit_body",
            parent=base["Normal"],
            fontSize=8.5,
            leading=11,
            alignment=TA_LEFT,
        ),
        "cell": ParagraphStyle(
            "kit_cell",
            parent=base["Normal"],
            fontSize=7.5,
            leading=9.5,
        ),
        "foot": ParagraphStyle(
            "kit_foot",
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
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f1f8")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b0c4d8")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#f7fafc")],
                ),
            ]
        )
    )
    return t


def _ops_rows(*, filled: bool) -> list[list]:
    if filled:
        return [
            ["Domain Field", "Why we need it", "Your Answer"],
            [
                "Primary paths",
                "Top WhatsApp journeys",
                "Melas, Yatras, Pilgrimages (Char Dham · Sapta Puri), Temples "
                "(North · South · 12 Jyotirlingas)",
            ],
            [
                "Key Melas",
                "Fair names to index",
                "Kumbh, Gangasagar, Ardha Kumbh, Purna Kumbh, Magh, Pushkar, "
                "Sonepur, Ambubachi, Bhavnath, Nauchandi",
            ],
            [
                "Key Yatras",
                "Yatra names",
                "Jagannath Rath Yatra (add Amarnath / Kedarnath / Vaishno Devi later)",
            ],
            [
                "Languages",
                "Conversation picker",
                "English, Hindi, Bengali (language_menu = on)",
            ],
            [
                "Answer source",
                "Where facts come from",
                "Tenant FAQ + uploaded pilgrimage KB PDFs; no invented helplines",
            ],
            [
                "Emergency policy",
                "Safety wording",
                "Share only published helplines for that place; else ask pilgrim "
                "to dial 112 / local police and escalate to human",
            ],
            [
                "Never invent",
                "Guardrail",
                "Do not reuse Kumbh.gov.in / Maha Kumbh booking for other melas "
                "or temples",
            ],
        ]
    return [
        ["Domain Field", "Why we need it", "Your Answer"],
        ["Primary paths", "Top WhatsApp journeys", ""],
        ["Key Melas", "Fair names to index", ""],
        ["Key Yatras", "Yatra names", ""],
        ["Languages", "Conversation picker", ""],
        ["Answer source", "Where facts come from", ""],
        ["Emergency policy", "Safety wording", ""],
        ["Never invent", "Guardrail", ""],
    ]


def _menu_rows(*, filled: bool) -> list[list]:
    header = ["Button Title (<=24ch)", "Description (<=72ch)", "Section", "Action"]
    if not filled:
        return [header] + [["", "", "", ""] for _ in range(5)]
    return [
        header,
        ["Melas", "Kumbh · Gangasagar · 8 more fairs", "Paths", "submenu"],
        ["Yatras", "Jagannath Rath Yatra", "Paths", "submenu"],
        ["Pilgrimages", "Char Dham · Sapta Puri", "Paths", "submenu"],
        ["Temples", "North · South · 12 Jyotirlingas", "Paths", "submenu"],
        ["Change Language", "English · Hindi · Bengali", "Language", "language_menu"],
    ]


def _mela_list_rows(*, filled: bool) -> list[list]:
    """What appears after the pilgrim taps Melas on the main menu."""
    header = ["#", "Mela name (submenu row)", "Notes"]
    if not filled:
        return [header] + [["", "", ""] for _ in range(5)]
    return [
        header,
        ["1", "Kumbh Mela", "Existing — do not remove"],
        ["2", "Gangasagar Mela", "Existing — do not remove"],
        ["3", "Ardha Kumbh Mela", "From Mela.pdf"],
        ["4", "Purna Kumbh Mela", "From Mela.pdf"],
        ["5", "Magh Mela", "From Mela.pdf"],
        ["6", "Pushkar Mela", "From Mela.pdf"],
        ["7", "Sonepur Mela", "From Mela.pdf"],
        ["8", "Ambubachi Mela", "From Mela.pdf"],
        ["9", "Bhavnath Mela", "From Mela.pdf"],
        ["10", "Nauchandi Mela", "From Mela.pdf"],
    ]


def _mela_topic_rows(*, filled: bool) -> list[list]:
    """What appears after the pilgrim taps ANY mela name (same topics for all)."""
    header = ["#", "Topic submenu title", "What the bot should answer"]
    if not filled:
        return [header] + [["", "", ""] for _ in range(5)]
    return [
        header,
        ["1", "Spiritual Guide", "Overview / how to visit this mela"],
        ["2", "Temple Darshan", "Darshan / darshan-related guidance at the mela"],
        ["3", "Temple Arti", "Arti / aarti timings if published for this mela"],
        ["4", "Accommodation", "Stay / tents / dharamshala near the mela"],
        ["5", "Travel Assist", "How to reach — airport, rail, road, buses"],
        ["6", "Holy Bathing", "Snan / bathing dates, ghats, muhurat"],
        ["7", "Calendar", "Mela dates, panchang windows, key days"],
        ["8", "Emergency", "Place-specific helplines only (never copy another mela)"],
    ]


def _catalog_rows(*, filled: bool) -> list[list]:
    header = [
        "Guide / Seva Name",
        "Place / Path",
        "Topic focus",
        "Notes for bot",
        "Best season",
    ]
    if not filled:
        return [header] + [["", "", "", "", ""] for _ in range(4)]
    return [
        header,
        [
            "Kumbh Mela Guide",
            "Prayagraj / rotating hosts",
            "Calendar · bathing · stay · emergency",
            "Use only Kumbh-specific official sources",
            "Magh / Kumbh years",
        ],
        [
            "Gangasagar Mela Guide",
            "Sagar Island",
            "Bathing · Kapil Muni · travel · stay",
            "Keep Gangasagar facts separate from Kumbh",
            "Makar Sankranti window",
        ],
        [
            "Char Dham — Badrinath",
            "Badrinath",
            "Darshan · arti · stay · travel · history",
            "Leaf topics synthesize from FAQ/KB",
            "May–Oct (typical)",
        ],
        [
            "Sapta Puri — Ayodhya",
            "Ayodhya",
            "Darshan · stay · travel · nearby · history",
            "Ram Janmabhoomi & city guidance",
            "All year · peak festivals",
        ],
        [
            "North — Kashi Vishwanath",
            "Varanasi",
            "Darshan & Arti · stay · nearby · history",
            "Merged darshan/arti topic row",
            "All year",
        ],
        [
            "South — Tirumala Balaji",
            "Tirumala",
            "Darshan & Arti · stay · travel · history",
            "Merged darshan/arti topic row",
            "All year · peak Brahmotsavam",
        ],
        [
            "12 Jyotirlingas — Somnath",
            "Somnath",
            "Guide · reach · prasad · history",
            "Answers from Jyotirlinga KB PDF when uploaded",
            "All year",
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
            "Melas, Yatras, Char Dham, Sapta Puri, North/South temples, "
            "and 12 Jyotirlingas — darshan, arti, stay, travel, history, "
            "nearby places, and emergency guidance from uploaded knowledge.",
            "Overview",
        ],
        [
            "How do I change language?",
            "Tap Change Language on the main menu, then choose English, "
            "Hindi, or Bengali. Answers continue in that language.",
            "Language",
        ],
        [
            "Where do darshan / arti timings come from?",
            "From the tenant FAQ and uploaded pilgrimage/temple PDFs. "
            "If timings are missing for a place, the bot should say it "
            "does not have enough information — not invent them.",
            "Darshan",
        ],
        [
            "Will every mela show kumbh.gov.in?",
            "No. Official websites and helplines must match the selected "
            "mela or temple. Do not copy Maha Kumbh contacts to Pushkar, "
            "Ayodhya, or other places.",
            "Accuracy",
        ],
        [
            "How do I get human help?",
            "Say human / agent / help, or use complaint / callback options. "
            "For medical or crowd emergencies dial 112 and local police.",
            "Support",
        ],
        [
            "Do you book tickets or hotels?",
            "This kit focuses on guidance. Booking/payment features stay "
            "off unless you enable them and publish verified booking links.",
            "Booking",
        ],
    ]


def _kb_rows(*, filled: bool) -> list[list]:
    header = ["Knowledge Article Title", "Category", "Article Content"]
    if not filled:
        return [header] + [["", "", ""] for _ in range(3)]
    return [
        header,
        [
            "Pilgrim Safety & Emergency Basics",
            "Safety",
            "# Safety Use only place-specific published helplines. National "
            "unified emergency: 112. For lost persons follow local mela/"
            "temple lost-and-found posts. Never invent phone numbers.",
        ],
        [
            "How to use Melas · Yatras · Pilgrimages · Temples menus",
            "Menus",
            "# Menus Melas open fair guides (Kumbh, Gangasagar, and eight "
            "more). Yatras open Rath Yatra. Pilgrimages open Char Dham and "
            "Sapta Puri. Temples open North, South, and 12 Jyotirlingas. "
            "Each place opens topic leaves such as Spiritual Guide, "
            "Darshan & Arti, Accommodation, Travel Assist, Nearby Places, "
            "History, and Emergency.",
        ],
        [
            "Language menu (EN / HI / BN)",
            "Language",
            "# Language After picking English, Hindi, or Bengali, menus and "
            "answers stay in that language until Change Language is tapped "
            "again.",
        ],
    ]


def _guardrail_rows(*, filled: bool) -> list[list]:
    if filled:
        return [
            ["Parameter", "Rule & Guideline"],
            ["Tone & Persona", "warm, respectful, and clear"],
            [
                "Welcome Message",
                "Namaste. Choose a path: Melas · Yatras · Pilgrimages · Temples. "
                "Or type your question directly.",
            ],
            [
                "Never State (one per line)",
                "- invented helplines or kumbh.gov.in for non-Kumbh places\n"
                "- guaranteed darshan slots without official source\n"
                "- medical advice beyond directing to emergency services\n"
                "- political or sectarian claims",
            ],
            ["Forbidden Terms", "OTP, password, pay to personal UPI"],
            [
                "Escalate Keywords",
                "medical emergency, lost child, stampede, fraud, legal, urgent",
            ],
            ["Handoff Keywords", "human, agent, priest office, manager"],
            [
                "Escalation Message",
                "Connecting you with a pilgrim support volunteer now.",
            ],
            [
                "Human Escalation Rule",
                "Pause bot and alert humans when handoff/escalate keywords "
                "appear or confidence is low.",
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
        title="Spiritual Onboarding Kit" + (" EXAMPLE" if filled else ""),
    )
    w = doc.width
    story: list = []

    story.append(Paragraph(HEADER, styles["title"]))
    story.append(Paragraph("AI WhatsApp Chatbot Onboarding Guide", styles["sub"]))
    story.append(
        Paragraph(
            "Vertical: Spiritual &amp; Pilgrimage (<b>spiritual</b>)<br/>"
            "Complete this template and upload it via "
            "<b>POST /api/admin/tenants/spiritual/onboarding/stage</b> "
            "(lane=<b>kit</b>), then publish the staged draft.",
            styles["sub"],
        )
    )

    story.append(Paragraph("[SECTION: OPERATIONS &amp; DOMAIN]", styles["section"]))
    story.append(
        Paragraph(
            "Vertical-specific wizard answers · classifier keywords, policies, pilgrim context.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(_table(_ops_rows(filled=filled), [40 * mm, 45 * mm, w - 85 * mm], styles))

    story.append(Paragraph("[SECTION: WHATSAPP MENU]", styles["section"]))
    story.append(_table(_menu_rows(filled=filled), [38 * mm, w - 88 * mm, 28 * mm, 22 * mm], styles))

    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "<b>Melas menu flow (required)</b><br/>"
            "1) Pilgrim taps <b>Melas</b> on the main menu → show the mela list below.<br/>"
            "2) Pilgrim taps <b>any mela name</b> → show the same 8 topic submenu for that mela.<br/>"
            "3) Pilgrim taps a topic → answer from FAQ/KB for <b>that mela only</b> "
            "(do not reuse another mela’s website / helpline).",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(Paragraph("<b>When Melas is clicked — show these mela names</b>", styles["body"]))
    story.append(Spacer(1, 3))
    story.append(_table(_mela_list_rows(filled=filled), [12 * mm, 55 * mm, w - 67 * mm], styles))
    story.append(Spacer(1, 6))
    story.append(
        Paragraph(
            "<b>When any mela is clicked — show this topic submenu (same for every mela)</b>",
            styles["body"],
        )
    )
    story.append(Spacer(1, 3))
    story.append(_table(_mela_topic_rows(filled=filled), [12 * mm, 42 * mm, w - 54 * mm], styles))

    story.append(Paragraph("[SECTION: CATALOG &amp; OFFERINGS]", styles["section"]))
    story.append(
        Paragraph(
            "For spiritual tenants this is a guidance catalogue (not ecommerce). "
            "Use place + topic notes the bot should know after publish.",
            styles["body"],
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        _table(
            _catalog_rows(filled=filled),
            [36 * mm, 32 * mm, 40 * mm, w - 138 * mm, 30 * mm],
            styles,
        )
    )

    story.append(Paragraph("[SECTION: FAQS &amp; POLICIES]", styles["section"]))
    story.append(_table(_faq_rows(filled=filled), [48 * mm, w - 78 * mm, 30 * mm], styles))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Knowledge Base Articles (indexed for chatbot retrieval)", styles["body"]))
    story.append(Spacer(1, 3))
    story.append(_table(_kb_rows(filled=filled), [48 * mm, 28 * mm, w - 76 * mm], styles))

    story.append(Paragraph("[SECTION: BOT PERSONA &amp; GUARDRAILS]", styles["section"]))
    story.append(_table(_guardrail_rows(filled=filled), [42 * mm, w - 42 * mm], styles))

    story.append(Spacer(1, 10))
    story.append(Paragraph(FOOTER, styles["foot"]))

    doc.build(story)
    print("wrote", path, "bytes", path.stat().st_size)


def main() -> int:
    blank = EXAMPLES / "spiritual_onboarding_kit.pdf"
    example = EXAMPLES / "spiritual_onboarding_kit_EXAMPLE.pdf"
    template = TEMPLATES / "spiritual_onboarding_kit.pdf"
    build_pdf(blank, filled=False)
    build_pdf(example, filled=True)
    build_pdf(template, filled=False)
    # Keep EXAMPLE copy under templates for download convenience.
    build_pdf(TEMPLATES / "spiritual_onboarding_kit_EXAMPLE.pdf", filled=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
