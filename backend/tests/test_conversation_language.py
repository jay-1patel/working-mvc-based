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

    def test_parse_change_language_indic_titles(self):
        """Send2 HI/BN Change Language taps must not lose matras in _norm."""
        self.assertEqual(lang.parse_language_choice("भाषा बदलें"), "change")
        self.assertEqual(lang.parse_language_choice("ভাষা বদলান"), "change")
        self.assertEqual(lang.parse_language_choice("Change Language"), "change")
        self.assertEqual(
            lang.parse_language_choice("Change Language — Switch EN/HI/BN"),
            "change",
        )
        self.assertEqual(lang._norm("भाषा बदलें"), "भाषा बदलें")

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

    def test_localize_interactive_buttons_uses_preferred_lang(self):
        with patch.object(lang, "get_preferred_lang", return_value="hi"):
            out = lang.localize_interactive_buttons(
                "wa-1",
                [
                    {"id": "menu_yatras", "title": "Yatras"},
                    {"id": "menu_temples", "title": "Temples"},
                    {"id": "menu_change_language", "title": "Change Language"},
                ],
                tenant_id="spiritual",
            )
        titles = [b["title"] for b in out]
        self.assertEqual(titles, ["यात्राएँ", "मंदिर", "भाषा बदलें"])

    def test_localize_list_sections_uses_preferred_lang(self):
        with patch.object(lang, "get_preferred_lang", return_value="hi"):
            out = lang.localize_list_sections(
                "wa-1",
                [{
                    "title": "Options",
                    "rows": [
                        {"id": "menu_melas", "title": "Melas"},
                        {"id": "menu_yatras", "title": "Yatras"},
                    ],
                }],
                tenant_id="spiritual",
            )
        self.assertEqual(out[0]["title"], "विकल्प")
        self.assertEqual(
            [r["title"] for r in out[0]["rows"]],
            ["मेले", "यात्राएँ"],
        )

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

    def test_exact_language_title_sets_when_awaiting_send2(self):
        """Send2 list taps arrive as title text (Hindi), not lang_hi."""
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
                "bots.customer_b2c.workflows._send_main_menu", return_value={"status": "menu_sent"}
            ):
                out = await lang.handle_language_action(
                    "wa-1", "Hindi", tenant_id="spiritual", pressed_id="",
                )
                self.assertTrue(out and out.get("handled"))
                self.assertEqual(out.get("lang"), "hi")
                set_lang.assert_called_once()

        import asyncio
        asyncio.run(_run())

    def test_free_text_hindi_sentence_does_not_set_language(self):
        async def _run():
            with patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
                lang, "get_preferred_lang", return_value=None
            ):
                out = await lang.handle_language_action(
                    "wa-1", "Hindi temples near Ganga", tenant_id="spiritual", pressed_id="",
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

    def test_hi_opens_language_list_not_buttons(self):
        """Greeting with language_menu on must be a list (EN/HI/BN), not reply buttons."""
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from bots.customer_b2c import menus

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        with patch(
            "shared.tenancy.resolver.resolve_effective_tenant_id",
            return_value="spiritual",
        ), patch(
            "shared.tenancy.loader.get_tenant_profile", return_value=profile,
        ), patch.object(lang, "tenant_has_language_menu", return_value=True), patch.object(
            lang, "get_preferred_lang", return_value=None,
        ):
            # menus.py may import conversation_language as services.* or backend.*
            with patch(
                "services.conversation_language.tenant_has_language_menu",
                return_value=True,
            ), patch(
                "services.conversation_language.get_preferred_lang",
                return_value=None,
            ):
                payload = menus.get_main_menu("919999999991", tenant_id="spiritual")

        self.assertEqual(payload.get("type"), "list")
        rows = [
            r.get("id")
            for s in (payload.get("sections") or [])
            for r in (s.get("rows") or [])
        ]
        self.assertEqual(rows, ["lang_en", "lang_hi", "lang_bn"])
        self.assertEqual(payload.get("button_text"), "Languages")

    def test_after_language_choice_content_menu_continues(self):
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from bots.customer_b2c import menus

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        with patch(
            "shared.tenancy.resolver.resolve_effective_tenant_id",
            return_value="spiritual",
        ), patch(
            "shared.tenancy.loader.get_tenant_profile", return_value=profile,
        ), patch(
            "services.conversation_language.tenant_has_language_menu",
            return_value=True,
        ), patch(
            "services.conversation_language.get_preferred_lang",
            return_value="hi",
        ):
            payload = menus.get_main_menu("919999999991", tenant_id="spiritual")

        self.assertEqual(payload.get("type"), "list")
        rows = [
            r.get("id")
            for s in (payload.get("sections") or [])
            for r in (s.get("rows") or [])
        ]
        titles = [
            r.get("title")
            for s in (payload.get("sections") or [])
            for r in (s.get("rows") or [])
        ]
        self.assertIn("menu_melas", rows)
        self.assertIn("menu_change_language", rows)
        self.assertNotIn("lang_en", rows)
        # Same numbered-list flow as English, with HI titles/body (not LLM prose).
        self.assertIn("मेले", titles)
        self.assertIn("नमस्ते", payload.get("body") or "")
        self.assertEqual(payload.get("button_text"), lang.ui("show_options", "hi"))

    def test_send_list_menu_does_not_llm_translate_header(self):
        """Brand header must stay intact for HI — LLM used to turn it into junk bullets."""
        import asyncio
        from unittest.mock import AsyncMock
        from services import whatsapp_sender as sender

        async def _run():
            with patch.object(
                sender, "_localize_text", new=AsyncMock(side_effect=AssertionError("no LLM"))
            ) as llm, patch.object(
                sender, "_localize_sections", side_effect=lambda wa, secs, tenant_id=None: secs
            ), patch.object(sender, "_live_sender", return_value=None), patch.object(
                sender, "_localize_menu_chrome", side_effect=lambda wa, text, tenant_id=None: text
            ):
                ok = await sender.send_list_menu(
                    "919999999991",
                    header="DIVINE ASSISTANT",
                    body=lang.ui("choose_path", "hi"),
                    button_text="Show Options",
                    sections=[{
                        "title": "Options",
                        "rows": [
                            {"id": "menu_melas", "title": "मेले", "description": ""},
                            {"id": "menu_yatras", "title": "यात्राएँ", "description": ""},
                        ],
                    }],
                    tenant_id="spiritual",
                )
                self.assertTrue(ok)
                llm.assert_not_called()

        asyncio.run(_run())

if __name__ == "__main__":
    unittest.main()
