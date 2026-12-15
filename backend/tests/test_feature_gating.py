"""Feature gating: switching a capability off must remove it from the menu,
the intent list, and the runtime paths — not just hide a button in the editor.

Covers the bug where 'Talk to Human' and the contact_human intent stayed live
after a tenant disabled human handover in the registration wizard.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from mongo_test_support import MongomockSession

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import database
from shared.tenancy import store as tenancy_store
from shared.tenancy.gating import is_enabled
from shared.tenancy.loader import get_tenant_profile, validate_merged_profile


class FeatureGatingTests(unittest.TestCase):
    def setUp(self):
        self.mongo = MongomockSession().start()
        self.resolver_patch = patch(
            "shared.tenancy.resolver.resolve_default_tenant", return_value="default"
        )
        self.resolver_patch.start()
        database.init_db()
        # The profile cache is process-wide; without this the second test would
        # read the first test's cached (gate-test, v1) profile.
        from shared.tenancy import cache as tenancy_cache
        tenancy_cache.purge("gate-test")

        tenancy_store.ensure_tenant("gate-test", vertical="generic", display_name="Gate Test")
        tenancy_store.save_draft(
            "gate-test",
            {
                "display_name": "Gate Test",
                "features": {
                    "offerings": True,
                    "callback": True,
                    "complaints": True,
                    "handoff": False,
                    "faq": False,
                    "kb": False,
                    "human_handover": False,
                },
            },
        )

    def tearDown(self):
        self.mongo.stop()
        self.resolver_patch.stop()

    def _publish(self):
        draft = tenancy_store.get_draft("gate-test")
        profile = validate_merged_profile("gate-test", draft)
        version = tenancy_store.publish_version("gate-test", draft, published_by="test")
        return profile, version

    def test_disabled_features_leave_the_menu_and_intents(self):
        profile, version = self._publish()
        live = get_tenant_profile("gate-test")

        visible = {b.id for b in live.menu.visible_buttons(live.features)}
        self.assertNotIn("menu_offerings", visible)  # removed from generic defaults
        self.assertIn("menu_callback", visible)
        self.assertIn("menu_complaint", visible)
        # The features the operator switched off disappear from the menu.
        self.assertNotIn("menu_faq", visible)
        self.assertNotIn("menu_human", visible)

        # The human-handover intent is gone from the classifier's live set.
        active = live.active_intent_names()
        self.assertNotIn("contact_human", active)
        self.assertIn("callback_request", active)

        # And the runtime gate refuses instead of answering from a disabled
        # substrate.
        self.assertFalse(is_enabled("gate-test", "faq"))
        self.assertFalse(is_enabled("gate-test", "kb"))
        self.assertFalse(is_enabled("gate-test", "human_handover"))

    def test_menu_button_enabled_is_independent_of_feature_flags(self):
        # Explicit offerings row — generic defaults no longer ship menu_offerings.
        tenancy_store.save_draft(
            "gate-test",
            {
                "menu": {
                    "buttons": [
                        {
                            "id": "menu_offerings",
                            "title": "Offerings",
                            "enabled": True,
                            "requires_feature": "offerings",
                        }
                    ]
                }
            },
        )
        profile, _ = self._publish()
        live = get_tenant_profile("gate-test")
        self.assertTrue(next(b for b in live.menu.buttons if b.id == "menu_offerings").enabled)

        tenancy_store.save_draft("gate-test", {"menu": {"buttons": [{"id": "menu_offerings", "enabled": False}]}})
        self._publish()
        disabled = get_tenant_profile("gate-test")
        visible = {b.id for b in disabled.menu.visible_buttons(disabled.features)}
        self.assertNotIn("menu_offerings", visible)
        self.assertIn("menu_callback", visible)

        tenancy_store.save_draft("gate-test", {"menu": {"buttons": [{"id": "menu_offerings", "enabled": True}]}})
        self._publish()
        enabled = get_tenant_profile("gate-test")
        self.assertIn("menu_offerings", {b.id for b in enabled.menu.visible_buttons(enabled.features)})

    def test_enabled_handover_keeps_the_button_and_intent(self):
        tenancy_store.save_draft(
            "gate-test",
            {"features": {"human_handover": True, "faq": True, "kb": True}},
        )
        profile, version = self._publish()
        live = get_tenant_profile("gate-test")

        visible = {b.id for b in live.menu.visible_buttons(live.features)}
        self.assertIn("menu_human", visible)
        self.assertIn("menu_faq", visible)
        self.assertIn("contact_human", live.active_intent_names())
        self.assertTrue(is_enabled("gate-test", "human_handover"))

    def test_vertical_privilege_matrix(self):
        """Banking, Finance, and Tours & Travels have campaigns enabled, but orders/distributors blocked."""
        from shared.tenancy import cache as tenancy_cache

        # Earlier tests can cache a generic fallback for these file-backed
        # clients at version 0. Drop that cache so the client packs load.
        for tid in ("meridianbank", "northwindcapital", "wanderly"):
            tenancy_cache.purge(tid)
            tenancy_store.invalidate(tid)
        for tid in ("meridianbank", "northwindcapital", "wanderly"):
            self.assertTrue(is_enabled(tid, "campaigns"), f"{tid} must have campaigns enabled")
            self.assertFalse(is_enabled(tid, "orders"), f"{tid} must not have orders")
            self.assertFalse(is_enabled(tid, "distributors"), f"{tid} must not have distributors")

        # Ecommerce vertical defaults enable campaigns, orders, and distributors
        from shared.tenancy.defaults import get_vertical_defaults
        ecom = get_vertical_defaults("ecommerce").get("features") or {}
        self.assertTrue(ecom.get("campaigns"))
        self.assertTrue(ecom.get("orders"))
        self.assertTrue(ecom.get("distributors"))

        # Healthcare defaults still block campaigns, orders, and distributors
        self.assertFalse(is_enabled(None, "campaigns"))


if __name__ == "__main__":
    unittest.main()

