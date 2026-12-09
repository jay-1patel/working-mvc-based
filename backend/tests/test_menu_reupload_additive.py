"""Re-uploading a menu PDF appends new options and keeps the menu already saved.

A first upload (no menu yet) still replaces vertical defaults with removal
tombstones. A later upload must not.
"""

import os
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from services.auto_bifurcator import (  # noqa: E402
    AutoBifurcator,
    _menu_replacement_tombstones,
    _sanitize_menu_buttons,
)
from shared.tenancy.defaults import get_vertical_defaults  # noqa: E402
from shared.tenancy.merge import (  # noqa: E402
    merge_layers,
    merge_menu_buttons_additive,
)


def _enabled(buttons):
    return [
        button for button in buttons
        if isinstance(button, dict)
        and not button.get("__remove__")
        and button.get("enabled", True)
    ]


def _by_id(buttons):
    return {
        str(button.get("id")): button
        for button in buttons
        if isinstance(button, dict) and button.get("id")
    }


def _live_buttons(menu):
    """Publish merge, then the same sort ``build_profile`` applies."""
    merged = merge_layers(
        get_vertical_defaults("banking"),
        {"vertical": "banking", "menu": menu},
    )
    buttons = [button for button in merged["menu"]["buttons"] if isinstance(button, dict)]
    if buttons and all("sort_order" in button for button in buttons):
        buttons = sorted(
            buttons,
            key=lambda button: (int(button.get("sort_order") or 0), str(button.get("id") or "")),
        )
    return buttons


class MenuReuploadHelperTests(unittest.TestCase):
    def test_appends_new_and_skips_same_title_or_normalized_id(self):
        existing = [
            {
                "id": "menu_cards",
                "title": "My Cards",
                "description": "Edited card help",
                "section": "Wallet",
                "icon": "💳",
                "enabled": True,
                "sort_order": 1,
                "flow": "enquire",
                "intent": "card_help",
            },
            {
                "id": "menu_forex",
                "title": "Forex Desk",
                "description": "Rates desk",
                "enabled": True,
                "sort_order": 2,
            },
            {
                "id": "menu_locker",
                "title": "Locker Help",
                "description": "Safe deposit",
                "enabled": False,
                "sort_order": 3,
            },
        ]
        incoming = [
            {"id": "pdf_cards", "title": "  my cards  ", "description": "PDF overwrite", "enabled": True},
            {"id": "menu-locker", "title": "Safe Deposit", "description": "PDF overwrite", "enabled": True},
            {"id": "explore_forex", "title": "Currency Rates", "description": "Different option", "enabled": True},
            {"id": "new_demat", "title": "Demat Account", "description": "Open demat", "enabled": True, "sort_order": 0},
            {"id": "new_demat_2", "title": " demat account ", "description": "Duplicate name", "enabled": True},
        ]

        merged, stats = merge_menu_buttons_additive(existing, incoming)

        self.assertEqual(stats["menu_buttons_added"], 2)
        self.assertEqual(stats["menu_buttons_skipped_duplicate"], 3)
        self.assertEqual(stats["menu_buttons_added_disabled"], 0)
        self.assertEqual(merged[0], existing[0])
        self.assertEqual(merged[1], existing[1])
        self.assertEqual(merged[2], existing[2])
        self.assertEqual(merged[2]["enabled"], False)
        self.assertEqual([button["id"] for button in merged[3:]], ["explore_forex", "new_demat"])
        self.assertEqual(merged[3]["title"], "Currency Rates")
        self.assertEqual(merged[4]["title"], "Demat Account")
        self.assertEqual([button["sort_order"] for button in merged[3:]], [4, 5])

    def test_tombstone_stays_and_matching_reupload_is_skipped(self):
        tombstone = {"id": "menu_loans", "title": "Loans", "__remove__": True}
        edited = {
            "id": "acct_manual",
            "title": "Accounts",
            "description": "Manual description",
            "section": "Bank",
            "icon": "🏦",
            "enabled": True,
            "sort_order": 4,
            "flow": "enquire",
            "intent": "account_info",
        }
        incoming = [
            {"id": "menu_loans", "title": "Loans", "description": "Bring it back", "enabled": True},
            {"id": "pdf_accounts", "title": "ACCOUNTS", "description": "Overwrite", "enabled": True},
            {"id": "new_gold", "title": "Gold Locker", "description": "New", "enabled": True},
        ]

        merged, stats = merge_menu_buttons_additive([edited, tombstone], incoming)

        self.assertEqual(merged[0], edited)
        self.assertEqual(merged[1], tombstone)
        self.assertEqual(merged[2]["id"], "new_gold")
        self.assertEqual(stats["menu_buttons_skipped_duplicate"], 2)
        self.assertEqual(stats["menu_buttons_added"], 1)
        self.assertNotIn("__remove__", merged[2])

    def test_overflow_past_ten_enabled_is_saved_disabled(self):
        existing = [
            {
                "id": f"opt_{index}",
                "title": f"Option {index}",
                "enabled": True,
                "sort_order": index,
            }
            for index in range(10)
        ]
        incoming = [
            {"id": "extra_1", "title": "Extra One", "enabled": True, "sort_order": 0},
            {"id": "extra_2", "title": "Extra Two", "enabled": True, "sort_order": 1},
            {"id": "extra_off", "title": "Extra Off", "enabled": False, "sort_order": 2},
        ]

        merged, stats = merge_menu_buttons_additive(existing, incoming)

        self.assertEqual(stats["menu_buttons_added"], 3)
        self.assertEqual(stats["menu_buttons_added_disabled"], 2)
        self.assertEqual(stats["menu_buttons_skipped_duplicate"], 0)
        self.assertEqual(len(_enabled(merged)), 10)
        self.assertFalse(merged[10]["enabled"])
        self.assertFalse(merged[11]["enabled"])
        self.assertFalse(merged[12]["enabled"])
        self.assertEqual([button["sort_order"] for button in merged[10:]], [10, 11, 12])
        self.assertTrue(all(merged[index]["enabled"] for index in range(10)))

    def test_disabled_existing_does_not_consume_an_enabled_slot(self):
        existing = [
            {"id": f"opt_{index}", "title": f"Option {index}", "enabled": True, "sort_order": index}
            for index in range(9)
        ]
        existing.append({
            "id": "opt_hidden",
            "title": "Hidden Extra",
            "enabled": False,
            "sort_order": 9,
            "description": "stay disabled",
        })
        incoming = [
            {"id": "new_on", "title": "New On", "enabled": True},
            {"id": "new_off", "title": "New Off", "enabled": True},
        ]

        merged, stats = merge_menu_buttons_additive(existing, incoming)

        self.assertEqual(merged[9]["enabled"], False)
        self.assertEqual(merged[9]["description"], "stay disabled")
        self.assertTrue(merged[10]["enabled"])
        self.assertFalse(merged[11]["enabled"])
        self.assertEqual(stats["menu_buttons_added"], 2)
        self.assertEqual(stats["menu_buttons_added_disabled"], 1)
        self.assertEqual(len(_enabled(merged)), 10)

    def test_publish_merge_appends_new_buttons_without_deleting_old_ones(self):
        """Keyed publish merge keeps buttons the higher layer simply omits."""
        base = {
            "menu": {
                "header": "Old header",
                "buttons": [
                    {
                        "id": "acct",
                        "title": "Accounts",
                        "description": "edited",
                        "enabled": True,
                        "sort_order": 0,
                    },
                ],
            }
        }
        incoming = {
            "menu": {
                "buttons": [
                    {
                        "id": "forex",
                        "title": "Forex",
                        "enabled": True,
                        "sort_order": 1,
                    },
                ],
            }
        }

        merged = merge_layers(base, incoming)

        self.assertEqual([button["id"] for button in merged["menu"]["buttons"]], ["acct", "forex"])
        self.assertEqual(merged["menu"]["buttons"][0]["description"], "edited")
        self.assertEqual(merged["menu"]["header"], "Old header")

    def test_publish_merge_still_drops_an_explicit_tombstone(self):
        base = {
            "menu": {
                "buttons": [
                    {"id": "acct", "title": "Accounts", "sort_order": 0},
                    {"id": "loans", "title": "Loans", "sort_order": 1},
                ],
            }
        }
        incoming = {
            "menu": {
                "buttons": [
                    {"id": "loans", "__remove__": True},
                    {"id": "forex", "title": "Forex", "sort_order": 2},
                ],
            }
        }

        merged = merge_layers(base, incoming)

        self.assertEqual([button["id"] for button in merged["menu"]["buttons"]], ["acct", "forex"])


class MenuReuploadApplyTests(unittest.TestCase):
    def _apply(self, draft, menu_items, *, published=None, greeting=None, menu_merge_mode="append"):
        saved = {}
        bifurcation = {
            "vertical": "banking",
            "brand": {"name": "Pdf Brand Name", "bot_name": "Pdf Bot"},
            "menu_items": menu_items,
            "intents": [],
            "offerings": [],
            "faqs": [],
            "knowledge_articles": [],
        }
        if greeting:
            bifurcation["profile_extras"] = {"greeting": greeting}

        def _save(tenant_id, payload, updated_by=""):
            saved["payload"] = payload
            saved["tenant_id"] = tenant_id
            return True

        bifurcator = AutoBifurcator("acme-bank")
        with (
            patch("shared.tenancy.store.get_draft", return_value=draft),
            patch("shared.tenancy.store.get_tenant", return_value={"vertical": "banking"}),
            patch("shared.tenancy.store.get_current_payload", return_value=published),
            patch("shared.tenancy.store.save_draft", side_effect=_save),
            patch("shared.tenancy.store.publish_version") as publish,
            patch("services.auto_bifurcator.list_products", return_value=[]),
            patch("services.auto_bifurcator.record_admin_audit_event"),
            patch("services.auto_bifurcator.tenancy_loader.write_client_config_file", return_value=None),
        ):
            summary = bifurcator.apply_bifurcation(
                bifurcation=bifurcation,
                raw_files=[],
                auto_publish=False,
                careful_brand_merge=True,
                menu_merge_mode=menu_merge_mode,
            )

        publish.assert_not_called()
        self.assertTrue(summary["staged"])
        self.assertIn("payload", saved)
        return summary, saved["payload"]

    def test_reupload_keeps_old_appends_new_and_skips_duplicates(self):
        edited = {
            "id": "menu_cards",
            "title": "My Cards",
            "description": "Edited card help",
            "section": "Wallet",
            "icon": "💳",
            "enabled": True,
            "sort_order": 10,
            "flow": "enquire",
            "intent": "card_help",
        }
        forex = {
            "id": "menu_forex",
            "title": "Forex Desk",
            "description": "Rates desk",
            "section": "Services",
            "icon": "💱",
            "enabled": True,
            "sort_order": 11,
            "intent": "forex_rates",
        }
        hidden = {
            "id": "menu_locker",
            "title": "Locker Help",
            "description": "Safe deposit",
            "section": "Services",
            "icon": "🔐",
            "enabled": False,
            "sort_order": 12,
            "flow": "raise_ticket",
            "intent": "locker_help",
        }
        tombstone = {"id": "menu_loans", "title": "Loans", "__remove__": True}
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "display_name": "Kept Brand",
            "brand": {"name": "Kept Brand", "bot_name": "Kept Bot"},
            "intents": [{
                "name": "forex_help",
                "examples": ["forex"],
                "keywords": ["forex"],
                "enabled": True,
            }],
            "menu": {
                "key": "branch_main",
                "header": "Branch menu",
                "body": "Hello from the branch",
                "footer": "Ask the branch",
                "button_text": "Open menu",
                "buttons": [edited, forex, hidden, tombstone],
                "submenus": {"menu_forex": []},
            },
        }
        summary, saved = self._apply(
            draft,
            [
                {"id": "pdf_cards", "title": "my cards", "description": "PDF overwrite"},
                {"id": "currency_desk", "title": "Currency Rates", "description": "A different option"},
                {"id": "menu-locker", "title": "Safe Deposit", "description": "PDF overwrite"},
                {"id": "menu_loans", "title": "Loans", "description": "Bring loans back"},
                {"id": "new_demat", "title": "Demat Account", "description": "Open demat"},
                {"id": "new_nps", "title": "NPS Pension", "description": "Retirement"},
            ],
            greeting="A brand new hello from the PDF",
        )

        menu = saved["menu"]
        buttons = menu["buttons"]
        self.assertEqual(menu["key"], "branch_main")
        self.assertEqual(menu["header"], "Branch menu")
        self.assertEqual(menu["body"], "Hello from the branch")
        self.assertEqual(menu["footer"], "Ask the branch")
        self.assertEqual(menu["button_text"], "Open menu")
        self.assertEqual(menu["submenus"], {"menu_forex": []})
        self.assertEqual(buttons[0], edited)
        self.assertEqual(buttons[1], forex)
        self.assertEqual(buttons[2], hidden)
        self.assertEqual(buttons[3], tombstone)
        self.assertEqual(
            [button["id"] for button in buttons[4:]],
            ["currency_desk", "new_demat", "new_nps"],
        )
        self.assertTrue(all(button["enabled"] for button in buttons[4:]))
        self.assertGreater(buttons[4]["sort_order"], hidden["sort_order"])
        self.assertEqual(summary["menu_buttons_added"], 3)
        self.assertEqual(summary["menu_buttons_skipped_duplicate"], 3)
        self.assertEqual(summary["menu_buttons_added_disabled"], 0)
        self.assertEqual(saved["brand"]["name"], "Kept Brand")
        self.assertIn("forex_help", {row["name"] for row in saved["intents"]})

        live = _live_buttons(menu)
        live_ids = [button["id"] for button in live]
        self.assertIn("menu_cards", live_ids)
        self.assertNotIn("menu_loans", live_ids)
        self.assertIn("new_demat", live_ids)
        self.assertIn("new_nps", live_ids)
        cards = _by_id(live)["menu_cards"]
        self.assertEqual(cards["title"], "My Cards")
        self.assertEqual(cards["description"], "Edited card help")
        self.assertEqual(cards["section"], "Wallet")
        self.assertEqual(cards["icon"], "💳")
        self.assertEqual(cards["flow"], "enquire")
        self.assertEqual(cards["intent"], "card_help")
        self.assertEqual(_by_id(live)["menu_forex"]["description"], "Rates desk")
        self.assertLess(live_ids.index("menu_forex"), live_ids.index("currency_desk"))
        self.assertLess(live_ids.index("currency_desk"), live_ids.index("new_demat"))
        self.assertLess(live_ids.index("new_demat"), live_ids.index("new_nps"))
        self.assertEqual(merge_layers(
            get_vertical_defaults("banking"),
            {"menu": menu},
        )["menu"]["header"], "Branch menu")

    def test_reupload_over_ten_enabled_saves_extras_disabled(self):
        existing = [
            {
                "id": f"opt_{index}",
                "title": f"Saved option {index}",
                "description": f"Kept {index}",
                "section": "Bank",
                "icon": "•",
                "enabled": True,
                "sort_order": index,
                "intent": "faq",
            }
            for index in range(10)
        ]
        defaults = get_vertical_defaults("banking")["menu"]["buttons"]
        tombstones = [{"id": button["id"], "__remove__": True} for button in defaults]
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
            "menu": {
                "key": "kb_main",
                "header": "Full menu",
                "body": "Ten options already",
                "footer": "Stay",
                "button_text": "Open",
                "buttons": [*existing, *tombstones],
            },
        }
        summary, saved = self._apply(
            draft,
            [
                {"id": "extra_one", "title": "Extra One", "description": "More"},
                {"id": "extra_two", "title": "Extra Two", "description": "More"},
                {"id": "extra_three", "title": "Extra Three", "description": "More"},
            ],
        )

        buttons = saved["menu"]["buttons"]
        self.assertEqual(buttons[:10], existing)
        extras = buttons[10 + len(tombstones):]
        self.assertEqual([button["id"] for button in extras], ["extra_one", "extra_two", "extra_three"])
        self.assertTrue(all(button["enabled"] is False for button in extras))
        self.assertEqual(summary["menu_buttons_added"], 3)
        self.assertEqual(summary["menu_buttons_added_disabled"], 3)
        self.assertEqual(summary["menu_buttons_skipped_duplicate"], 0)
        self.assertEqual(saved["menu"]["header"], "Full menu")
        self.assertEqual(saved["menu"]["body"], "Ten options already")

        live = _live_buttons(saved["menu"])
        live_by_id = _by_id(live)
        self.assertEqual(len(_enabled(live)), 10)
        for index in range(10):
            self.assertEqual(live_by_id[f"opt_{index}"]["description"], f"Kept {index}")
            self.assertTrue(live_by_id[f"opt_{index}"]["enabled"])
        self.assertFalse(live_by_id["extra_one"]["enabled"])
        self.assertFalse(live_by_id["extra_three"]["enabled"])
        for default in defaults:
            self.assertNotIn(default["id"], live_by_id)

    def test_same_name_option_is_not_readded(self):
        """Case and surrounding whitespace do not make a second copy of a saved title."""
        saved_row = {
            "id": "opt_forex",
            "title": "Forex Desk",
            "description": "Keep this description",
            "section": "Services",
            "enabled": False,
            "sort_order": 4,
            "intent": "forex_rates",
        }
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
            "menu": {
                "header": "Custom header",
                "body": "Custom body",
                "footer": "Custom footer",
                "button_text": "Custom button",
                "buttons": [saved_row],
            },
        }
        summary, saved = self._apply(
            draft,
            [
                {"id": "pdf_forex", "title": "  FOREX DESK  ", "description": "PDF overwrite"},
                {"id": "vault_service", "title": "Vault Service", "description": "New vault help"},
                {"id": "vault_again", "title": "vault service", "description": "Same new name"},
            ],
        )

        buttons = saved["menu"]["buttons"]
        self.assertEqual(buttons[0], saved_row)
        self.assertEqual([button["id"] for button in buttons], ["opt_forex", "vault_service"])
        self.assertEqual(summary["menu_buttons_skipped_duplicate"], 2)
        self.assertEqual(summary["menu_buttons_added"], 1)
        self.assertTrue(buttons[1]["enabled"])
        self.assertEqual(saved["menu"]["body"], "Custom body")

    def test_default_upload_path_still_replaces_the_saved_menu(self):
        """Without menu_merge_mode=append, a PDF menu still tombstones old options."""
        old = {
            "id": "opt_forex",
            "title": "Forex Desk",
            "description": "Saved description",
            "enabled": True,
            "sort_order": 1,
        }
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
            "menu": {
                "key": "branch_main",
                "header": "Old header",
                "body": "Old body",
                "footer": "Old footer",
                "button_text": "Old button",
                "buttons": [old],
            },
        }
        items = [
            {"id": "vault_service", "title": "Vault Service", "description": "New vault help", "section": "Services"},
        ]
        summary, saved = self._apply(draft, items, menu_merge_mode="replace")

        sanitized = _sanitize_menu_buttons(items, vertical="banking")
        defaults = get_vertical_defaults("banking")["menu"]["buttons"]
        removals = _menu_replacement_tombstones(sanitized, [old], defaults)
        menu = saved["menu"]
        self.assertEqual(menu["buttons"], [*sanitized, *removals])
        self.assertIn("opt_forex", {button["id"] for button in removals})
        self.assertNotEqual(menu["header"], "Old header")
        self.assertEqual(menu["body"], "Welcome! How can we assist you today?")
        self.assertEqual(menu["footer"], "Select an option or type your query directly")
        self.assertEqual(menu["button_text"], "Select Option")
        self.assertEqual(menu["key"], "kb_main")
        self.assertNotIn("menu_buttons_added", summary)
        self.assertNotIn("menu_buttons_skipped_duplicate", summary)
        self.assertNotIn("menu_buttons_added_disabled", summary)

    def test_first_upload_still_replaces_vertical_defaults(self):
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
        }
        items = [
            {"id": "forex_desk", "title": "Forex Desk", "description": "Currency help", "section": "Services"},
            {"id": "locker_row", "title": "Locker Row", "description": "Safe deposit", "section": "Services"},
        ]
        summary, saved = self._apply(draft, items)

        sanitized = _sanitize_menu_buttons(items, vertical="banking")
        defaults = get_vertical_defaults("banking")["menu"]["buttons"]
        removals = _menu_replacement_tombstones(sanitized, [], defaults)
        menu = saved["menu"]
        self.assertEqual(menu["buttons"], [*sanitized, *removals])
        self.assertTrue(removals)
        self.assertIn("menu_products", {button["id"] for button in removals})
        self.assertTrue(all(button.get("__remove__") for button in removals))
        self.assertEqual(menu["key"], "kb_main")
        self.assertEqual(menu["header"], "Kept Brand")
        self.assertEqual(menu["body"], "Welcome! How can we assist you today?")
        self.assertEqual(menu["footer"], "Select an option or type your query directly")
        self.assertEqual(menu["button_text"], "Select Option")
        self.assertEqual(summary["menu_buttons_added"], len(sanitized))
        self.assertEqual(summary["menu_buttons_skipped_duplicate"], 0)
        self.assertEqual(summary["menu_buttons_added_disabled"], 0)
        self.assertTrue(all(button.get("enabled", True) for button in sanitized))

    def test_published_menu_is_extended_when_the_draft_has_none(self):
        edited = {
            "id": "opt_forex",
            "title": "Forex Desk",
            "description": "Published description",
            "section": "Services",
            "icon": "💱",
            "enabled": True,
            "sort_order": 4,
            "intent": "forex_rates",
        }
        published = {
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
            "menu": {
                "key": "kb_main",
                "header": "Published header",
                "body": "Published body",
                "footer": "Published footer",
                "button_text": "Published button",
                "buttons": [edited],
            },
        }
        draft = {
            "tenant_id": "acme-bank",
            "vertical": "banking",
            "brand": {"name": "Kept Brand"},
        }
        summary, saved = self._apply(
            draft,
            [{"id": "new_demat", "title": "Demat Account", "description": "Open demat"}],
            published=published,
        )

        buttons = saved["menu"]["buttons"]
        self.assertEqual(buttons[0], edited)
        self.assertEqual(buttons[1]["id"], "new_demat")
        self.assertTrue(buttons[1]["enabled"])
        self.assertFalse(any(button.get("__remove__") for button in buttons))
        self.assertEqual(saved["menu"]["header"], "Published header")
        self.assertEqual(saved["menu"]["body"], "Published body")
        self.assertEqual(saved["menu"]["footer"], "Published footer")
        self.assertEqual(saved["menu"]["button_text"], "Published button")
        self.assertEqual(summary["menu_buttons_added"], 1)
        self.assertEqual(summary["menu_buttons_skipped_duplicate"], 0)


class MenuMergeModeRoutingTests(unittest.TestCase):
    def test_auto_bifurcate_route_requests_append_mode(self):
        import asyncio
        import inspect

        from routes.tenant_files import (
            auto_bifurcate_existing_files,
            auto_bifurcate_tenant_files,
        )

        seen = {}

        async def fake_pool(fn, *args, **kwargs):
            seen["kwargs"] = kwargs
            return {"status": "configured"}

        class _Request:
            headers = {"content-type": "application/json"}

            async def json(self):
                return {"filename": "menu.pdf", "content": "AAAA"}

        with patch("routes.tenant_files.run_in_threadpool", fake_pool):
            asyncio.run(auto_bifurcate_tenant_files(
                _Request(),
                "acme-bank",
                False,
                {"type": "tenant", "tenant_id": "acme-bank", "label": "acme"},
                None,
            ))

        self.assertEqual(seen["kwargs"].get("menu_merge_mode"), "append")
        self.assertIn('menu_merge_mode="append"', inspect.getsource(auto_bifurcate_tenant_files))
        self.assertIn('menu_merge_mode="append"', inspect.getsource(auto_bifurcate_existing_files))

    def test_admin_file_upload_does_not_request_append_mode(self):
        from services.upload_auto_router import route_uploaded_document

        with (
            patch("shared.tenancy.store.get_draft", return_value={}),
            patch("shared.tenancy.store.get_published_mirror", return_value={}),
            patch("services.auto_bifurcator.AutoBifurcator") as bifurcator_cls,
        ):
            instance = bifurcator_cls.return_value
            instance.process_document_bytes.return_value = {
                "offerings_created": 0,
                "faqs_saved": 0,
                "kb_chunks_indexed": 0,
                "menu_buttons_count": 0,
                "intents_count": 0,
                "brand_updated": False,
                "brand": {},
                "vertical": "banking",
            }
            route_uploaded_document("acme-bank", "menu.pdf", b"%PDF-1.4")

        kwargs = instance.process_document_bytes.call_args.kwargs
        self.assertNotEqual(kwargs.get("menu_merge_mode", "replace"), "append")


if __name__ == "__main__":
    unittest.main()
