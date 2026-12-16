"""Offline replay of the PDF questions. All IDs and expectations are test fixtures."""
import argparse
import faulthandler
import asyncio
import json
import os
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
os.environ.update(HF_HUB_OFFLINE="1", OLLAMA_NUM_GPU="0")

CASES = [
    (2185, "menu_sonepur", "Temple Darshan"),
    (2186, "menu_sonepur", "Spiritual Guide"),
    (2189, "menu_kailash_yatra", "Temple Darshan"),
    (2190, "menu_kailash_yatra", "Spiritual Guide"),
    (2192, "menu_kailash_yatra", "Altitude and distance of it"),
    (2193, "menu_kailash_yatra", "Altitude and distance of kailash mansarovar"),
    (2194, "menu_kailash_yatra", "📍 Book Yatra"),
    (2203, "menu_rath_yatra", "Temple Arti"),
    (2204, "menu_rath_yatra", "Travel Assist"),
    (2206, "menu_rath_yatra", "Emergency Helpline"),
    (2209, "menu_gangasagar", "Temple Darshan"),
    (2210, "menu_gangasagar", "Spiritual Guide"),
    (2211, "menu_gangasagar", "What it's history"),
    (2212, "menu_gangasagar", "📍 View History"),
    (2213, "menu_gangasagar", "📍 View Temples"),
]


async def main(directory, transcript):
    import torch
    torch.set_num_threads(2)
    import numpy as np
    import faiss
    from sentence_transformers import SentenceTransformer
    from backend.services import menu_hierarchy as menu
    from shared.tenancy.defaults import get_vertical_defaults
    from shared.tenancy.schemas import TenantProfile
    with patch("sentence_transformers.CrossEncoder"):
        from kb.services import brain, rag
        from backend.services import unified_retrieval as retrieval
    from kb.services.document_grounding import names_topic

    layer = get_vertical_defaults("spiritual")
    profile = TenantProfile.model_validate({**layer, "tenant_id": "spiritual", "vertical": "spiritual"})
    menu._profile = lambda *a: profile
    brain.API_PROVIDER = "ollama"
    brain.OLLAMA_API_URL = "http://127.0.0.1:11434/api/chat"
    brain.OLLAMA_MODEL = "qwen2.5:1.5b"
    brain.GROQ_API_KEY = brain.MISTRAL_API_KEY = brain.QWEN_API_KEY = ""
    brain._get_tenant_profile = lambda *a: None
    brain.get_personality = brain.get_guardrails = lambda: ""
    brain.get_contact_details = brain.get_escalation_rules = lambda: {}
    brain.get_brand_name = lambda *a, **kw: "Divine Guide"
    brain._tenant_contact_details = lambda *a: {}
    retrieval._profile_context = lambda *a: ""
    retrieval.search_faq_index = AsyncMock(return_value=retrieval.RetrievalResult(
        source="faq", chunks=[], best_score=0,
    ))

    import kb.database
    kb.database.search_source_chunks = lambda *a: []
    rows = []
    for pdf in sorted(directory.glob("*.pdf")):
        for chunk in rag._chunk_document(rag.extract_text_from_file(str(pdf))):
            rows.append((pdf.name, chunk))
    assert len({p for p, _ in rows}) == 7
    print(f"Indexing {len(rows)} labelled passages.", file=sys.stderr, flush=True)
    from faq import service
    model = service.embedding_model
    vectors = model.encode([s for _, s in rows], normalize_embeddings=True, batch_size=8)
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    catalog = {"entities": {}, "token_entities": {}, "doc_entities": {}}
    retrieval._query_entities = lambda *a: (set(), catalog)

    async def search(query, k, tenant_id, **kwargs):
        assert tenant_id == "spiritual"
        vector = model.encode([query], normalize_embeddings=True)
        scores, indexes = index.search(np.asarray(vector), k)
        docs = [{"text": rows[i][1], "metadata": {"source_file": rows[i][0], "doc_id": int(i)},
                 "score": float(score)} for i, score in zip(indexes[0], scores[0]) if i >= 0]
        return retrieval.RetrievalResult(source="kb", chunks=docs, best_score=float(scores[0][0]))
    retrieval.search_kb_index = search

    original = transcript.read_text(encoding="utf-8-sig")
    import re
    for match in re.finditer(r'\{\s*"id"\s*:', original):
        row, _ = json.JSONDecoder().raw_decode(original[match.start():])
        if row.get("role") == "user":
            expected = next((q for n, _, q in CASES if n == row.get("turn_id")), None)
            if expected:
                assert expected == row["text"].strip()

    for turn, active, question in CASES:
        with patch.object(menu, "get_active_submenu", return_value=active):
            topic = menu.resolve_document_topic("fixture", "spiritual", question)
        assert topic, (turn, active, question)
        query = question if names_topic(question, topic) else f"{topic} — {question}"
        print(f"Replaying {turn}: {topic}", file=sys.stderr, flush=True)
        evidence, meta = await retrieval.build_grounded_context(query, "spiritual", required_topic=topic)
        answer = await brain.generate_ollama_dynamic_response(
            brain._build_system_prompt(), query, evidence, original_query=question, required_topic=topic,
        )
        print(json.dumps({"turn": turn, "question": question, "topic": topic, "answer": answer["answer"],
                          "sources": meta.get("source_hits"), "evidence": evidence}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf_directory", type=Path)
    parser.add_argument("transcript", type=Path)
    args = parser.parse_args()
    faulthandler.dump_traceback_later(75, repeat=True)
    asyncio.run(main(args.pdf_directory, args.transcript))
