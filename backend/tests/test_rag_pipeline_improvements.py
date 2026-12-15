"""Regression tests for RAG pipeline quality fixes.

Covers query enhancement, context packing, response cleaning, evidence
assessment, follow-up entity priority, and tenant-aware classification wiring.
Does not call live LLMs or WhatsApp.
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for _path in (BACKEND_DIR, PROJECT_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Stub heavy optional deps so collection succeeds in lean environments.
if "sentence_transformers" not in sys.modules:
    _st = types.ModuleType("sentence_transformers")

    class _FakeEncoder:
        def __init__(self, *args, **kwargs):
            self.dim = 384

        def encode(self, texts, normalize_embeddings=True):
            import numpy as np

            texts = list(texts)
            return np.zeros((len(texts), self.dim), dtype="float32")

        def predict(self, pairs):
            return [0.0 for _ in pairs]

    _st.SentenceTransformer = _FakeEncoder
    _st.CrossEncoder = _FakeEncoder
    sys.modules["sentence_transformers"] = _st
if "torch" not in sys.modules:
    sys.modules["torch"] = types.ModuleType("torch")
if "faiss" not in sys.modules:
    _faiss = types.ModuleType("faiss")
    _faiss.IndexFlatIP = object
    _faiss.read_index = lambda *a, **k: None
    _faiss.write_index = lambda *a, **k: None
    sys.modules["faiss"] = _faiss
if "rank_bm25" not in sys.modules:
    _bm25 = types.ModuleType("rank_bm25")

    class _BM25Okapi:
        def __init__(self, *args, **kwargs):
            pass

        def get_scores(self, query):
            return []

    _bm25.BM25Okapi = _BM25Okapi
    sys.modules["rank_bm25"] = _bm25
if "bson" not in sys.modules:
    sys.modules["bson"] = types.ModuleType("bson")

from kb.services import orchestrator as orch
from services import unified_retrieval as ur


class PackPromptContextTests(unittest.TestCase):
    def test_keeps_full_context_under_budget(self):
        text = "Price is 199.\n\n---\n\nHours are 9-5."
        self.assertEqual(ur.pack_prompt_context(text, max_chars=500, max_tokens=2000), text)

    def test_drops_whole_chunks_not_mid_value(self):
        chunks = [
            "Chunk A with price 100",
            "Chunk B with price 200",
            "Chunk C with long filler " + ("x" * 400),
        ]
        text = "\n\n---\n\n".join(chunks)
        packed = ur.pack_prompt_context(text, max_chars=80, max_tokens=40)
        self.assertIn("price 100", packed)
        self.assertNotIn("long filler", packed)
        # Must not slice through the first chunk mid-token when room exists for it.
        self.assertTrue(packed.startswith("Chunk A"))

    def test_score_defaults_do_not_starve_rrf(self):
        self.assertEqual(ur.FAQ_CONTEXT_MIN_SCORE, 0.0)
        self.assertEqual(ur.KB_CONTEXT_MIN_SCORE, 0.0)
        self.assertGreater(0.016, ur.FAQ_CONTEXT_MIN_SCORE)


class EvidenceAssessmentTests(unittest.TestCase):
    def test_none_without_evidence(self):
        result = ur.assess_evidence_sufficiency({"evidence": False}, "price?")
        self.assertEqual(result["status"], "none")

    def test_sufficient_with_strong_score(self):
        result = ur.assess_evidence_sufficiency(
            {"evidence": True, "faq_best_score": 0.4, "kb_best_score": 0.1, "faq_count": 1, "kb_count": 0},
            "hours?",
        )
        self.assertEqual(result["status"], "sufficient")

    def test_partial_for_thin_specific(self):
        result = ur.assess_evidence_sufficiency(
            {
                "evidence": True,
                "faq_best_score": 0.02,
                "kb_best_score": 0.0,
                "faq_count": 1,
                "kb_count": 0,
                "source_hits": [{"score": 0.02}],
            },
            "what is the price?",
        )
        self.assertEqual(result["status"], "partial")


class QueryEnhancementTests(unittest.TestCase):
    def test_substring_it_does_not_trigger_enhancement(self):
        with patch.object(
            orch,
            "get_conversation_context",
            return_value={
                "active_product_name": "Product A",
                "active_category": None,
                "context_age_minutes": 1,
            },
        ):
            # "credit" contains substring "it" but must not enhance.
            out = orch.enhance_query_with_context("Do you offer credit?", "wa1")
        self.assertEqual(out, "Do you offer credit?")

    def test_pronoun_follow_up_gets_product_anchor(self):
        with patch.object(
            orch,
            "get_conversation_context",
            return_value={
                "active_product_name": "Product A",
                "active_category": None,
                "context_age_minutes": 1,
            },
        ):
            out = orch.enhance_query_with_context("What is its price?", "wa1")
        self.assertIn("Product A", out)
        self.assertIn("price", out.lower())

    def test_explicit_other_product_overrides_history(self):
        with patch.object(
            orch,
            "get_conversation_context",
            return_value={
                "active_product_name": "Product A",
                "active_category": None,
                "context_age_minutes": 1,
            },
        ):
            out = orch.enhance_query_with_context("What is the price of Product B?", "wa1")
        self.assertEqual(out, "What is the price of Product B?")
        self.assertNotIn("Product A", out)


class ResponseCleaningTests(unittest.TestCase):
    def test_code_fences_preserve_contents(self):
        from backend.app.services.whatsapp import kb_handler as kh

        with patch.object(kh, "_format_response", side_effect=lambda t, message_type=None: t):
            with patch.object(kh, "get_response_settings", return_value={"max_reply_chars": 3500}):
                cleaned = kh._clean_response(
                    "Run `npm install` then:\n```bash\ncurl https://example.com/api\n```\nDone."
                )
        self.assertIn("npm install", cleaned)
        self.assertIn("curl https://example.com/api", cleaned)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("`npm", cleaned)


class DynamicPromptNoHardTruncationTests(unittest.TestCase):
    def test_generate_prompt_keeps_long_context(self):
        from kb.services import brain

        long_context = ("Important price is 4999.\n\n---\n\n" * 40) + "Final fact 888."
        captured = {}

        async def capture(name, url, model, api_key, api_type, system_prompt, user_query):
            captured["prompt"] = system_prompt
            return '{"answer": "ok", "next_actions": []}'

        # Force a provider with a fake key so the LLM path runs.
        fake_providers = {
            "groq": ("groq", "http://localhost", "model", "fake-key", "openai"),
        }
        with patch.object(brain, "_call_llm_provider", new=capture):
            with patch.object(brain, "_parse_dynamic_json", return_value={"answer": "ok", "next_actions": []}):
                with patch.dict(os.environ, {"API_PROVIDER": "groq", "GROQ_API_KEY": "fake-key"}):
                    # Patch the local all_providers construction by stubbing keys used inside.
                    original = brain.generate_ollama_dynamic_response

                    async def wrapped(*args, **kwargs):
                        # Monkeypatch providers dict construction indirectly via GROQ_API_KEY import
                        return await original(*args, **kwargs)

                    with patch("kb.services.brain.GROQ_API_KEY", "fake-key"):
                        with patch("kb.services.brain.MISTRAL_API_KEY", ""):
                            with patch("kb.services.brain.QWEN_API_KEY", ""):
                                asyncio.run(
                                    brain.generate_ollama_dynamic_response(
                                        "SYSTEM",
                                        "what is the price?",
                                        context=long_context,
                                        conversation_history=[
                                            {"user": "Tell me about Product A", "assistant": "Features..."}
                                        ],
                                        original_query="what is its price?",
                                    )
                                )
        prompt = captured.get("prompt", "")
        self.assertIn("Retrieved Knowledge", prompt)
        self.assertIn("Relevant Conversation History", prompt)
        self.assertIn("Product A", prompt)
        # Must keep more than the old 2000-char hard cut when budget allows.
        self.assertGreater(len(prompt), 2500)
        self.assertIn("Important price is 4999", prompt)


class ClassifyTenantPropagationTests(unittest.TestCase):
    def test_process_message_passes_tenant_to_classifier(self):
        import backend.app.services.whatsapp.message as message_mod

        calls = {}

        def fake_classify(text, tenant_id=None, wa_id=""):
            calls["tenant_id"] = tenant_id
            calls["wa_id"] = wa_id
            return "greeting"

        with patch.object(message_mod, "classify_query", side_effect=fake_classify):
            with patch(
                "shared.tenancy.resolver.resolve_effective_tenant_id",
                return_value="tenant-x",
            ):
                with patch("routing.database.set_request_tenant"):
                    # Short-circuit after classification by raising on later work.
                    with patch.object(message_mod, "_is_button_reply", return_value=False):
                        with patch(
                            "backend.services.message_intelligence.analyze_message",
                            side_effect=RuntimeError("stop-after-classify"),
                        ):
                            try:
                                asyncio.run(
                                    message_mod.process_message(
                                        "hello",
                                        wa_id="919999999999",
                                        tenant_id="tenant-x",
                                    )
                                )
                            except RuntimeError as exc:
                                if "stop-after-classify" not in str(exc):
                                    # process_message may swallow intelligence errors;
                                    # fall through and assert classify was called.
                                    pass
        self.assertEqual(calls.get("tenant_id"), "tenant-x")
        self.assertEqual(calls.get("wa_id"), "919999999999")


class FaqFollowUpEntityPriorityTests(unittest.TestCase):
    def test_resolve_entity_anchor_prefers_current_message(self):
        from faq import service as faq_service

        hints, prepend, overridden = faq_service._resolve_entity_anchor(
            named_in_message=["Product B"],
            stored_key="product_a",
            stored_label="Product A",
        )
        self.assertEqual(hints, ["Product B"])
        self.assertIsNone(prepend)
        self.assertTrue(overridden)


class ObservabilityRedactionTests(unittest.TestCase):
    def test_redacts_query_by_default(self):
        with patch.object(ur, "rag_debug_logging_enabled", return_value=False):
            with self.assertLogs("unified_retrieval", level="INFO") as cm:
                ur.log_rag_observation(
                    "unit_test",
                    {"original_query": "secret customer question", "tenant_id": "t1"},
                )
        joined = " ".join(cm.output)
        self.assertIn("redacted", joined)
        self.assertNotIn("secret customer question", joined)


class UnifiedFlagTests(unittest.TestCase):
    def test_unified_enabled_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RAG_USE_UNIFIED_RETRIEVAL", None)
            self.assertTrue(ur.rag_unified_retrieval_enabled())

    def test_unified_can_be_disabled(self):
        with patch.dict(os.environ, {"RAG_USE_UNIFIED_RETRIEVAL": "0"}):
            self.assertFalse(ur.rag_unified_retrieval_enabled())


if __name__ == "__main__":
    unittest.main()
