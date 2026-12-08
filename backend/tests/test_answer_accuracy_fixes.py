"""Regression tests for imperfect WhatsApp answers.

Covers:
1. RAG starvation defaults (CE missing → RRF scores must not be filtered out)
2. Deterministic contact replies extract phones instead of dumping PDF noise
3. Free-text / typo place detection so "Ganga sugar" locks onto Gangasagar
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for _path in (BACKEND_DIR, PROJECT_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Heavy ML packages are optional in this cloud image; stub enough for import.
class _FakeEncoder:
    def __init__(self, *args, **kwargs):
        self.dim = 384

    def encode(self, texts, normalize_embeddings=True):
        import numpy as np

        texts = list(texts)
        return np.zeros((len(texts), self.dim), dtype="float32")

    def predict(self, pairs):
        return [0.0 for _ in pairs]


if "sentence_transformers" not in sys.modules:
    _st = types.ModuleType("sentence_transformers")
    _st.SentenceTransformer = _FakeEncoder
    _st.CrossEncoder = _FakeEncoder
    sys.modules["sentence_transformers"] = _st
if "torch" not in sys.modules:
    sys.modules["torch"] = types.ModuleType("torch")

from faq import service as faq_service
from kb.services import kb_entities as ke
from services import unified_retrieval as ur


class AnswerAccuracyFixesTests(unittest.TestCase):
    def test_context_score_defaults_do_not_starve_rrf(self):
        self.assertEqual(ur.FAQ_CONTEXT_MIN_SCORE, 0.0)
        self.assertEqual(ur.KB_CONTEXT_MIN_SCORE, 0.0)
        # Typical RRF fusion scores when the cross-encoder weights are absent.
        self.assertGreater(0.016, ur.FAQ_CONTEXT_MIN_SCORE)
        self.assertGreater(0.016, ur.KB_CONTEXT_MIN_SCORE)

    def test_extract_contact_facts_skips_pdf_noise(self):
        raw = (
            "Gangasagar Mela 2027 — Pilgrimage Operations Reference\n"
            "Compiled 25 Nov 2026 · Sources: s24pgs.gov.in\n"
            "--- Page 21 ---\n"
            "Reformatted for AI similarity search\n"
            "Gangasagar Mela Toll-Free Helpline: 1800 532 5328\n"
            "Secondary: 1800 345 2023\n"
            "Email: help@gangasagar.example\n"
        )
        facts = faq_service._extract_contact_facts(raw)
        joined = " | ".join(facts).lower()
        self.assertIn("1800", joined)
        self.assertIn("help@gangasagar.example", joined)
        self.assertNotIn("page 21", joined)
        self.assertNotIn("reformatted", joined)

    def test_deterministic_contact_answer_returns_clean_facts(self):
        chunk = (
            "--- Page 21 ---\n"
            "Gangasagar Mela Toll-Free Helpline: 1800 532 5328\n"
            "Control Room Phone: 033 2234 5678\n"
        )

        class _FakeIndex:
            is_built = True

            def build(self, block=False):
                return None

            def search(self, message, k=10, tenant_id=None):
                return [(chunk, {"source_file": "gangasagar.pdf"}, 0.02)]

        with patch.object(faq_service, "faq_index", _FakeIndex()):
            answer = faq_service._deterministic_contact_answer(
                "Helpline number for gangasagar mela", "t"
            )

        self.assertTrue(answer)
        self.assertIn("1800 532 5328", answer)
        self.assertNotIn("Page 21", answer)
        self.assertNotIn("Reformatted", answer)

    def test_deterministic_contact_falls_through_without_phones(self):
        chunk = (
            "--- Page 3 ---\n"
            "Contact the local administration for support during the mela.\n"
            "Compiled 25 Nov 2026 · Sources: example.gov\n"
        )

        class _FakeIndex:
            is_built = True

            def build(self, block=False):
                return None

            def search(self, message, k=10, tenant_id=None):
                return [(chunk, {"source_file": "noise.pdf"}, 0.9)]

        with patch.object(faq_service, "faq_index", _FakeIndex()):
            answer = faq_service._deterministic_contact_answer("helpline", "t")
        self.assertEqual(answer, "")

    def test_detect_gangasagar_typo(self):
        place, _ = faq_service._detect_spiritual_place_in_text(
            "Tell me history of Ganga sugar"
        )
        self.assertEqual(place, "gangasagar")
        place2, _ = faq_service._detect_spiritual_place_in_text("ganga sagar calendar")
        self.assertEqual(place2, "gangasagar")

    def test_expand_query_anchors_gangasagar_typo(self):
        expanded = faq_service._expand_topic_search_query(
            "", "Tell me history of Ganga sugar"
        )
        self.assertIn("Gangasagar", expanded)

    def test_named_entities_fuzzy_typo(self):
        rows = [
            {
                "id": 1,
                "title": "Gangasagar Mela",
                "tags": json.dumps(["Gangasagar Mela"]),
                "chunks_json": json.dumps([
                    "Gangasagar Mela is held at Sagar Island every Makar Sankranti."
                ]),
            },
            {
                "id": 2,
                "title": "Jagannath Rath Yatra",
                "tags": json.dumps(["Jagannath Rath Yatra"]),
                "chunks_json": json.dumps([
                    "Jagannath Rath Yatra happens in Puri each year."
                ]),
            },
        ]
        ke.invalidate_entity_catalog()
        with patch.multiple(
            ke,
            _load_catalog_rows=lambda tid: rows,
            _tenant_variants=lambda tid: [tid],
        ):
            catalog = ke.tenant_entity_catalog("t")
            named = ke.named_entities("Tell me history of Ganga sugar", catalog)
        self.assertTrue(named)
        self.assertEqual(ke.entity_display_names(named, catalog), ["Gangasagar Mela"])

    def test_low_rrf_kb_chunk_is_kept(self):
        faq_result = ur.RetrievalResult(source="faq", chunks=[], best_score=0.0)
        kb_result = ur.RetrievalResult(
            source="kb",
            chunks=[{
                "text": "Gangasagar Mela history and Kapil Muni temple overview.",
                "metadata": {"doc_id": 9, "chunk_index": 0},
                "score": 0.016,
            }],
            best_score=0.016,
        )
        with (
            patch(
                "services.conversation_language.translate_query_for_search",
                new=AsyncMock(return_value="Gangasagar history"),
            ),
            patch.object(ur, "search_faq_index", new=AsyncMock(return_value=faq_result)),
            patch.object(ur, "search_kb_index", new=AsyncMock(return_value=kb_result)),
            patch.object(ur, "_profile_context", return_value=""),
            patch.object(ur, "_query_entities", return_value=(set(), {"entities": {}, "doc_entities": {}, "token_entities": {}})),
        ):
            context, metadata = asyncio.run(
                ur.build_grounded_context("Gangasagar history", "test-tenant")
            )
        self.assertIn("Gangasagar", context)
        self.assertTrue(metadata.get("evidence"))


if __name__ == "__main__":
    unittest.main()
