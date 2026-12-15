#!/usr/bin/env python3
"""Offline deterministic checks for RAG pipeline quality fixes.

Runs without WhatsApp, LLMs, or production data. Compares key behaviors
that caused incomplete / incorrect answers (truncation, bad enhancement,
destructive cleaning, score starvation).

Usage:
    PYTHONPATH=.:backend python3 eval/rag_pipeline_offline_eval.py
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

# Lean-env stubs (same approach as unit tests).
if "sentence_transformers" not in sys.modules:
    _st = types.ModuleType("sentence_transformers")

    class _FakeEncoder:
        def __init__(self, *a, **k):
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
    sys.modules["faiss"] = _faiss
if "rank_bm25" not in sys.modules:
    _bm = types.ModuleType("rank_bm25")

    class _BM25:
        def __init__(self, *a, **k):
            pass

        def get_scores(self, q):
            return []

    _bm.BM25Okapi = _BM25
    sys.modules["rank_bm25"] = _bm

from unittest.mock import patch

from kb.services import orchestrator as orch
from services import unified_retrieval as ur


CASES = []


def check(name: str, ok: bool, detail: str = ""):
    CASES.append({"name": name, "ok": bool(ok), "detail": detail})
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    # 1) Score floors no longer starve RRF
    check(
        "rrf_score_floor",
        ur.FAQ_CONTEXT_MIN_SCORE == 0.0 and ur.KB_CONTEXT_MIN_SCORE == 0.0,
        f"faq={ur.FAQ_CONTEXT_MIN_SCORE} kb={ur.KB_CONTEXT_MIN_SCORE}",
    )

    # 2) Token-aware packing keeps early facts
    packed = ur.pack_prompt_context(
        "Price is 199 INR\n\n---\n\n" + ("filler " * 200) + "\n\n---\n\nTrailer",
        max_chars=80,
        max_tokens=40,
    )
    check("pack_keeps_price", "199" in packed, packed[:80])

    # 3) Query enhancement: no false 'it' substring, explicit entity wins
    ctx = {
        "active_product_name": "Product A",
        "active_category": None,
        "context_age_minutes": 1,
    }
    with patch.object(orch, "get_conversation_context", return_value=ctx):
        check(
            "no_substring_it",
            orch.enhance_query_with_context("Do you offer credit?", "wa") == "Do you offer credit?",
        )
        check(
            "pronoun_followup",
            "Product A" in orch.enhance_query_with_context("What is its price?", "wa"),
        )
        check(
            "explicit_entity_override",
            orch.enhance_query_with_context("What is the price of Product B?", "wa")
            == "What is the price of Product B?",
        )

    # 4) Evidence assessment
    check(
        "evidence_none",
        ur.assess_evidence_sufficiency({"evidence": False})["status"] == "none",
    )
    check(
        "evidence_sufficient",
        ur.assess_evidence_sufficiency(
            {"evidence": True, "faq_best_score": 0.5, "kb_best_score": 0.0, "faq_count": 2, "kb_count": 0}
        )["status"]
        == "sufficient",
    )

    # 5) Response cleaning preserves code/URL
    from backend.app.services.whatsapp import kb_handler as kh

    with patch.object(kh, "_format_response", side_effect=lambda t, message_type=None: t):
        with patch.object(kh, "get_response_settings", return_value={"max_reply_chars": 3500}):
            cleaned = kh._clean_response("Use `curl https://api.example/v1` now.")
    check("clean_preserves_url", "https://api.example/v1" in cleaned and "`" not in cleaned)

    # 6) Rollback flag
    with patch.dict(os.environ, {"RAG_USE_UNIFIED_RETRIEVAL": "0"}):
        check("rollback_flag", ur.rag_unified_retrieval_enabled() is False)

    passed = sum(1 for c in CASES if c["ok"])
    total = len(CASES)
    print(f"\nOffline RAG eval: {passed}/{total} passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
