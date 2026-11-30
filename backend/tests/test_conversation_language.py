import unittest
from unittest.mock import patch

from backend.services import conversation_language as lang


class ConversationLanguageTests(unittest.TestCase):
    def test_parse_language_choice(self):
        self.assertEqual(lang.parse_language_choice("lang_en"), "en")
        self.assertEqual(lang.parse_language_choice("lang_hi"), "hi")
        self.assertEqual(lang.parse_language_choice("lang_bn"), "bn")
        self.assertEqual(lang.parse_language_choice("Hindi"), "hi")
        self.assertEqual(lang.parse_language_choice("Bengali"), "bn")
        self.assertEqual(lang.parse_language_choice("menu_change_language"), "change")
        self.assertIsNone(lang.parse_language_choice("Melas"))

    def test_split_menu_buttons(self):
        class B:
            def __init__(self, bid):
                self.id = bid

        lang_btns, content = lang.split_menu_buttons([
            B("lang_en"), B("menu_melas"), B("menu_change_language"), B("menu_temples"),
        ])
        self.assertEqual([b.id for b in lang_btns], ["lang_en"])
        self.assertEqual(
            [b.id for b in content],
            ["menu_melas", "menu_change_language", "menu_temples"],
        )

    def test_localized_menu_title(self):
        self.assertEqual(lang.localized_menu_title("menu_melas", "hi"), "मेले")
        self.assertEqual(lang.localized_menu_title("menu_temples", "bn"), "মন্দির")
        self.assertEqual(lang.localized_menu_title("menu_yatras", "en"), "Yatras")

    def test_get_preferred_lang_none_until_set(self):
        with patch.object(lang, "_state", return_value={"lang": "en", "context_json": {}}):
            self.assertIsNone(lang.get_preferred_lang("wa-1", "spiritual"))
        with patch.object(
            lang,
            "_state",
            return_value={"lang": "hi", "context_json": {"preferred_lang": "hi", "preferred_lang_set": True}},
        ):
            self.assertEqual(lang.get_preferred_lang("wa-1", "spiritual"), "hi")

    def test_effective_reply_lang_defaults_to_english(self):
        with patch.object(lang, "_state", return_value={"lang": "en", "context_json": {}}):
            self.assertEqual(lang.effective_reply_lang("wa-1", "spiritual"), "en")
        with patch.object(
            lang,
            "_state",
            return_value={"lang": "hi", "context_json": {"preferred_lang": "hi", "preferred_lang_set": True}},
        ):
            self.assertEqual(lang.effective_reply_lang("wa-1", "spiritual"), "hi")

    def test_handle_language_action_ignores_free_text_after_preference(self):
        async def _run():
            with patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
                lang, "get_preferred_lang", return_value="hi"
            ):
                # Asking in English/Hindi must NOT flip language once already set.
                out = await lang.handle_language_action(
                    "wa-1", "Hindi temples near Ganga", tenant_id="spiritual", pressed_id="",
                )
                self.assertIsNone(out)

        import asyncio
        asyncio.run(_run())

    def test_handle_language_action_accepts_menu_button(self):
        async def _run():
            menu_text = (
                "What would you like help with?\n\n"
                "*Options*\n1. Melas\n2. Yatras\n\nReply with a number (*1*-*2*)"
            )
            with patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
                lang, "get_preferred_lang", return_value=None
            ), patch.object(lang, "set_preferred_lang", return_value=True) as set_lang, patch.object(
                lang, "_main_menu_stored_text", return_value=menu_text
            ), patch(
                "services.whatsapp_sender.send_text_message", return_value=True
            ), patch(
                "backend.services.conversation_language._send_language_menu", return_value=None
            ), patch(
                "bots.customer_b2c.workflows._send_main_menu", return_value={"status": "menu_sent"}
            ):
                out = await lang.handle_language_action(
                    "wa-1", "Hindi", tenant_id="spiritual", pressed_id="lang_hi",
                )
                self.assertTrue(out and out.get("handled"))
                self.assertEqual(out.get("lang"), "hi")
                sent = out.get("sent_text") or ""
                parts = out.get("sent_messages") or []
                self.assertIn("Hindi", sent)
                self.assertIn("Melas", sent)
                self.assertEqual(len(parts), 2)
                self.assertIn("Hindi", parts[0])
                self.assertIn("Melas", parts[1])
                set_lang.assert_called_once()

        import asyncio
        asyncio.run(_run())

    def test_free_text_hindi_does_not_set_language_without_menu_tap(self):
        async def _run():
            with patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
                lang, "get_preferred_lang", return_value=None
            ):
                out = await lang.handle_language_action(
                    "wa-1", "Hindi", tenant_id="spiritual", pressed_id="",
                )
                self.assertIsNone(out)

        import asyncio
        asyncio.run(_run())


    def test_query_needs_english_search_script(self):
        self.assertTrue(lang.query_needs_english_search("आरती का समय क्या है"))
        self.assertTrue(lang.query_needs_english_search("আরতির সময় কখন"))
        self.assertFalse(lang.query_needs_english_search("What are arti timings"))
        self.assertFalse(lang.query_needs_english_search("Melas"))

    def test_translate_query_for_search_skips_english(self):
        async def _run():
            out = await lang.translate_query_for_search("Temple Darshan timings")
            self.assertEqual(out, "Temple Darshan timings")
        import asyncio
        asyncio.run(_run())

    def test_translate_query_for_search_translates_hindi(self):
        async def _run():
            with patch.object(lang, "translate_to_english", return_value="What is the arti time") as tr:
                out = await lang.translate_query_for_search("आरती का समय क्या है", wa_id="wa-1")
                self.assertEqual(out, "What is the arti time")
                tr.assert_awaited()
        import asyncio
        asyncio.run(_run())




    def test_language_first_topic_titles(self):
        self.assertEqual(lang.localized_menu_title("menu_melas", "hi"), "मेले")
        self.assertEqual(lang.localized_menu_title("menu_gangasagar", "hi"), "गंगासागर मेला")
        self.assertEqual(lang.localized_menu_title("menu_gangasagar_darshan", "hi"), "मंदिर दर्शन")
        self.assertEqual(lang.localized_menu_title("menu_kumbh_arti", "bn")[:4], "মন্দ")

    def test_prompt_language_if_needed_skips_when_set(self):
        async def _run():
            with patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
                lang, "get_preferred_lang", return_value="en"
            ):
                out = await lang.prompt_language_if_needed("wa-1", tenant_id="spiritual")
                self.assertIsNone(out)
        import asyncio
        asyncio.run(_run())

if __name__ == "__main__":
    unittest.main()
