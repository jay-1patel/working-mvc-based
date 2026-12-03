import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for _path in (BACKEND_DIR, PROJECT_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from faq import service as faq_service
from services import unified_retrieval
from backend import extract as document_extract


class ChatContextCompletenessTests(unittest.TestCase):
    def test_both_chat_prompts_keep_document_facts_from_all_positions_and_tables(self):
        context = (
            "DOCUMENT_START_FACT: Founded in 1892.\n"
            + ("Opening information from page one. " * 55)
            + "\nDOCUMENT_MIDDLE_FACT: The archive is closed on Mondays.\n"
            + ("Additional extracted page text. " * 60)
            + "\nPAGE_7_FACT: The west entrance is open from 6:00 AM to 9:00 PM.\n"
            + "TABLE_ROW_FACT: Counter 4 | Telephone: 555-0104 | Opens: 8:30 AM.\n"
            + ("More extracted information from later pages. " * 55)
            + "\nDOCUMENT_END_FACT: Last admission is at 8:15 PM."
        )
        self.assertGreater(len(context), 4000)
        expected_facts = (
            "DOCUMENT_START_FACT",
            "DOCUMENT_MIDDLE_FACT",
            "PAGE_7_FACT",
            "TABLE_ROW_FACT",
            "DOCUMENT_END_FACT",
            "6:00 AM to 9:00 PM",
            "555-0104",
        )

        with (
            patch.object(
                faq_service,
                "_get_ordered_providers",
                return_value=[("test", "https://example.test", "model", "key", "openai")],
            ),
            patch.object(
                faq_service,
                "_call_llm_provider",
                new=AsyncMock(return_value="The temple is open from 6:00 AM to 9:00 PM."),
            ) as provider,
        ):
            asyncio.run(
                faq_service._generate_direct_llm_answer(
                    "Use the supplied tenant facts.", "What are the temple hours?", context
                )
            )
        direct_prompt = provider.await_args.args[5]
        for fact in expected_facts:
            self.assertIn(fact, direct_prompt)

        with (
            patch.object(
                faq_service,
                "_get_ordered_providers",
                return_value=[("test", "https://example.test", "model", "key", "openai")],
            ),
            patch.object(faq_service, "registry_prompt_text", return_value=""),
            patch.object(faq_service, "suggest_actions", return_value=[]),
            patch.object(
                faq_service,
                "_call_llm_provider",
                new=AsyncMock(
                    return_value='{"answer":"The temple is open from 6:00 AM to 9:00 PM.","next_actions":[]}'
                ),
            ) as provider,
        ):
            asyncio.run(
                faq_service._generate_ollama_dynamic_response(
                    "Use the supplied tenant facts.", "What are the temple hours?", context
                )
            )
        dynamic_prompt = provider.await_args.args[5]
        for fact in expected_facts:
            self.assertIn(fact, dynamic_prompt)

    def test_context_budget_drops_whole_chunks_and_keeps_fitting_chunks(self):
        faq_result = unified_retrieval.RetrievalResult(
            source="faq",
            chunks=[
                {
                    "text": "HIGH_RANKED_COMPLETE_FACT " + ("h" * 400),
                    "metadata": {"source_file": "large.pdf"},
                    "score": 0.95,
                },
                {
                    "text": "LOW_RANKED_FACT_TO_DROP " + ("l" * 1800),
                    "metadata": {"source_file": "small.pdf"},
                    "score": 0.30,
                },
            ],
            best_score=0.95,
        )
        empty_kb = unified_retrieval.RetrievalResult(source="kb", chunks=[], best_score=0.0)
        with (
            patch.object(unified_retrieval, "search_faq_index", new=AsyncMock(return_value=faq_result)),
            patch.object(unified_retrieval, "search_kb_index", new=AsyncMock(return_value=empty_kb)),
            patch.object(unified_retrieval, "_profile_context", return_value=""),
            patch.object(unified_retrieval, "MAX_GROUNDED_CONTEXT_CHARS", 10000),
            patch.object(unified_retrieval, "OLLAMA_NUM_CTX", 600),
            patch.object(unified_retrieval, "OLLAMA_NUM_PREDICT", 100),
            patch.object(unified_retrieval, "FAQ_PROMPT_TOKEN_RESERVE", 100),
            self.assertLogs("unified_retrieval", level="WARNING") as logs,
        ):
            context, metadata = asyncio.run(
                unified_retrieval.build_grounded_context("test query", "test-tenant", k=1)
            )

        self.assertIn("HIGH_RANKED_COMPLETE_FACT", context)
        self.assertNotIn("LOW_RANKED_FACT_TO_DROP", context)
        self.assertEqual(metadata["dropped_context_chunks"], 1)
        self.assertTrue(any("GROUNDED_CONTEXT_BUDGET_DROPPED" in line for line in logs.output))

    def test_fake_multipage_pdf_is_stored_retrieved_and_sent_intact_to_both_prompts(self):
        pages = [
            SimpleNamespace(
                get_text=lambda mode: "START_FACT: Hall founded in 1892.",
                get_images=lambda full: [],
            ),
            SimpleNamespace(
                get_text=lambda mode: (
                    "MIDDLE_FACT: Procession starts at 5:45 AM.\n"
                    "1. Carry permit A-17.\n2. Use entrance B."
                ),
                get_images=lambda full: [],
            ),
            SimpleNamespace(
                get_text=lambda mode: (
                    "END_FACT: Address 17 River Road.\n"
                    "Footnote fact: Last entry is 6:10 PM."
                ),
                get_images=lambda full: [],
            ),
        ]
        class FakePDF:
            def __iter__(self):
                return iter(pages)

            def close(self):
                pass

        fake_doc = FakePDF()
        table_rows = [
            ["COUNTER", "PHONE", "PRICE"],
            ["Table fact", "+91 98765 43210", "Rs 250"],
        ]
        with (
            patch.object(document_extract.fitz, "open", return_value=fake_doc),
            patch.object(
                document_extract,
                "extract_tables_pdf",
                return_value=[{"page": 2, "table_index": 1, "data": table_rows}],
            ),
            patch.object(document_extract, "_extract_page_images", return_value=[]),
        ):
            extracted = document_extract.extract_pdf("hall.pdf")

        with tempfile.TemporaryDirectory() as output_dir:
            with (
                patch.object(document_extract, "EXTRACTED_DIR", output_dir),
                patch.object(document_extract, "process_file", return_value=extracted),
                patch.object(document_extract, "init_db"),
                patch.object(document_extract, "save_chunks") as save_chunks,
            ):
                result = document_extract.process_uploaded_file("hall.pdf", save_to_db=True)

        self.assertTrue(result["success"])
        stored_chunks = save_chunks.call_args.args[0]
        self.assertEqual(
            "\n".join(chunk["content"] for chunk in stored_chunks),
            "\n".join([
                extracted["pages"][0]["text"],
                extracted["pages"][1]["text"],
                " | ".join(table_rows[0]) + "\n" + " | ".join(table_rows[1]),
                extracted["pages"][2]["text"],
            ]),
        )

        retrieval_result = unified_retrieval.RetrievalResult(
            source="faq",
            chunks=[
                {
                    "text": chunk["content"],
                    "metadata": {
                        "source_file": chunk["source_file"],
                        "page_number": chunk["page_number"],
                        "tenant_id": "test-tenant",
                    },
                    "score": 0.95,
                }
                for chunk in stored_chunks
            ],
            best_score=0.95,
        )
        empty_kb = unified_retrieval.RetrievalResult(source="kb", chunks=[], best_score=0.0)
        with (
            patch.object(
                unified_retrieval,
                "search_faq_index",
                new=AsyncMock(return_value=retrieval_result),
            ) as faq_search,
            patch.object(
                unified_retrieval,
                "search_kb_index",
                new=AsyncMock(return_value=empty_kb),
            ) as kb_search,
            patch.object(unified_retrieval, "_profile_context", return_value=""),
        ):
            context, metadata = asyncio.run(
                unified_retrieval.build_grounded_context(
                    "Give me full details of the hall, including timings and contact number.",
                    "test-tenant",
                )
            )
        faq_search.assert_awaited_once()
        kb_search.assert_awaited_once()
        self.assertTrue(faq_search.await_args.kwargs["include_full_documents"])
        self.assertTrue(kb_search.await_args.kwargs["include_full_documents"])
        self.assertTrue(metadata["evidence"])

        expected = (
            "START_FACT", "MIDDLE_FACT", "END_FACT", "Footnote fact",
            "Table fact", "A-17", "+91 98765 43210", "Rs 250",
            "5:45 AM", "6:10 PM", "17 River Road",
        )
        for generator in (
            lambda: faq_service._generate_direct_llm_answer(
                "Use only the supplied facts.", "Give me full details.", context
            ),
            lambda: faq_service._generate_ollama_dynamic_response(
                "Use only the supplied facts.", "Give me full details.", context
            ),
        ):
            with (
                patch.object(
                    faq_service,
                    "_get_ordered_providers",
                    return_value=[("test", "https://example.test", "model", "key", "openai")],
                ),
                patch.object(faq_service, "registry_prompt_text", return_value=""),
                patch.object(faq_service, "suggest_actions", return_value=[]),
                patch.object(
                    faq_service,
                    "_call_llm_provider",
                    new=AsyncMock(return_value='{"answer":"Complete facts supplied.","next_actions":[]}'),
                ) as provider,
            ):
                asyncio.run(generator())
            prompt = provider.await_args.args[5]
            for fact in expected:
                self.assertIn(fact, prompt)

    def test_tenant_filtered_full_faq_expansion_excludes_other_tenants(self):
        fake_index = SimpleNamespace(
            is_built=True,
            search=lambda query, k, tenant_id: [
                ("A relevant hit", {"source_file": "hall.pdf", "tenant_id": "tenant-a"}, 0.9)
            ],
            chunks=["TENANT_A_FACT", "TENANT_B_SECRET"],
            metadata=[
                {"source_file": "hall.pdf", "tenant_id": "tenant-a"},
                {"source_file": "hall.pdf", "tenant_id": "tenant-b"},
            ],
        )
        with (
            patch.object(faq_service, "faq_index", fake_index),
            patch.object(
                faq_service,
                "_tenant_matches",
                side_effect=lambda chunk_tenant, requested: chunk_tenant == requested,
            ),
        ):
            result = asyncio.run(
                unified_retrieval.search_faq_index(
                    "all details", tenant_id="tenant-a", include_full_documents=True
                )
            )

        self.assertIn("TENANT_A_FACT", [chunk["text"] for chunk in result.chunks])
        self.assertNotIn("TENANT_B_SECRET", [chunk["text"] for chunk in result.chunks])

    def test_scanned_page_without_tesseract_logs_file_and_page(self):
        with (
            patch.object(document_extract, "TESSERACT_CMD", ""),
            self.assertLogs("extract", level="WARNING") as logs,
        ):
            text = document_extract.ocr_page(SimpleNamespace(), "scanned_hall.pdf", 7)

        self.assertEqual(text, "")
        self.assertIn("scanned_hall.pdf", "\n".join(logs.output))
        self.assertIn("page=7", "\n".join(logs.output))

    def test_answer_postcheck_appends_omitted_requested_timing(self):
        with self.assertLogs("faq_bot", level="WARNING") as logs:
            answer = faq_service._preserve_requested_critical_facts(
                "The hall is open daily.",
                "Visiting hours: 6:00 AM to 8:30 PM. Contact: +91 98765 43210. Ticket price Rs 250.",
                "What are the visiting hours, contact number, and ticket price?",
            )

        self.assertIn("6:00 AM", answer)
        self.assertIn("8:30 PM", answer)
        self.assertIn("+91 98765 43210", answer)
        self.assertIn("Rs 250", answer)
        self.assertTrue(any("ANSWER_CRITICAL_FACTS_OMITTED" in line for line in logs.output))

    def test_listing_budget_refuses_to_send_partial_catalogue(self):
        with (
            patch.dict(os.environ, {"FAQ_CONTEXT_MAX_CHARS": "16"}),
            self.assertLogs("faq_bot", level="WARNING") as logs,
        ):
            context = faq_service._fit_listing_context(
                "PRODUCT_ONE\nPRODUCT_TWO\nPRODUCT_THREE", "show every product"
            )

        self.assertEqual(context, "")
        self.assertTrue(any("full_listing_not_sent=true" in line for line in logs.output))

    def test_chunk_overlap_reconstruction_preserves_every_paragraph_in_order(self):
        source_paragraphs = [
            f"PARAGRAPH_{index:02d}: distinctive fact number {index}."
            for index in range(1, 21)
        ]
        source = "\n\n".join(source_paragraphs)
        chunks = document_extract.split_text(source, chunk_size=100, overlap=50)

        reconstructed_paragraphs = []
        for chunk in chunks:
            chunk_paragraphs = chunk.split("\n\n")
            if reconstructed_paragraphs and chunk_paragraphs[0] == reconstructed_paragraphs[-1]:
                chunk_paragraphs = chunk_paragraphs[1:]
            reconstructed_paragraphs.extend(chunk_paragraphs)

        self.assertGreater(len(chunks), 1)
        self.assertEqual(reconstructed_paragraphs, source_paragraphs)

    def test_article_index_keeps_short_and_later_document_paragraphs(self):
        from services.pdf_intake import _extract_articles

        paragraphs = [f"Page {page} extracted fact." for page in range(1, 16)]
        article = _extract_articles("\n\n".join(paragraphs))[0]["markdown_content"]
        for paragraph in paragraphs:
            self.assertIn(paragraph, article)
