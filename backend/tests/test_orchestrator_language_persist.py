"""Language must survive B2C handlers that return context: {}."""
import unittest
from unittest.mock import patch

from backend.services import orchestrator as orch


class OrchestratorLanguagePersistTests(unittest.TestCase):
    def test_empty_context_keeps_hindi(self):
        with patch.object(
            orch,
            "_keep_pilgrim_context",
            return_value=(
                {"preferred_lang": "hi", "preferred_lang_set": True},
                "hi",
            ),
        ):
            ctx, lang = orch._preserve_language_on_save("wa-1", "spiritual", {})
        self.assertEqual(ctx.get("preferred_lang"), "hi")
        self.assertTrue(ctx.get("preferred_lang_set"))
        self.assertEqual(lang, "hi")

    def test_empty_context_keeps_bengali(self):
        with patch.object(
            orch,
            "_keep_pilgrim_context",
            return_value=(
                {"preferred_lang": "bn", "preferred_lang_set": True},
                "bn",
            ),
        ):
            ctx, lang = orch._preserve_language_on_save("wa-1", "spiritual", {})
        self.assertEqual(lang, "bn")
        self.assertEqual(ctx.get("preferred_lang"), "bn")

    def test_explicit_clear_is_not_restored(self):
        """Change Language clears preference; do not resurrect from DB snapshot."""
        with patch.object(
            orch,
            "_keep_pilgrim_context",
            return_value=(
                {"preferred_lang": "hi", "preferred_lang_set": True},
                "hi",
            ),
        ):
            ctx, lang = orch._preserve_language_on_save(
                "wa-1",
                "spiritual",
                {"preferred_lang": "", "preferred_lang_set": False},
            )
        self.assertEqual(ctx.get("preferred_lang"), "")
        self.assertFalse(ctx.get("preferred_lang_set"))
        self.assertEqual(lang, "en")

    def test_handler_context_still_wins(self):
        with patch.object(
            orch,
            "_keep_pilgrim_context",
            return_value=(
                {"preferred_lang": "hi", "preferred_lang_set": True},
                "hi",
            ),
        ):
            ctx, lang = orch._preserve_language_on_save(
                "wa-1",
                "spiritual",
                {"preferred_lang": "bn", "preferred_lang_set": True, "foo": 1},
            )
        self.assertEqual(lang, "bn")
        self.assertEqual(ctx.get("foo"), 1)


if __name__ == "__main__":
    unittest.main()
