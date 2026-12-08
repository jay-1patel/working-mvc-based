import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch, MagicMock
import os
import sys

# Ensure backend is on sys.path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from faq import service as faq_service
from faq.service import _detect_destination
from database import get_recent_history
from kb.services import kb_entities as ke
from services import unified_retrieval

# Entities exist only because the tenant's own KB rows are tagged with them.
CATALOG_ROWS = [
    {"id": 1, "tags": json.dumps(["Gujarat"]),
     "chunks_json": json.dumps(["Best of Gujarat 5N/6D covers Ahmedabad, Somnath, Dwarka and Gir."])},
    {"id": 2, "tags": json.dumps(["Goa"]),
     "chunks_json": json.dumps(["Stay in 3-star hotels in Goa, ₹18,500 includes breakfast and dinner."])},
    {"id": 3, "tags": json.dumps(["North Temple"]),
     "chunks_json": json.dumps(["North Temple timings and darshan."])},
    {"id": 4, "tags": json.dumps(["Kumbh"]),
     "chunks_json": json.dumps(["Kumbh information and bathing dates."])},
    {"id": 5, "tags": "[]",
     "chunks_json": json.dumps(["Cancellation made 15 days prior to travel date receives an 80% refund."])},
]
for _row in CATALOG_ROWS:
    _row["title"] = (json.loads(_row["tags"]) or ["policies.pdf"])[0]


class TestDestinationIsolationAndRAG(unittest.TestCase):
    def setUp(self):
        ke.invalidate_entity_catalog()
        self._patches = [
            patch.multiple(ke, _load_catalog_rows=lambda tid: CATALOG_ROWS, _tenant_variants=lambda tid: [tid]),
            patch.object(faq_service, "_resolve_tenant_id", side_effect=lambda tid=None: tid),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        ke.invalidate_entity_catalog()

    def test_detect_destination(self):
        self.assertEqual(_detect_destination("In my Gujarat package Which hotel ????", "t"), "Gujarat")
        self.assertEqual(_detect_destination("What are the best places in Goa?", "t"), "Goa")
        self.assertIsNone(_detect_destination("What is your refund policy?", "t"))
        self.assertIsNone(_detect_destination("Gujarat or Goa?", "t"))
        self.assertIsNone(_detect_destination("In my Gujarat package", None))

    def test_entity_chunk_conflicts(self):
        catalog = ke.tenant_entity_catalog("t")
        named = ke.named_entities("Gujarat hotels", catalog)

        self.assertTrue(
            ke.chunk_conflicts("Stay in 3-star hotels in domestic Goa", None, named, catalog),
            "Goa chunk should conflict when Gujarat is named",
        )
        self.assertFalse(
            ke.chunk_conflicts("Best of Gujarat covers Ahmedabad.", None, named, catalog),
            "Gujarat chunk should NOT conflict when Gujarat is named",
        )
        self.assertFalse(
            ke.chunk_conflicts("Cancellation receives an 80% refund.", None, named, catalog),
            "General policy chunk should NOT conflict",
        )
        self.assertFalse(
            ke.chunk_conflicts("We offer tours in Gujarat as well as Goa.", None, named, catalog),
            "Chunk naming the requested entity should not conflict",
        )
        self.assertTrue(
            ke.chunk_conflicts("Hotel list", 2, named, catalog),
            "A row tagged with another entity conflicts",
        )

    def test_north_temple_retrieval_excludes_kumbh_website(self):
        self.assertEqual(_detect_destination("North Temple timings", "test-tenant"), "North Temple")
        faq_result = unified_retrieval.RetrievalResult(
            source="faq",
            chunks=[
                {
                    "text": "North Temple timings. Official Website: https://north-temple.example",
                    "metadata": {"source_file": "north-temple.md"},
                    "score": 0.9,
                },
                {
                    "text": "Kumbh information. Official Website: https://kumbh.example",
                    "metadata": {"source_file": "kumbh-website.md"},
                    "score": 0.89,
                },
            ],
            best_score=0.9,
        )
        empty_result = unified_retrieval.RetrievalResult(
            source="kb", chunks=[], best_score=0.0
        )

        with (
            patch(
                "services.conversation_language.translate_query_for_search",
                new=AsyncMock(return_value="North Temple timings"),
            ),
            patch.object(
                unified_retrieval, "search_faq_index", new=AsyncMock(return_value=faq_result)
            ),
            patch.object(
                unified_retrieval, "search_kb_index", new=AsyncMock(return_value=empty_result)
            ),
            patch.object(unified_retrieval, "_profile_context", return_value=""),
            patch.object(unified_retrieval, "_entity_rows_fallback", return_value=[]),
        ):
            context, metadata = asyncio.run(
                unified_retrieval.build_grounded_context(
                    "North Temple timings", "test-tenant"
                )
            )

        self.assertIn("north-temple.example", context)
        self.assertNotIn("kumbh.example", context)
        self.assertTrue(metadata["evidence"])

    def test_route_tag_stripping_in_recent_history(self):
        # Route tags are stripped and the transcript is oldest-first, which
        # is the order a follow-up prompt consumes.
        from datetime import datetime, timedelta, timezone

        from db.mongo import Repository
        from mongo_test_support import MongomockSession

        now = datetime.now(timezone.utc)
        mongo = MongomockSession().start()
        try:
            repo = Repository("chat_history")
            repo.insert({
                "wa_id": "919512777899",
                "message": "[send2] In my Gujarat package",
                "response": "Sure, what would you like to know?",
                "tenant_id": "hist-tenant",
                "created_at": now - timedelta(minutes=1),
            })
            repo.insert({
                "wa_id": "919512777899",
                "message": "[webhook] Which hotel ????",
                "response": "Hotels are assigned based on category.",
                "tenant_id": "hist-tenant",
                "created_at": now,
            })
            history = get_recent_history("919512777899", limit=5, tenant_id="hist-tenant")
        finally:
            mongo.stop()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["user"], "In my Gujarat package")
        self.assertEqual(history[1]["user"], "Which hotel ????")


if __name__ == "__main__":
    unittest.main()
