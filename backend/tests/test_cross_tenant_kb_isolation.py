"""Spiritual / non-shop tenants must not see TrooGood (ecommerce) products."""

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


class CrossTenantProductIsolationTests(unittest.TestCase):
    def tearDown(self):
        try:
            from db.core import set_request_tenant
            set_request_tenant(None)
        except Exception:
            pass

    def test_request_tenant_beats_default_for_list_products(self):
        """WhatsApp sets request tenant=spiritual; unscoped list must not use DEFAULT."""
        from db.core import set_request_tenant
        from db.products import _resolve_tenant

        set_request_tenant("spiritual")
        with patch(
            "shared.tenancy.resolver.active_test_tenant_id",
            return_value=None,
        ), patch(
            "shared.tenancy.resolver.resolve_default_tenant",
            return_value="trogod-ecommerce",
        ):
            self.assertEqual(_resolve_tenant(None), "spiritual")
            self.assertEqual(_resolve_tenant("spiritual"), "spiritual")

    def test_list_products_scoped_to_spiritual_excludes_chikki(self):
        from db.core import set_request_tenant
        from db import products as products_mod

        set_request_tenant("spiritual")
        trogod_row = {
            "id": 1,
            "name": "Millet Chikki",
            "tenant_id": "trogod-ecommerce",
            "is_active": 1,
            "category": "snacks",
            "short_description": "Peanut Chikki / Jaggery Ladoo / Coconut Chikki",
        }
        spiritual_row = {
            "id": 2,
            "name": "Temple Prasad Pack",
            "tenant_id": "spiritual",
            "is_active": 1,
            "category": "seva",
            "short_description": "Prasad for devotees",
        }

        def fake_find(flt, sort=None, limit=100):
            tid_clause = (flt or {}).get("tenant_id") or {}
            allowed = set(tid_clause.get("$in") or [])
            out = []
            for row in (trogod_row, spiritual_row):
                if row["tenant_id"] in allowed or str(row["tenant_id"]) in {
                    str(x) for x in allowed
                }:
                    out.append(row)
            return out[: limit or 100]

        with patch.object(products_mod, "use_mongodb", return_value=True), patch.object(
            products_mod, "_products_repo"
        ) as repo_factory, patch(
            "shared.tenancy.resolver.active_test_tenant_id", return_value=None,
        ), patch(
            "shared.tenancy.resolver.resolve_default_tenant",
            return_value="trogod-ecommerce",
        ), patch(
            "shared.tenancy.store.get_tenant",
            side_effect=lambda tid: {"id": tid, "slug": tid, "status": "active"},
        ):
            repo = repo_factory.return_value
            repo.find.side_effect = fake_find
            rows = products_mod.list_products(active_only=True, limit=50)
            names = [r.get("name") for r in rows]
            self.assertIn("Temple Prasad Pack", names)
            self.assertNotIn("Millet Chikki", names)
            for row in rows:
                self.assertNotRegex(
                    (row.get("short_description") or "") + (row.get("name") or ""),
                    r"(?i)chikki|ladoo",
                )

    def test_search_products_empty_when_no_tenant_resolved(self):
        from db import products as products_mod

        with patch.object(products_mod, "_resolve_tenant", return_value=""):
            self.assertEqual(products_mod.search_products("chikki", limit=5), [])

    def test_scrub_drops_emoji_view_products_on_spiritual(self):
        from shared.tenancy.defaults import scrub_foreign_vertical_artifacts

        layer = {
            "vertical": "spiritual",
            "menu": {
                "buttons": [
                    {"id": "menu_melas", "title": "Melas"},
                    {"id": "menu_products", "title": "🛍️ View Products"},
                    {"id": "menu_callback", "title": "Request a Callback"},
                ]
            },
            "intents": [],
        }
        scrub_foreign_vertical_artifacts(layer, "spiritual")
        ids = [b["id"] for b in layer["menu"]["buttons"]]
        self.assertIn("menu_melas", ids)
        self.assertNotIn("menu_products", ids)

    def test_brain_prompt_spiritual_forbids_foreign_catalogue(self):
        from kb.services.brain import _build_system_prompt

        class _Brand:
            name = "Divine Guide Temple Trust"

        class _Profile:
            vertical = "spiritual"
            brand = _Brand()
            guardrails = None

        with patch(
            "kb.services.brain._get_tenant_profile", return_value=_Profile(),
        ), patch(
            "kb.services.brain.get_brand_name",
            return_value="Divine Guide Temple Trust",
        ), patch(
            "kb.services.brain.get_personality", return_value="",
        ), patch(
            "kb.services.brain.get_guardrails", return_value="",
        ), patch(
            "kb.services.brain.get_contact_details", return_value={},
        ), patch(
            "kb.services.brain.get_escalation_rules", return_value={},
        ):
            prompt = _build_system_prompt(wa_id="918690983030")
        self.assertIn("Divine Guide Temple Trust", prompt)
        self.assertIn("Never mention another brand", prompt)
        self.assertNotIn("millet chikki", prompt.lower())
        self.assertNotIn("get_nutrition_info FIRST", prompt)


class MenuBackNavigationTests(unittest.TestCase):
    def test_profile_button_status_allows_menu_back(self):
        from backend.services.menu_catalog import profile_button_status

        exists, enabled = profile_button_status(
            "menu_back", wa_id="918690983030", tenant_id="spiritual",
        )
        self.assertTrue(exists)
        self.assertTrue(enabled)

    def test_profile_button_status_allows_menu_back_parent(self):
        from backend.services.menu_catalog import profile_button_status

        exists, enabled = profile_button_status(
            "menu_back_parent", wa_id="918690983030", tenant_id="spiritual",
        )
        self.assertTrue(exists)
        self.assertTrue(enabled)

    def test_webhook_source_allowlists_menu_back(self):
        """Regression: menu_back must not hit the 'no longer available' gate."""
        webhook_path = os.path.join(
            BACKEND_DIR, "app", "services", "whatsapp", "webhook.py",
        )
        with open(webhook_path, encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn('"menu_back"', source)
        self.assertIn("menu_back_parent", source)


if __name__ == "__main__":
    unittest.main()
