"""Spiritual vertical default menu hierarchy."""
from __future__ import annotations

import unittest

from shared.tenancy.defaults import get_vertical_defaults, list_verticals
from shared.tenancy.loader import effective_features
from shared.tenancy.schemas import TenantProfile, require_known_vertical


MAIN_IDS = (
    "menu_melas",
    "menu_yatras",
    "menu_pilgrimages",
    "menu_temples",
)


class SpiritualMenuDefaultsTests(unittest.TestCase):
    def test_spiritual_is_registered(self):
        self.assertIn("spiritual", list_verticals())
        self.assertEqual(require_known_vertical("spiritual"), "spiritual")

    def test_default_main_menu_opens_submenus(self):
        layer = get_vertical_defaults("spiritual")
        buttons = (layer.get("menu") or {}).get("buttons") or []
        by_id = {
            str(b.get("id")): b
            for b in buttons
            if isinstance(b, dict) and b.get("id")
        }
        for bid in MAIN_IDS:
            self.assertIn(bid, by_id)
            self.assertEqual(by_id[bid].get("opens_submenu"), bid)

    def test_melas_submenu_and_gangasagar_topics(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        melas = submenus.get("menu_melas") or []
        mela_ids = [b.get("id") for b in melas if isinstance(b, dict)]
        self.assertEqual(mela_ids, ["menu_kumbh", "menu_gangasagar"])
        topics = submenus.get("menu_gangasagar") or []
        titles = [b.get("title") for b in topics if isinstance(b, dict)]
        for needed in (
            "Spiritual Guide",
            "Temple Darshan",
            "Temple Arti",
            "Accommodation",
            "Travel Assist",
        ):
            self.assertIn(needed, titles)

    def test_yatras_has_rath_yatra(self):
        layer = get_vertical_defaults("spiritual")
        rows = ((layer.get("menu") or {}).get("submenus") or {}).get("menu_yatras") or []
        self.assertEqual([b.get("id") for b in rows], ["menu_rath_yatra"])

    def test_language_menu_on_by_default(self):
        layer = get_vertical_defaults("spiritual")
        self.assertTrue((layer.get("features") or {}).get("language_menu"))
        feats = effective_features(layer.get("features"), "spiritual")
        self.assertTrue(feats.get("language_menu"))

    def test_profile_validates_with_submenus(self):
        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer,
            "tenant_id": "spiritual-test",
            "vertical": "spiritual",
        })
        visible = [b.id for b in profile.menu.visible_buttons(profile.features)]
        for bid in MAIN_IDS:
            self.assertIn(bid, visible)
        self.assertIn("menu_change_language", visible)
        gs = profile.menu.submenu_buttons("menu_gangasagar", profile.features)
        self.assertGreaterEqual(len(gs), 5)
        self.assertTrue(all(b.intent for b in gs))



class SpiritualMenuCatalogStatusTests(unittest.TestCase):
    def test_nested_submenu_ids_are_not_marked_missing(self):
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_catalog

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        menu_catalog.get_profile_for = lambda wa_id="", tenant_id=None: profile

        for bid in ("menu_melas", "menu_kumbh", "menu_gangasagar"):
            exists, available = menu_catalog.profile_button_status(
                bid, wa_id="919999999999", tenant_id="spiritual",
            )
            self.assertTrue(exists, bid)
            self.assertTrue(available, bid)


class SpiritualSubmenuDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_melas_tap_sends_kumbh_and_gangasagar(self):
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        menu_hierarchy._profile = lambda tid, wa="": profile
        tokens = sender.begin_capture(capture_only=True)
        try:
            result = await menu_hierarchy.handle_submenu_action(
                "919999999999", "Melas",
                tenant_id="spiritual", pressed_id="menu_melas",
            )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "menu_melas")
        self.assertTrue(msgs)
        payload = msgs[0]
        if payload.get("type") == "buttons":
            ids = [
                b.get("id") or (b.get("reply") or {}).get("id")
                for b in payload.get("buttons") or []
            ]
        else:
            ids = [
                r.get("id")
                for s in (payload.get("sections") or [])
                for r in (s.get("rows") or [])
            ]
        self.assertEqual(ids, ["menu_kumbh", "menu_gangasagar"])


if __name__ == "__main__":
    unittest.main()
