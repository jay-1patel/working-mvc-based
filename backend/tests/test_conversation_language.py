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


if __name__ == "__main__":
    unittest.main()
