"""Preferred language must survive B2C handlers that return empty context."""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for path in (BACKEND_DIR, PROJECT_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from services import orchestrator as orch  # noqa: E402


class OrchestratorLangPersistTests(unittest.TestCase):
    def test_merge_pilgrim_context_restores_hindi_after_empty_handler_context(self):
        with patch.object(
            orch,
            "get_user_state",
            return_value={
                "lang": "hi",
                "context_json": {
                    "preferred_lang": "hi",
                    "preferred_lang_set": True,
                    "active_submenu_id": "menu_starters",
                    "submenu_stack": ["home"],
                },
            },
        ):
            merged = orch._merge_pilgrim_context("wa1", "tenant_a", {})
        self.assertEqual(merged.get("preferred_lang"), "hi")
        self.assertTrue(merged.get("preferred_lang_set"))
        self.assertEqual(merged.get("active_submenu_id"), "menu_starters")
        self.assertEqual(merged.get("submenu_stack"), ["home"])

    def test_merge_does_not_overwrite_explicit_handler_lang(self):
        with patch.object(
            orch,
            "get_user_state",
            return_value={
                "lang": "hi",
                "context_json": {"preferred_lang": "hi", "preferred_lang_set": True},
            },
        ):
            merged = orch._merge_pilgrim_context(
                "wa1",
                "tenant_a",
                {"preferred_lang": "bn", "preferred_lang_set": True},
            )
        self.assertEqual(merged.get("preferred_lang"), "bn")

    def test_lang_column_follows_preferred_not_hardcoded_en(self):
        self.assertEqual(
            orch._lang_column_for_context({"preferred_lang": "hi"}),
            "hi",
        )
        self.assertEqual(
            orch._lang_column_for_context({}, fallback="bn"),
            "bn",
        )
        self.assertEqual(orch._lang_column_for_context({}), "en")

    def test_keep_pilgrim_prefers_context_lang_over_stale_en_column(self):
        with patch.object(
            orch,
            "get_user_state",
            return_value={
                "lang": "en",  # stale forced English
                "context_json": {
                    "preferred_lang": "hi",
                    "preferred_lang_set": True,
                },
            },
        ):
            keep_ctx, keep_lang = orch._keep_pilgrim_context("wa1", "tenant_a")
        self.assertEqual(keep_ctx.get("preferred_lang"), "hi")
        self.assertEqual(keep_lang, "hi")


if __name__ == "__main__":
    unittest.main()
