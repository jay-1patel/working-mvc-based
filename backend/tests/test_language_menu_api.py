import unittest
from unittest.mock import MagicMock, patch

from routes import language_menu as mod


class LanguageMenuApiHelpersTests(unittest.TestCase):
    def test_status_payload_shape(self):
        profile = MagicMock()
        profile.feature_on.return_value = True
        profile.menu.visible_buttons.return_value = [
            MagicMock(id="lang_en"),
            MagicMock(id="menu_melas"),
        ]
        with (
            patch.object(mod.tenancy_loader, "get_tenant_profile", return_value=profile),
            patch.object(mod.tenancy_store, "get_draft", return_value={"features": {"language_menu": True}}),
        ):
            payload = mod._status_payload("spiritual")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["feature"], "language_menu")
        self.assertEqual(payload["supported_languages"], ["en", "hi", "bn"])
        self.assertIn("lang_en", payload["menu_button_ids"])
        self.assertTrue(payload["live_enabled"])
        self.assertTrue(payload["draft_enabled"])
        self.assertEqual(payload["visible_language_buttons"], ["lang_en"])

    def test_apply_sets_draft_without_publish(self):
        profile = MagicMock()
        profile.feature_on.return_value = False
        profile.menu.visible_buttons.return_value = []
        with (
            patch.object(mod.tenancy_store, "get_tenant", return_value={"id": "spiritual", "vertical": "generic"}),
            patch.object(mod.tenancy_store, "get_draft", return_value={}),
            patch.object(mod.tenancy_store, "save_draft") as save_draft,
            patch.object(mod.tenancy_loader, "clamp_profile_features"),
            patch.object(mod.tenancy_loader, "get_tenant_profile", return_value=profile),
            patch.object(mod, "record_admin_audit_event"),
        ):
            result = mod._apply_language_menu(
                "spiritual",
                enabled=True,
                publish=False,
                principal={"type": "admin", "username": "tester"},
            )
        self.assertTrue(result["draft_saved"])
        self.assertTrue(result["enabled"])
        self.assertFalse(result["published"])
        save_draft.assert_called_once()
        saved = save_draft.call_args.args[1]
        self.assertTrue(saved["features"]["language_menu"])


if __name__ == "__main__":
    unittest.main()
