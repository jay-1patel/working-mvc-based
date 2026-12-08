"""Unit tests for entity-aware retrieval ranking / FAQ-KB packing."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from kb.services import kb_entities as ke
from services import unified_retrieval as ur

# A tenant KB as the catalogue sees it: tagged entity rows plus one untagged row.
CATALOG_ROWS = [
    {"id": 1, "tags": json.dumps(["Vaishno Devi"]),
     "chunks_json": json.dumps(["Vaishno Devi dharamshala near Katra registration details"])},
    {"id": 2, "tags": json.dumps(["Kumbh Mela"]),
     "chunks_json": json.dumps(["Kumbh Mela Amrit Snan at Prayagraj Sangam helpline 1070"])},
    {"id": 3, "tags": json.dumps(["Gangasagar Mela"]),
     "chunks_json": json.dumps(["Gangasagar Mela Punya Kaal 15 January 2027 06:19 AM to 05:13 PM IST"])},
    {"id": 4, "tags": json.dumps(["Jagannath Rath Yatra"]),
     "chunks_json": json.dumps(["Jagannath Rath Yatra Puri Main Rath Yatra Thursday 16 July 2026"])},
    {"id": 5, "tags": "[]",
     "chunks_json": json.dumps(["Cancellation 15 days prior receives an 80% refund.", "Office hours 9 to 6."])},
    {"id": 6, "title": "FAQ: Do you offer EMI?", "tags": json.dumps(["faq", "knowledge_gap"]),
     "chunks_json": json.dumps(["EMI options are available."])},
]
for _row in CATALOG_ROWS:
    _row.setdefault("title", (json.loads(_row["tags"]) or ["policies.pdf"])[0])


class UnifiedRetrievalRankingTests(unittest.TestCase):
    def setUp(self):
        ke.invalidate_entity_catalog()
        self._patch = patch.multiple(
            ke,
            _load_catalog_rows=lambda tid: CATALOG_ROWS,
            _tenant_variants=lambda tid: [tid],
        )
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        ke.invalidate_entity_catalog()

    def test_entities_come_from_tenant_tags(self):
        named, catalog = ur._query_entities("Accommodation menu nt vaishno devi stay", "test-tenant")
        self.assertEqual(ke.entity_display_names(named, catalog), ["Vaishno Devi"])
        named, _ = ur._query_entities("What is your refund policy?", "test-tenant")
        self.assertEqual(named, set())

    def test_tags_that_are_not_the_row_title_are_not_entities(self):
        named, catalog = ur._query_entities("faq knowledge gap emi", "test-tenant")
        self.assertEqual(named, set())
        self.assertNotIn("faq", catalog["entities"])

    def test_no_entities_without_tags(self):
        with patch.multiple(ke, _load_catalog_rows=lambda tid: [CATALOG_ROWS[4]]):
            ke.invalidate_entity_catalog()
            named, _ = ur._query_entities("Vaishno Devi stay", "other-tenant")
        self.assertEqual(named, set())

    def test_vaishno_devi_accommodation_excludes_kumbh(self):
        faq_result = ur.RetrievalResult(
            source="faq",
            chunks=[
                {
                    "text": "Kumbh Mela Amrit Snan at Prayagraj Sangam helpline 1070",
                    "metadata": {"source_file": "kumbh.txt"},
                    "score": 0.90,
                },
                {
                    "text": "Vaishno Devi dharamshala near Katra registration details",
                    "metadata": {"source_file": "vaishno.txt"},
                    "score": 0.80,
                },
            ],
            best_score=0.90,
        )
        kb_result = ur.RetrievalResult(
            source="kb",
            chunks=[{
                "text": "Kumbh Mela Amrit Snan at Prayagraj Sangam helpline 1070",
                "metadata": {"doc_id": 2, "chunk_index": 0},
                "score": 0.95,
            }],
            best_score=0.95,
        )
        fallback = [{
            "text": "Vaishno Devi dharamshala near Katra registration details",
            "metadata": {"doc_id": 1, "chunk_index": 0},
            "score": 0.70,
        }]

        with (
            patch(
                "services.conversation_language.translate_query_for_search",
                new=AsyncMock(return_value="Vaishno Devi stay accommodation"),
            ),
            patch.object(ur, "search_faq_index", new=AsyncMock(return_value=faq_result)),
            patch.object(ur, "search_kb_index", new=AsyncMock(return_value=kb_result)),
            patch.object(ur, "_profile_context", return_value=""),
            patch.object(ur, "_entity_rows_fallback", return_value=fallback) as fb,
            patch.object(ur, "_expand_kb_neighbors", side_effect=lambda chunks, tid: chunks),
        ):
            context, metadata = asyncio.run(
                ur.build_grounded_context(
                    "Vaishno Devi stay accommodation",
                    "test-tenant",
                    intent_name="menu_nt_vaishno_devi_stay",
                )
            )

        fb.assert_called_once()
        self.assertIn("Vaishno Devi", context)
        self.assertNotIn("Kumbh Mela", context)
        self.assertEqual(metadata["place_anchor"], "Vaishno Devi")
        self.assertTrue(metadata["evidence"])

    def test_competing_entity_chunk_is_demoted(self):
        query = "Gangasagar Mela calendar dates muhurat"
        entities = ur._query_entities(query, "test-tenant")
        topic = ur._detect_query_topic(query)
        good = {
            "text": "Gangasagar Mela Punya Kaal 15 January 2027 06:19 AM to 05:13 PM IST",
            "score": 0.40,
        }
        bad = {
            "text": "Kumbh Mela Amrit Snan at Prayagraj Sangam helpline 1070",
            "score": 0.55,
        }
        good_s = ur._adjusted_chunk_score(good, query, entities, topic)
        bad_s = ur._adjusted_chunk_score(bad, query, entities, topic)
        self.assertGreater(good_s, bad_s)

    def test_tagged_row_of_other_entity_conflicts(self):
        named, catalog = ur._query_entities("Gangasagar dates", "test-tenant")
        self.assertTrue(ke.chunk_conflicts("Punya Kaal timings", 2, named, catalog))
        self.assertFalse(ke.chunk_conflicts("Punya Kaal timings", 3, named, catalog))
        self.assertFalse(ke.chunk_conflicts("Office hours 9 to 6.", 5, named, catalog))

    def test_fact_rich_calendar_chunk_boosted(self):
        query = "Jagannath Rath Yatra calendar 2026 dates"
        entities = ur._query_entities(query, "test-tenant")
        topic = "calendar"
        thin = {"text": "Jagannath Rath Yatra is held in Puri each year.", "score": 0.50}
        rich = {
            "text": (
                "Jagannath Rath Yatra Puri Main Rath Yatra Thursday 16 July 2026 "
                "Bahuda Yatra Friday 24 July 2026"
            ),
            "score": 0.45,
        }
        self.assertGreater(
            ur._adjusted_chunk_score(rich, query, entities, topic),
            ur._adjusted_chunk_score(thin, query, entities, topic),
        )

    def test_pack_keeps_kb_when_faq_is_strong(self):
        faq = [
            {
                "text": "FAQ says Gangasagar is important." * 20,
                "score": 0.90,
                "retrieval_source": "tenant_faq",
                "metadata": {},
            },
            {
                "text": "FAQ overview without timings.",
                "score": 0.80,
                "retrieval_source": "tenant_faq",
                "metadata": {},
            },
        ]
        kb = [
            {
                "text": "Gangasagar Mela Punya Kaal 06:19 AM to 05:13 PM IST on 15 January 2027. Helpline 1070.",
                "score": 0.42,
                "retrieval_source": "tenant_kb",
                "metadata": {"doc_id": 3, "chunk_index": 0},
            }
        ]
        query = "Gangasagar calendar dates timings helpline"
        packed = ur._pack_grounded_chunks(
            faq,
            kb,
            query=query,
            entities=ur._query_entities(query, "test-tenant"),
            topic="calendar",
        )
        sources = {c["retrieval_source"] for c in packed}
        self.assertIn("tenant_faq", sources)
        self.assertIn("tenant_kb", sources)
        self.assertTrue(any("06:19" in c["text"] for c in packed))

    def test_expand_kb_neighbors_pulls_adjacent(self):
        chunks = [
            {
                "text": "Primary hit about Gangasagar calendar overview",
                "score": 0.60,
                "metadata": {"doc_id": 9, "chunk_index": 1},
            }
        ]
        doc = [
            "Intro page",
            "Primary hit about Gangasagar calendar overview",
            "Punya Kaal 06:19 AM IST helpline 1070 contact details",
            "Unrelated trailing notes",
        ]

        def _fake_load(doc_id, tenant_id):
            self.assertEqual(doc_id, 9)
            return doc, "spiritual"

        original = ur._load_kb_chunks_json
        ur._load_kb_chunks_json = _fake_load  # type: ignore[assignment]
        try:
            expanded = ur._expand_kb_neighbors(chunks, "spiritual")
        finally:
            ur._load_kb_chunks_json = original  # type: ignore[assignment]
        texts = [c["text"] for c in expanded]
        self.assertIn("Primary hit about Gangasagar calendar overview", texts)
        self.assertIn("Punya Kaal 06:19 AM IST helpline 1070 contact details", texts)


if __name__ == "__main__":
    unittest.main()
