import unittest

from shared.tenancy.defaults import (
    LANGUAGE_MENU_BUTTONS,
    ensure_language_menu,
    get_vertical_defaults,
    list_verticals,
)
from shared.tenancy.loader import effective_features
from shared.tenancy.schemas import Features


class LanguageMenuDefaultsTests(unittest.TestCase):
    def test_every_vertical_default_includes_language_buttons(self):
        needed = {b["id"] for b in LANGUAGE_MENU_BUTTONS}
        for vertical in list_verticals():
            with self.subTest(vertical=vertical):
                layer = get_vertical_defaults(vertical)
                ids = {
                    str(b.get("id") or "")
                    for b in (layer.get("menu") or {}).get("buttons") or []
                    if isinstance(b, dict)
                }
                self.assertTrue(needed <= ids, f"{vertical} missing {needed - ids}")
                for bid in needed:
                    btn = next(
                        b for b in layer["menu"]["buttons"]
                        if isinstance(b, dict) and b.get("id") == bid
                    )
                    self.assertEqual(btn.get("requires_feature"), "language_menu")

    def test_language_menu_feature_defaults_off_and_is_opt_in(self):
        self.assertFalse(Features().language_menu)
        off = effective_features({}, "generic")
        self.assertFalse(off.get("language_menu", False))
        on = effective_features({"language_menu": True, "faq": True}, "generic")
        self.assertTrue(on.get("language_menu"))
        # Other flags still need vertical entitlement
        bank = effective_features({"language_menu": True, "cart": True}, "banking")
        self.assertTrue(bank.get("language_menu"))
        self.assertFalse(bank.get("cart", False))

    def test_ensure_language_menu_is_idempotent(self):
        layer = {"menu": {"buttons": [{"id": "menu_faq", "title": "FAQs", "sort_order": 0}]}}
        ensure_language_menu(layer)
        ensure_language_menu(layer)
        ids = [b["id"] for b in layer["menu"]["buttons"]]
        self.assertEqual(ids.count("lang_en"), 1)
        self.assertEqual(ids.count("menu_change_language"), 1)
        self.assertIn("menu_faq", ids)
        self.assertFalse(layer["features"]["language_menu"])


if __name__ == "__main__":
    unittest.main()
