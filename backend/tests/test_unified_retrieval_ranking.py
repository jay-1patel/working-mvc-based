"""Unit tests for place-aware retrieval ranking / FAQ-KB packing."""
from __future__ import annotations

import unittest

from services import unified_retrieval as ur


class UnifiedRetrievalRankingTests(unittest.TestCase):
    def test_place_anchors_from_expanded_query(self):
        q = "gangasagar_calendar Calendar Gangasagar Mela Sagar Island Kapil Muni dates"
        self.assertIn("gangasagar", ur._query_place_anchors(q))

    def test_competing_place_chunk_is_demoted(self):
        query = "Gangasagar Mela calendar dates muhurat"
        anchors = ur._query_place_anchors(query)
        topic = ur._detect_query_topic(query)
        good = {
            "text": "Gangasagar Mela Punya Kaal 15 January 2027 06:19 AM to 05:13 PM IST",
            "score": 0.40,
        }
        bad = {
            "text": "Kumbh Mela Amrit Snan at Prayagraj Sangam helpline 1070",
            "score": 0.55,
        }
        good_s = ur._adjusted_chunk_score(good, query, anchors, topic)
        bad_s = ur._adjusted_chunk_score(bad, query, anchors, topic)
        self.assertGreater(good_s, bad_s)

    def test_fact_rich_calendar_chunk_boosted(self):
        query = "Jagannath Rath Yatra calendar 2026 dates"
        anchors = ur._query_place_anchors(query)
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
            ur._adjusted_chunk_score(rich, query, anchors, topic),
            ur._adjusted_chunk_score(thin, query, anchors, topic),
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
                "metadata": {"doc_id": 1, "chunk_index": 4},
            }
        ]
        packed = ur._pack_grounded_chunks(
            faq,
            kb,
            query="Gangasagar calendar dates timings helpline",
            place_anchors=["gangasagar"],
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
