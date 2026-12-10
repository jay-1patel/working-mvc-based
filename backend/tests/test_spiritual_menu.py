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
        self.assertEqual(
            mela_ids,
            [
                "menu_kumbh",
                "menu_gangasagar",
                "menu_ardha_kumbh",
                "menu_purna_kumbh",
                "menu_magh",
                "menu_pushkar",
                "menu_sonepur",
                "menu_ambubachi",
                "menu_bhavnath",
                "menu_nauchandi",
            ],
        )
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
        # New PDF melas keep the same topic leaves; Kumbh/Gangasagar untouched.
        pushkar = submenus.get("menu_pushkar") or []
        self.assertEqual(
            [b.get("title") for b in pushkar if isinstance(b, dict)][:5],
            [
                "Spiritual Guide",
                "Temple Darshan",
                "Temple Arti",
                "Accommodation",
                "Travel Assist",
            ],
        )
        self.assertIn("Holy Bathing", [b.get("title") for b in pushkar])
        self.assertIn("Calendar", [b.get("title") for b in pushkar])

    def test_yatras_default_menu_rows(self):
        layer = get_vertical_defaults("spiritual")
        rows = ((layer.get("menu") or {}).get("submenus") or {}).get("menu_yatras") or []
        self.assertEqual(
            [b.get("id") for b in rows],
            [
                "menu_rath_yatra",
                "menu_kailash_yatra",
                "menu_kanwar_yatra",
                "menu_amarnath_yatra",
                "menu_shirdi_yatra",
            ],
        )
        titles = [b.get("title") for b in rows]
        self.assertEqual(
            titles,
            [
                "Jagannath Rath",
                "Kailash Mansarovar",
                "Kanwar Yatra",
                "Amarnath Yatra",
                "Shirdi Sai Yatra",
            ],
        )
        # Every yatra opens its own topic submenu (no dead rows).
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        for row in rows:
            self.assertTrue(row.get("opens_submenu"), row)
            self.assertIn(row["opens_submenu"], submenus)

    def test_rath_yatra_topics_exclude_holy_bathing(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        topics = submenus.get("menu_rath_yatra") or []
        titles = [b.get("title") for b in topics if isinstance(b, dict)]
        ids = [b.get("id") for b in topics if isinstance(b, dict)]
        self.assertNotIn("Holy Bathing", titles)
        self.assertNotIn("menu_rath_yatra_bathing", ids)
        self.assertIn("Temple Darshan", titles)
        self.assertIn("Travel Assist", titles)
        intent_names = {
            i.get("name")
            for i in (layer.get("intents") or [])
            if isinstance(i, dict)
        }
        self.assertNotIn("rath_yatra_bathing", intent_names)

    def test_extra_yatras_topics_exclude_holy_bathing(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        intent_names = {
            i.get("name")
            for i in (layer.get("intents") or [])
            if isinstance(i, dict)
        }
        for slug in ("kailash_yatra", "kanwar_yatra", "amarnath_yatra", "shirdi_yatra"):
            topics = submenus.get(f"menu_{slug}") or []
            ids = [b.get("id") for b in topics if isinstance(b, dict)]
            titles = [b.get("title") for b in topics if isinstance(b, dict)]
            self.assertTrue(topics, slug)
            self.assertNotIn(f"menu_{slug}_bathing", ids, slug)
            self.assertNotIn("Holy Bathing", titles, slug)
            self.assertIn("Temple Darshan", titles, slug)
            self.assertIn("Travel Assist", titles, slug)
            self.assertNotIn(f"{slug}_bathing", intent_names, slug)
            self.assertIn(f"{slug}_guide", intent_names, slug)

    def test_north_south_list_ten_temples_then_topics(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        north = submenus.get("menu_north_temples") or []
        south = submenus.get("menu_south_temples") or []
        self.assertEqual(len(north), 10)
        self.assertEqual(len(south), 10)
        self.assertEqual(north[0].get("id"), "menu_nt_kashi_vishwanath")
        self.assertEqual(north[-1].get("id"), "menu_nt_brahma_pushkar")
        self.assertEqual(south[0].get("id"), "menu_st_tirumala")
        self.assertEqual(south[-1].get("id"), "menu_st_dharmasthala")
        self.assertEqual(north[0].get("title"), "Kashi Vishwanath")
        self.assertEqual(south[0].get("title"), "Tirumala Balaji")
        expected_topics = [
            "Spiritual Guide",
            "Darshan & Arti",
            "Accommodation",
            "Travel Assist",
            "Nearby Places",
            "History",
            "Emergency",
        ]
        for row in north + south:
            self.assertTrue(row.get("opens_submenu"))
            topics = submenus.get(row["opens_submenu"]) or []
            titles = [t.get("title") for t in topics]
            self.assertEqual(titles, expected_topics)
            self.assertNotIn("Temple Darshan", titles)
            self.assertNotIn("Temple Arti", titles)
            self.assertNotIn("Holy Bathing", titles)
            self.assertNotIn("Calendar", titles)
            self.assertTrue(all(t.get("intent") for t in topics))
        intents = {
            i.get("name"): i
            for i in (layer.get("intents") or [])
            if isinstance(i, dict)
        }
        self.assertIn("nt_kashi_vishwanath_darshan_arti", intents)
        self.assertIn("nt_kashi_vishwanath_nearby", intents)
        self.assertIn("nt_kashi_vishwanath_history", intents)
        self.assertNotIn("nt_kashi_vishwanath_darshan", intents)
        self.assertNotIn("nt_kashi_vishwanath_arti", intents)
        self.assertNotIn("nt_kashi_vishwanath_bathing", intents)
        self.assertNotIn("nt_kashi_vishwanath_calendar", intents)
        self.assertIn("st_tirumala_travel", intents)
        self.assertIn(
            "Ask your question",
            intents["nt_kashi_vishwanath_darshan_arti"].get("answer") or "",
        )

    def test_char_dham_lists_four_temples_then_topics(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        places = submenus.get("menu_char_dham") or []
        self.assertEqual(
            [b.get("id") for b in places],
            [
                "menu_cd_gangotri",
                "menu_cd_yamunotri",
                "menu_cd_kedarnath",
                "menu_cd_badrinath",
            ],
        )
        titles = [b.get("title") for b in places]
        self.assertEqual(
            titles,
            ["Gangotri Temple", "Yamunotri Temple", "Kedarnath Temple", "Badrinath Temple"],
        )
        expected_topics = [
            "Spiritual Guide",
            "Temple Darshan",
            "Temple Arti",
            "Accommodation",
            "Travel Assist",
            "History",
            "Nearby Places",
            "Emergency Helpline",
        ]
        for row in places:
            self.assertTrue(row.get("opens_submenu"))
            topics = submenus.get(row["opens_submenu"]) or []
            topic_titles = [t.get("title") for t in topics]
            self.assertEqual(topic_titles, expected_topics)
            self.assertNotIn("Calendar", topic_titles)
            self.assertNotIn("Holy Bathing", topic_titles)
            self.assertTrue(all(t.get("intent") for t in topics))

    def test_sapta_puri_lists_seven_cities_then_topics(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        places = submenus.get("menu_sapta_puri") or []
        self.assertEqual(
            [b.get("id") for b in places],
            [
                "menu_sp_ayodhya",
                "menu_sp_mathura",
                "menu_sp_haridwar",
                "menu_sp_varanasi",
                "menu_sp_kanchipuram",
                "menu_sp_ujjain",
                "menu_sp_dwarka",
            ],
        )
        titles = [b.get("title") for b in places]
        self.assertEqual(
            titles,
            [
                "Ayodhya",
                "Mathura",
                "Haridwar",
                "Varanasi",
                "Kanchipuram",
                "Ujjain",
                "Dwarka",
            ],
        )
        expected_topics = [
            "Spiritual Guide",
            "Temple Darshan",
            "Temple Arti",
            "Accommodation",
            "Travel Assist",
            "History",
            "Nearby Places",
            "Emergency Helpline",
        ]
        ayodhya = submenus.get("menu_sp_ayodhya") or []
        self.assertEqual([b.get("title") for b in ayodhya], expected_topics)
        self.assertTrue(all(b.get("intent", "").startswith("sp_ayodhya_") for b in ayodhya))
        intents = {
            i.get("name"): i
            for i in (layer.get("intents") or [])
            if isinstance(i, dict)
        }
        self.assertIn("sp_ayodhya_darshan", intents)
        self.assertIn("sp_ayodhya_history", intents)
        self.assertIn("sp_ayodhya_nearby", intents)
        self.assertIn("cd_badrinath_travel", intents)
        self.assertIn("cd_badrinath_emergency", intents)
        self.assertNotIn("sp_ayodhya_calendar", intents)
        self.assertNotIn("sp_ayodhya_bathing", intents)
        # Stubs only — leaf answers come from DB retrieval + LLM.
        self.assertIn("Ask your question", intents["sp_ayodhya_darshan"].get("answer") or "")

    def test_language_menu_off_by_default(self):
        """English-only by default; tenants opt in via language-menu API."""
        layer = get_vertical_defaults("spiritual")
        self.assertFalse((layer.get("features") or {}).get("language_menu"))
        feats = effective_features(layer.get("features"), "spiritual")
        self.assertFalse(feats.get("language_menu"))
        # Opt-in still works for spiritual.
        on = effective_features({"language_menu": True}, "spiritual")
        self.assertTrue(on.get("language_menu"))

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
        # language_menu off → Change Language / lang_* hidden from home.
        self.assertNotIn("menu_change_language", visible)
        gs = profile.menu.submenu_buttons("menu_gangasagar", profile.features)
        self.assertGreaterEqual(len(gs), 5)
        self.assertTrue(all(b.intent for b in gs))

    def test_custom_main_button_survives_spiritual_scrub(self):
        """Tenants may replace Melas-style home with their own rows."""
        from shared.tenancy.defaults import scrub_spiritual_main_menu

        layer = {
            "vertical": "spiritual",
            "menu": {
                "buttons": [
                    {
                        "id": "menu_services",
                        "title": "Services",
                        "opens_submenu": "menu_services",
                        "enabled": True,
                    },
                    {
                        "id": "menu_contact",
                        "title": "Contact",
                        "intent": "contact_us",
                        "enabled": True,
                    },
                ],
                "submenus": {
                    "menu_services": [
                        {
                            "id": "menu_delivery",
                            "title": "Delivery",
                            "intent": "delivery_info",
                            "enabled": True,
                        }
                    ]
                },
            },
        }
        out = scrub_spiritual_main_menu(layer)
        ids = [b["id"] for b in out["menu"]["buttons"]]
        self.assertEqual(ids, ["menu_services", "menu_contact"])

    def test_jyotirling_lists_all_twelve_temples(self):
        layer = get_vertical_defaults("spiritual")
        submenus = (layer.get("menu") or {}).get("submenus") or {}
        chooser = submenus.get("menu_jyotirling") or []
        self.assertEqual(
            [b.get("id") for b in chooser],
            ["menu_jyotirling_set1", "menu_jyotirling_more"],
        )
        part1 = submenus.get("menu_jyotirling_set1") or []
        part2 = submenus.get("menu_jyotirling_more") or []
        self.assertEqual(len(part1), 10)
        self.assertEqual(len(part2), 2)
        self.assertEqual(part1[0].get("id"), "menu_jy_somnath")
        self.assertEqual(part1[-1].get("id"), "menu_jy_nageshwar")
        self.assertEqual(
            [b.get("id") for b in part2],
            ["menu_jy_ramanathaswamy", "menu_jy_grishneshwar"],
        )
        temple_rows = submenus.get("menu_temples") or []
        temple_ids = [b.get("id") for b in temple_rows if isinstance(b, dict)]
        self.assertIn("menu_jyotirling", temple_ids)
        self.assertNotIn("menu_jyotirling_more", temple_ids)
        for row in part1 + part2:
            self.assertTrue(row.get("opens_submenu"))
            self.assertIn(row["opens_submenu"], submenus)
            topics = submenus[row["opens_submenu"]]
            titles = [t.get("title") for t in topics]
            for needed in ("Temple Guide", "How to Reach", "Prasad", "History"):
                self.assertIn(needed, titles, row.get("id"))
        intents = {
            i.get("name"): i
            for i in (layer.get("intents") or [])
            if isinstance(i, dict)
        }
        self.assertIn("jy_somnath_reach", intents)
        self.assertTrue(str((intents["jy_somnath_reach"] or {}).get("answer") or "").strip())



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
        self.assertEqual(
            ids,
            [
                "menu_kumbh",
                "menu_gangasagar",
                "menu_ardha_kumbh",
                "menu_purna_kumbh",
                "menu_magh",
                "menu_pushkar",
                "menu_sonepur",
                "menu_ambubachi",
                "menu_bhavnath",
                "menu_nauchandi",
            ],
        )

    async def test_jyotirling_menus_send_ten_and_two(self):
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        menu_hierarchy._profile = lambda tid, wa="": profile

        def _ids(payload):
            if payload.get("type") == "buttons":
                return [
                    b.get("id") or (b.get("reply") or {}).get("id")
                    for b in payload.get("buttons") or []
                ]
            return [
                r.get("id")
                for s in (payload.get("sections") or [])
                for r in (s.get("rows") or [])
            ]

        tokens = sender.begin_capture(capture_only=True)
        try:
            chooser = await menu_hierarchy.handle_submenu_action(
                "919999999999", "12 Jyotirlingas",
                tenant_id="spiritual", pressed_id="menu_jyotirling",
            )
            msgs0 = sender.drain_captured()
            first = await menu_hierarchy.handle_submenu_action(
                "919999999999", "Jyotirlingas 1-10",
                tenant_id="spiritual", pressed_id="menu_jyotirling_set1",
            )
            msgs1 = sender.drain_captured()
            more = await menu_hierarchy.handle_submenu_action(
                "919999999999", "More Jyotirlingas",
                tenant_id="spiritual", pressed_id="menu_jyotirling_more",
            )
            msgs2 = sender.drain_captured()
        finally:
            sender.end_capture(tokens)

        self.assertTrue(chooser and chooser.get("handled"))
        self.assertEqual(chooser.get("submenu_id"), "menu_jyotirling")
        self.assertEqual(
            _ids(msgs0[0]),
            ["menu_jyotirling_set1", "menu_jyotirling_more"],
        )

        self.assertTrue(first and first.get("handled"))
        self.assertEqual(first.get("submenu_id"), "menu_jyotirling_set1")
        self.assertEqual(len(_ids(msgs1[0])), 10)
        self.assertEqual(_ids(msgs1[0])[0], "menu_jy_somnath")

        self.assertTrue(more and more.get("handled"))
        self.assertEqual(more.get("submenu_id"), "menu_jyotirling_more")
        self.assertEqual(
            _ids(msgs2[0]),
            ["menu_jy_ramanathaswamy", "menu_jy_grishneshwar"],
        )

    async def test_localized_melas_title_opens_submenu_send2(self):
        """Send2 delivers Hindi list title मेले, not menu_melas."""
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        menu_hierarchy._profile = lambda tid, wa="": profile
        self.assertEqual(
            menu_hierarchy.resolve_button_id("spiritual", "मेले"),
            "menu_melas",
        )
        tokens = sender.begin_capture(capture_only=True)
        try:
            result = await menu_hierarchy.handle_submenu_action(
                "919999999999", "मेले",
                tenant_id="spiritual", pressed_id="",
            )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "menu_melas")
        self.assertTrue(msgs)

    def test_shared_topic_title_uses_active_submenu(self):
        """Send2 title 'Spiritual Guide' must not always map to Kumbh."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        # Without context → first match (Kumbh) — documents the collision.
        self.assertEqual(
            mh.resolve_button_id("spiritual", "Spiritual Guide"),
            "menu_kumbh_guide",
        )
        with patch.object(mh, "get_active_submenu", return_value="menu_gangasagar"):
            self.assertEqual(
                mh.resolve_button_id(
                    "spiritual", "Spiritual Guide", wa_id="919512777899",
                ),
                "menu_gangasagar_guide",
            )
            self.assertEqual(
                mh.resolve_button_id(
                    "spiritual", "मार्गदर्शन", wa_id="919512777899",
                ),
                "menu_gangasagar_guide",
            )

    def test_home_title_wins_over_stale_active_submenu(self):
        """After language/home, तीर्थ यात्रा must open pilgrimages — not stay under Kumbh."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        with patch.object(mh, "get_active_submenu", return_value="menu_kumbh"):
            self.assertEqual(
                mh.resolve_button_id(
                    "spiritual", "तीर्थ यात्रा", wa_id="919512777899",
                ),
                "menu_pilgrimages",
            )
            self.assertEqual(
                mh.resolve_button_id(
                    "spiritual", "मेले", wa_id="919512777899",
                ),
                "menu_melas",
            )

    def test_post_answer_contextual_buttons_are_back_and_language(self):
        """Spiritual follow-ups: Back to Menu + Change Language, no topic jumps."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from shared.tenancy import loader
        from backend.app.services.whatsapp.button_actions import get_contextual_buttons

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        queries = (
            "menu_gangasagar_arti",
            "Kumbh Mela bathing stay details",
            "Temple Darshan timings",
            "change language",
        )
        for query in queries:
            with patch.object(loader, "get_tenant_profile", return_value=profile), patch(
                "services.conversation_language.get_preferred_lang", return_value="hi",
            ):
                btns = get_contextual_buttons(
                    query,
                    tenant_id="spiritual",
                    wa_id="919512777899",
                    limit=3,
                )
            ids = [b["id"] for b in btns]
            self.assertEqual(ids, ["menu_change_language", "menu_back"], (query, btns))
            titles = [b["title"] for b in btns]
            self.assertIn("मेनू पर वापस", titles, titles)
            self.assertIn("भाषा बदलें", titles, titles)
            self.assertFalse(
                any(t in {"Melas", "Yatras", "Temples", "Pilgrimages", "Change Language"} for t in titles),
                (query, titles),
            )

    async def test_gangasagar_submenu_titles_stay_hindi(self):
        from unittest.mock import patch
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
            with patch(
                "services.conversation_language.get_preferred_lang",
                return_value="hi",
            ):
                result = await menu_hierarchy.handle_submenu_action(
                    "919999999999", "menu_gangasagar",
                    tenant_id="spiritual", pressed_id="menu_gangasagar",
                )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        payload = msgs[0]
        if payload.get("type") == "buttons":
            titles = [
                (b.get("title") or (b.get("reply") or {}).get("title") or "")
                for b in payload.get("buttons") or []
            ]
        else:
            titles = [
                r.get("title") or ""
                for s in (payload.get("sections") or [])
                for r in (s.get("rows") or [])
            ]
        self.assertTrue(titles)
        self.assertTrue(any("दर्शन" in t or "मार्गदर्शन" in t or "आरती" in t for t in titles), titles)

    @staticmethod
    def _payload_titles(payload: dict) -> list:
        if payload.get("type") == "buttons":
            return [
                (b.get("title") or (b.get("reply") or {}).get("title") or "")
                for b in payload.get("buttons") or []
            ]
        return [
            r.get("title") or ""
            for s in (payload.get("sections") or [])
            for r in (s.get("rows") or [])
        ]

    async def test_back_to_menu_reopens_last_submenu(self):
        """menu_back chip re-opens the last submenu (temple topic list)."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        tokens = sender.begin_capture(capture_only=True)
        try:
            with patch.object(
                mh, "get_active_submenu", return_value="menu_nt_vaishno_devi",
            ):
                result = await mh.handle_submenu_action(
                    "919512777899", "Back to Menu",
                    tenant_id="spiritual", pressed_id="menu_back",
                )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "menu_nt_vaishno_devi")
        self.assertTrue(msgs)
        titles = self._payload_titles(msgs[0])
        self.assertTrue(titles)
        # The reopened list is the temple's own topics (Darshan & Arti,
        # Accommodation, …), not the generic Melas/Yatras home menu.
        self.assertTrue(
            any("Accommodation" in t or "Darshan" in t for t in titles),
            titles,
        )
        self.assertFalse(any(t in {"Melas", "Yatras", "Temples"} for t in titles), titles)

    async def test_back_parent_from_temple_topics_to_region_list(self):
        """In-list Back goes up: Meenakshi topics → South Temples."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        wa = "919512777899"
        tokens = sender.begin_capture(capture_only=True)
        try:
            with patch.object(mh, "get_submenu_stack", return_value=["home", "menu_south_temples"]):
                with patch.object(
                    mh, "pop_submenu_stack", return_value="menu_south_temples",
                ) as pop_mock:
                    result = await mh.handle_submenu_action(
                        wa, "menu_back_parent",
                        tenant_id="spiritual", pressed_id="menu_back_parent",
                    )
            pop_mock.assert_called_once()
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "menu_south_temples")
        titles = self._payload_titles(msgs[0])
        self.assertTrue(any("Meenakshi" in t or "Meenakshi" in t for t in titles) or any(
            "South" in t or "दक्षिण" in t for t in titles
        ), titles)

    async def test_opening_meenakshi_pushes_south_temples_on_stack(self):
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        wa = "919512777899"
        tokens = sender.begin_capture(capture_only=True)
        try:
            with patch.object(mh, "get_active_submenu", return_value="menu_south_temples"):
                with patch.object(
                    mh, "get_submenu_stack", return_value=["home", "menu_south_temples"],
                ):
                    with patch.object(mh, "push_submenu_stack") as push_mock:
                        result = await mh.handle_submenu_action(
                            wa, "menu_st_meenakshi",
                            tenant_id="spiritual", pressed_id="menu_st_meenakshi",
                        )
            push_mock.assert_called_once_with(
                wa, "menu_south_temples", tenant_id="spiritual",
            )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "menu_st_meenakshi")
        titles = self._payload_titles(msgs[0])
        self.assertTrue(
            any("Darshan" in t or "दर्शन" in t or "Accommodation" in t for t in titles),
            titles,
        )
        self.assertTrue(any("Back" in t or "मेनू" in t or "মেনু" in t for t in titles), titles)

    async def test_back_to_menu_without_history_shows_home_menu(self):
        """Back with no browsing history falls back to the home menu."""
        from unittest.mock import patch
        from shared.tenancy.defaults import get_vertical_defaults
        from shared.tenancy.schemas import TenantProfile
        from services import menu_hierarchy as mh, whatsapp_sender as sender

        layer = get_vertical_defaults("spiritual")
        profile = TenantProfile.model_validate({
            **layer, "tenant_id": "spiritual", "vertical": "spiritual",
        })
        mh._profile = lambda tid, wa="": profile
        tokens = sender.begin_capture(capture_only=True)
        try:
            with patch.object(mh, "get_active_submenu", return_value=""):
                result = await mh.handle_submenu_action(
                    "919512777899", "menu_back",
                    tenant_id="spiritual", pressed_id="menu_back",
                )
            msgs = sender.drain_captured()
        finally:
            sender.end_capture(tokens)
        self.assertTrue(result and result.get("handled"))
        self.assertEqual(result.get("submenu_id"), "home")
        self.assertTrue(msgs)
        titles = self._payload_titles(msgs[0])
        self.assertTrue(any(t in {"Melas", "मेले"} for t in titles), titles)


class SpiritualDetailAnswerHelpersTests(unittest.TestCase):
    def test_expand_topic_search_query_includes_place_and_facts(self):
        try:
            from faq.service import _expand_topic_search_query, _is_placeholder_intent_answer
        except Exception as exc:  # pragma: no cover - local ML asset gaps
            self.skipTest(f"faq.service unavailable: {exc}")

        q = _expand_topic_search_query("menu_gangasagar_calendar", "Calendar")
        low = q.lower()
        self.assertIn("gangasagar", low)
        self.assertIn("calendar", low)
        self.assertIn("dates", low)
        # Calendar taps must not always bias toward Kumbh helplines.
        self.assertNotIn("helpline", low)

        pushkar = _expand_topic_search_query("menu_pushkar_emergency", "Emergency Helpline")
        plow = pushkar.lower()
        self.assertIn("pushkar", plow)
        self.assertIn("helpline", plow)
        self.assertNotIn("kumbh.gov", plow)

        ayodhya = _expand_topic_search_query("menu_sp_ayodhya_darshan", "Temple Darshan")
        self.assertIn("ayodhya", ayodhya.lower())
        self.assertIn("darshan", ayodhya.lower())

        vaishno_stay = _expand_topic_search_query(
            "menu_nt_vaishno_devi_stay", "Accommodation",
        ).lower()
        self.assertIn("vaishno devi", vaishno_stay)
        self.assertIn("accommodation", vaishno_stay)
        self.assertNotIn("kumbh", vaishno_stay)

        gangotri_emergency = _expand_topic_search_query(
            "menu_cd_gangotri_emergency", "Emergency Helpline",
        ).lower()
        self.assertIn("gangotri", gangotri_emergency)
        self.assertIn("helpline", gangotri_emergency)
        self.assertNotIn("vaishno", gangotri_emergency)

        srirangam = _expand_topic_search_query(
            "menu_st_ranganathaswamy_travel", "How to Reach",
        ).lower()
        self.assertIn("srirangam", srirangam)
        self.assertIn("reach", srirangam)
        self.assertNotIn("dwarka", srirangam)
        self.assertTrue(
            _is_placeholder_intent_answer(
                "*Gangasagar Mela — Calendar*\n\nAsk your question about calendar at Gangasagar Mela."
            )
        )
        self.assertFalse(
            _is_placeholder_intent_answer(
                "*Gangasagar Mela — Calendar*\n\n• Mela period: 09 Jan – 17 Jan 2027\n"
                "• Primary bathing day: 15 January 2027\n• Helpline: 1070"
            )
        )

    def test_expand_query_uses_active_submenu_for_followups(self):
        try:
            from unittest.mock import patch
            from faq.service import _expand_topic_search_query
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"faq.service unavailable: {exc}")

        with patch(
            "services.menu_hierarchy.get_active_submenu",
            return_value="menu_gangasagar",
        ):
            reach = _expand_topic_search_query(
                "",
                "How to reach there?",
                wa_id="919512777899",
                tenant_id="spiritual",
            ).lower()
        self.assertIn("gangasagar", reach)
        self.assertIn("reach", reach)
        self.assertNotIn("somnath", reach)

    def test_menu_republish_keeps_enriched_answers(self):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[2] / "scripts" / "publish_spiritual_menu.py"
        spec = importlib.util.spec_from_file_location("publish_spiritual_menu", path)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        defaults = [
            {
                "name": "gangasagar_calendar",
                "answer": "*Gangasagar Mela — Calendar*\n\nAsk your question about calendar at Gangasagar Mela.",
            }
        ]
        existing = [
            {
                "name": "gangasagar_calendar",
                "answer": (
                    "*Gangasagar Mela — Calendar*\n\n"
                    "• Coverage window: 09 Jan – 17 Jan 2027\n"
                    "• Primary bathing day: 15 January 2027\n"
                    "• Place: Sagar Island, South 24 Parganas"
                ),
                "keywords": ["gangasagar", "calendar"],
            }
        ]
        merged = mod._merge_intents(defaults, existing)
        by_name = {i["name"]: i for i in merged}
        self.assertIn("15 January 2027", by_name["gangasagar_calendar"]["answer"])
        self.assertNotIn("Ask your question", by_name["gangasagar_calendar"]["answer"])

    def test_substantial_menu_answer_always_calls_llm(self):
        """Enriched KB page dumps must be rewritten by the LLM, never sent as-is."""
        import asyncio
        import sys
        from unittest.mock import AsyncMock, MagicMock, patch

        # Local reranker weights are often missing in CI/dev; stub before import.
        sys.modules.pop("faq.service", None)
        mock_embed = MagicMock()
        mock_embed.get_sentence_embedding_dimension.return_value = 384
        mock_embed.encode.return_value = MagicMock(
            __truediv__=MagicMock(return_value=MagicMock(astype=MagicMock(return_value=MagicMock(tobytes=MagicMock(return_value=b"x")))))
        )
        with patch("sentence_transformers.SentenceTransformer", return_value=mock_embed), patch(
            "sentence_transformers.CrossEncoder", return_value=MagicMock()
        ):
            try:
                from faq import service as faq_service
            except Exception as exc:  # pragma: no cover - local ML asset gaps
                self.skipTest(f"faq.service unavailable: {exc}")

        raw_dump = (
            "*Jagannath Rath Yatra — Calendar*\n\n"
            "--- Page 20 ---\n"
            "Jagannath Rath Yatra — Pilgrimage Q&A Reference\n"
            "Reformatted for AI similarity search · Sources: shreejagannatha.in\n"
            "QA-026 · 2026 & 2027 Rath Yatra Calendar Dates\n"
            "Main Rath Yatra (Gundicha Yatra): Thursday, 16 July 2026\n"
            "Bahuda Yatra (Return Pull): Friday, 24 July 2026\n"
        )
        llm = AsyncMock(
            return_value=(
                "*Jagannath Rath Yatra — Calendar*\n"
                "• Main Rath Yatra: Thursday, 16 July 2026\n"
                "• Bahuda Yatra: Friday, 24 July 2026"
            )
        )
        retrieval = AsyncMock(
            return_value=(
                "Tenant-provided profile content:\n" + raw_dump,
                {"evidence": True, "sources": ["tenant_profile"]},
            )
        )
        with patch.object(faq_service, "_generate_direct_llm_answer", llm), patch(
            "services.unified_retrieval.build_grounded_context", retrieval
        ), patch.object(faq_service, "_asks_about_price", return_value=False), patch.object(
            faq_service, "_is_contact_query", return_value=False
        ), patch.object(faq_service, "_catalogue_product_context", return_value=""), patch.object(
            faq_service, "_parse_jyotirling_intent", return_value=None
        ):
            answer = asyncio.run(
                faq_service.synthesize_intent_answer(
                    raw_content=raw_dump,
                    intent_name="menu_rath_yatra_calendar",
                    user_query="Calendar",
                    tenant_id="spiritual",
                )
            )

        self.assertEqual(llm.await_count, 1)
        self.assertNotIn("--- Page 20 ---", answer)
        self.assertNotIn("Reformatted for AI", answer)
        self.assertIn("16 July 2026", answer)


if __name__ == "__main__":
    unittest.main()
