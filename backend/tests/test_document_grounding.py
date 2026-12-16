from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import asyncio

from backend.services import menu_hierarchy as menu
from kb.services.document_grounding import UNKNOWN, validate_scoped_answer
from kb.services.pdf_evidence import pdf_sections


def test_active_topic_and_explicit_topic_switch(monkeypatch):
    root = NS(title="Tours", opens_submenu="tours")
    north = NS(title="Cedar Lake", opens_submenu="north")
    south = NS(title="Copper Trail", opens_submenu="south")
    profile = NS(menu=NS(buttons=[root], submenus={"tours": [north, south]}))
    monkeypatch.setattr(menu, "_profile", lambda tenant, _: profile if tenant == "fixture" else None)
    monkeypatch.setattr(menu, "get_active_submenu", lambda *_: "north")
    assert menu.resolve_document_topic("user", "fixture", "What is its history?") == "Cedar Lake"
    assert menu.resolve_document_topic("user", "fixture", "Copper Trail opening hours") == "Copper Trail"
    assert not menu.resolve_document_topic("user", "other", "What is its history?")
    assert not menu.resolve_document_topic("user", "fixture", "Compare Cedar Lake and Copper Trail")


def test_metadata_does_not_supply_missing_time_or_contact():
    evidence = "[source=kb | file=phone 9005551200]\n## Cedar Lake\n[Page 12]\nNo fixed hours.\nWalk 5 km."
    assert validate_scoped_answer("No fixed hours.", evidence) == "No fixed hours."
    assert validate_scoped_answer("It opens at 5 AM.", evidence) == UNKNOWN
    assert validate_scoped_answer("Walk 5 km.", evidence) == "Walk 5 km."
    assert validate_scoped_answer("Call 9005551200.", evidence) == UNKNOWN


def test_sections_keep_page_and_subject():
    text = "[Page 3]\n## Cedar Lake\nOpening hours 9 AM.\n\n[Page 3]\n## Copper Trail\nOpens 7 AM."
    assert pdf_sections(text) == [
        (3, "Cedar Lake", "Opening hours 9 AM."), (3, "Copper Trail", "Opens 7 AM."),
    ]


def test_scoped_faq_kb_structured_search_ignores_other_subject(monkeypatch):
    from backend.services import unified_retrieval as rag
    import kb.database

    wrong = {"text": "Copper Trail opens at 7 AM.", "metadata": {}, "score": 0.99}
    right = {"text": "No fixed opening hours.", "metadata": {"content_heading": "Cedar Lake"}, "score": 0.7}
    seen = []

    def search(query, k, tenant_id):
        seen.append((query, tenant_id))
        return [wrong, right]

    monkeypatch.setattr(kb.database, "search_source_chunks", search)
    monkeypatch.setattr(rag, "_query_entities", lambda *a: (set(), {"entities": {}, "doc_entities": {}}))
    monkeypatch.setattr(rag, "_profile_context", lambda *a: "")
    monkeypatch.setattr(rag, "search_faq_index", AsyncMock(return_value=rag.RetrievalResult("faq", [wrong], 0.99)))
    monkeypatch.setattr(rag, "search_kb_index", AsyncMock(return_value=rag.RetrievalResult("kb", [wrong], 0.99)))
    text, meta = asyncio.run(rag.build_grounded_context("Opening hours", "fixture", required_topic="Cedar Lake"))
    assert seen == [("Cedar Lake Opening hours", "fixture")]
    assert "No fixed opening hours" in text and "7 AM" not in text
    assert meta["evidence"]


def test_pdf_intake_indexes_each_reviewed_document_under_its_filename(monkeypatch):
    from backend.services.pdf_intake import PdfIntakeService
    from kb.services import rag

    calls = []
    def save(**kwargs):
        calls.append(kwargs)
        return {"success": True, "chunks": 2}
    monkeypatch.setattr(rag, "add_document_to_kb", save)
    intake = PdfIntakeService("fixture")
    scheduled = []
    monkeypatch.setattr(intake, "_schedule_reindex", scheduled.append)
    summary = {"warnings": []}
    intake._place_knowledge({"knowledge_articles": [
        {"source_file": "one.pdf", "markdown_content": "[Page 1]\n## Cedar\nOne"},
        {"source_file": "two.pdf", "markdown_content": "[Page 1]\n## Copper\nTwo"},
    ]}, summary, None)
    assert [call["filename"] for call in calls] == ["one.pdf", "two.pdf"]
    assert {call["tenant_id"] for call in calls} == {"fixture"}
    assert summary["kb_chunks_indexed"] == 4 and scheduled == [None]


def test_explicit_absence_is_attached_to_the_requested_attribute():
    from kb.services.document_grounding import explicit_absence

    evidence = "## Cedar Lake\nThere are no fixed visiting hours — access depends on weather."
    assert explicit_absence("Visiting hours", "Cedar Lake", evidence) == (
        "There are no fixed visiting hours — access depends on weather."
    )
    assert explicit_absence("Bus tickets", "Cedar Lake", evidence) == ""


def test_measurements_are_quoted_from_a_matching_source_heading():
    from kb.services.document_grounding import labelled_measurements

    source = "## Peak Loop\nElevation & Distance\n• Peak Loop summit: 200 m • Circuit distance: 7 km"
    answer = labelled_measurements("Elevation and distance of it", "Peak Loop", source)
    assert "200 m" in answer and "7 km" in answer
    assert labelled_measurements("Tickets and hours", "Peak Loop", source) == ""


def test_booking_link_requires_official_booking_evidence():
    from kb.services.document_grounding import documented_booking_link

    evidence = "Official registration portal: https://booking.example.org • News: https://news.example.org"
    assert documented_booking_link("📍 Book Visit", evidence).endswith("https://booking.example.org")
    assert documented_booking_link("View history", evidence) == ""
    assert documented_booking_link("Apply", "Process: apply online at https://apply.example.org").endswith(
        "https://apply.example.org"
    )
    assert documented_booking_link("Book visit", "Official news: https://news.example.org") == ""


def test_opening_window_is_taken_from_the_named_field_with_its_caveat():
    from kb.services.document_grounding import labelled_opening_window

    source = "Museum: open about 8:00 AM–4:30 PM (later on Sundays); garden: open from 7:00 AM to 8:00 PM."
    answer = labelled_opening_window("Museum hours", "Gallery District", source)
    assert answer == "Museum: open about 8:00 AM–4:30 PM (later on Sundays)."
    assert labelled_opening_window("Parking information", "Gallery District", source) == ""


def test_spelled_units_do_not_match_bare_numbers_or_other_dimensions():
    evidence = "Dial 108 in an emergency. The circuit is 52 km."
    assert validate_scoped_answer("The circuit is 52 kilometers.", evidence) == "The circuit is 52 kilometers."
    assert validate_scoped_answer("The circuit is 108-kilometer.", evidence) == UNKNOWN
    assert validate_scoped_answer("The circuit is 52 meters.", evidence) == UNKNOWN
    draft = "The loop follows the river. It is a 108-kilometer circuit. The trail starts at the visitor center."
    assert validate_scoped_answer(draft, evidence, allow_partial=True) == (
        "The loop follows the river. The trail starts at the visitor center."
    )
