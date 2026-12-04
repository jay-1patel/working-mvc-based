import asyncio
import unittest
from unittest.mock import AsyncMock, patch, MagicMock
import os
import sys

# Ensure backend is on sys.path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from faq.service import (
    _detect_destination,
    _is_conflicting_dest_chunk,
    KNOWN_DESTINATIONS,
)
from database import get_recent_history
from services import unified_retrieval


class TestDestinationIsolationAndRAG(unittest.TestCase):
    def test_detect_destination(self):
        self.assertEqual(_detect_destination("In my Gujarat package Which hotel ????"), "gujarat")
        self.assertEqual(_detect_destination("What are the best places in Goa?"), "goa")
        self.assertEqual(_detect_destination("Tell me about Srinagar and Gulmarg tour"), "kashmir")
        self.assertEqual(_detect_destination("Munnar houseboat package"), "kerala")
        self.assertIsNone(_detect_destination("What is your refund policy?"))

    def test_is_conflicting_dest_chunk(self):
        target = "gujarat"

        # Chunk about Goa
        goa_chunk = "Stay in comfortable 3-star/4-star hotels in domestic Goa ... ₹18,500 includes hotel, breakfast and dinner"
        goa_meta = {"source_file": "faq3.txt"}
        self.assertTrue(
            _is_conflicting_dest_chunk(goa_chunk, goa_meta, target),
            "Goa chunk should conflict when target is Gujarat",
        )

        # Chunk about Gujarat
        gujarat_chunk = "Best of Gujarat 5N/6D covers Ahmedabad, Somnath, Dwarka and Gir."
        gujarat_meta = {"source_file": "02_gujarat_packages.md"}
        self.assertFalse(
            _is_conflicting_dest_chunk(gujarat_chunk, gujarat_meta, target),
            "Gujarat chunk should NOT conflict when target is Gujarat",
        )

        # Generic chunk mentioning no specific competing destination
        policy_chunk = "Cancellation made 15 days prior to travel date receives an 80% refund."
        policy_meta = {"source_file": "policy.md"}
        self.assertFalse(
            _is_conflicting_dest_chunk(policy_chunk, policy_meta, target),
            "General policy chunk should NOT conflict",
        )

        # Chunk mentioning both (e.g. combined brochure) should not be dropped
        multi_chunk = "We offer tours in Gujarat as well as Goa and Kerala."
        multi_meta = {"source_file": "destinations.md"}
        self.assertFalse(
            _is_conflicting_dest_chunk(multi_chunk, multi_meta, target),
            "Chunk mentioning target destination should not conflict",
        )

    def test_north_temple_retrieval_excludes_kumbh_website(self):
        self.assertEqual(_detect_destination("North Temple timings"), "north_temples")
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
