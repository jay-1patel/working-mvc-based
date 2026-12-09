"""Main/sub menu hierarchy for admin APIs and bifurcation attach."""
from __future__ import annotations

import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for path in (BACKEND_DIR, PROJECT_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from services.menu_api_hierarchy import (  # noqa: E402
    apply_rows_to_shell,
    build_menu_hierarchy,
    build_whatsapp_menu_screens,
    collect_vertical_submenus_for_buttons,
    fill_empty_submenu_slots,
    hierarchical_dataset_to_profile_menu,
    merge_catalog_groups_into_opens_submenu,
    menu_shell,
    rows_for_parent,
)
from services.bifurcation_extract import (  # noqa: E402
    _menu_items_from_vertical_defaults,
    _sanitize_menu_buttons,
)


class MenuHierarchyApiTests(unittest.TestCase):
    def test_menu_shell_includes_submenus_and_tree(self):
        payload = {
            "menu": {
                "key": "kb_main",
                "header": "Divine",
                "buttons": [
                    {
                        "id": "menu_melas",
                        "title": "Melas",
                        "opens_submenu": "menu_melas",
                        "sort_order": 0,
                        "enabled": True,
                    }
                ],
                "submenus": {
                    "menu_melas": [
                        {
                            "id": "menu_gangasagar",
                            "title": "Gangasagar",
                            "opens_submenu": "menu_gangasagar",
                            "sort_order": 0,
                            "enabled": True,
                        }
                    ],
                    "menu_gangasagar": [
                        {
                            "id": "menu_gangasagar_travel",
                            "title": "How to Reach",
                            "intent": "gangasagar_travel",
                            "sort_order": 0,
                            "enabled": True,
                        }
                    ],
                },
            }
        }
        shell = menu_shell(payload)
        self.assertEqual(shell["main_count"], 1)
        self.assertEqual(shell["submenu_count"], 2)
        self.assertIn("menu_melas", shell["submenus"])
        tree = shell["hierarchy"]
        self.assertEqual(tree[0]["id"], "menu_melas")
        self.assertEqual(tree[0]["level"], "main")
        self.assertEqual(tree[0]["child_count"], 1)
        self.assertEqual(tree[0]["children"][0]["id"], "menu_gangasagar")
        self.assertEqual(tree[0]["children"][0]["children"][0]["id"], "menu_gangasagar_travel")

    def test_rows_for_parent_and_apply(self):
        shell = menu_shell({
            "menu": {
                "buttons": [{"id": "menu_a", "title": "A", "enabled": True}],
                "submenus": {"menu_a": [{"id": "menu_a_1", "title": "One", "enabled": True}]},
            }
        })
        main, scope = rows_for_parent(shell, None)
        self.assertEqual(scope, "main")
        self.assertEqual(main[0]["id"], "menu_a")
        nested, scope2 = rows_for_parent(shell, "menu_a")
        self.assertEqual(scope2, "menu_a")
        self.assertEqual(nested[0]["id"], "menu_a_1")
        updated = apply_rows_to_shell(
            shell, "menu_a", nested + [{"id": "menu_a_2", "title": "Two", "enabled": True}],
        )
        self.assertEqual(len(updated["submenus"]["menu_a"]), 2)
        self.assertEqual(len(updated["buttons"]), 1)

    def test_spiritual_defaults_preserve_opens_submenu(self):
        items = _menu_items_from_vertical_defaults("spiritual", limit=10)
        by_id = {i["id"]: i for i in items}
        self.assertIn("menu_melas", by_id)
        self.assertEqual(by_id["menu_melas"].get("opens_submenu"), "menu_melas")
        sanitized = _sanitize_menu_buttons(items, vertical="spiritual")
        melas = next(b for b in sanitized if b["id"] == "menu_melas")
        self.assertEqual(melas.get("opens_submenu"), "menu_melas")

    def test_collect_vertical_submenus_walks_nested_tree(self):
        buttons = [{"id": "menu_melas", "opens_submenu": "menu_melas", "title": "Melas"}]
        subs = collect_vertical_submenus_for_buttons(buttons, "spiritual")
        self.assertIn("menu_melas", subs)
        self.assertTrue(subs["menu_melas"])
        # Gangasagar / Kumbh topic menus should be pulled in via opens_submenu walk.
        self.assertIn("menu_gangasagar", subs)
        self.assertTrue(
            any(r.get("id", "").endswith("_travel") or "travel" in str(r.get("intent") or "")
                for r in subs["menu_gangasagar"]),
            subs["menu_gangasagar"][:3],
        )

    def test_dataset_hierarchical_to_profile(self):
        hm = {
            "records": [
                {"record_id": "loan_home", "title": "Home Loan"},
                {"record_id": "loan_car", "title": "Car Loan"},
            ],
            "main_menu": [
                {"id": "dataset_group_loans", "title": "Loans", "description": "2 options"},
            ],
            "submenus": {
                "dataset_group_loans": {
                    "title": "Loans",
                    "record_ids": ["loan_home", "loan_car"],
                }
            },
        }
        main, subs = hierarchical_dataset_to_profile_menu(hm)
        self.assertEqual(len(main), 1)
        self.assertTrue(main[0]["opens_submenu"])
        key = main[0]["opens_submenu"]
        self.assertEqual(len(subs[key]), 2)
        self.assertEqual(subs[key][0]["title"], "Home Loan")

    def test_merge_catalog_into_existing_home_opens_submenu_any_tenant(self):
        """Food/ecommerce-style kit: home Action=submenu + catalog categories."""
        home = [
            {"id": "lang_en", "title": "English", "intent": "set_language_en"},
            {
                "id": "starters",
                "title": "Starters",
                "opens_submenu": "menu_starters",
            },
            {
                "id": "mains",
                "title": "Mains",
                "opens_submenu": "menu_mains",
            },
            {"id": "track_order", "title": "Track Order", "intent": "track_order"},
        ]
        hm = {
            "records": [
                {"record_id": "tomato_shorba", "title": "Tomato Shorba"},
                {"record_id": "paneer_tikka", "title": "Paneer Tikka"},
                {"record_id": "butter_chicken", "title": "Butter Chicken"},
                {"record_id": "junk_brand", "title": "Brand / Display Name"},
            ],
            "main_menu": [
                {
                    "id": "dataset_group_starters",
                    "title": "Starters",
                    "description": "2 options",
                },
                {
                    "id": "dataset_group_mains",
                    "title": "Mains",
                    "description": "1 options",
                },
                {
                    "id": "dataset_group_accessories",
                    "title": "Accessories",
                    "description": "1 options",
                },
            ],
            "submenus": {
                "dataset_group_starters": {
                    "title": "Starters",
                    "record_ids": ["tomato_shorba", "paneer_tikka"],
                },
                "dataset_group_mains": {
                    "title": "Mains",
                    "record_ids": ["butter_chicken"],
                },
                "dataset_group_accessories": {
                    "title": "Accessories",
                    "record_ids": ["junk_brand"],
                },
            },
        }
        merged = merge_catalog_groups_into_opens_submenu(home, hm)
        self.assertEqual(
            [r["title"] for r in merged["menu_starters"]],
            ["Tomato Shorba", "Paneer Tikka"],
        )
        self.assertEqual(
            [r["title"] for r in merged["menu_mains"]],
            ["Butter Chicken"],
        )
        # Unrelated catalog group kept under its own key, not forced onto home.
        self.assertIn("menu_dataset_group_accessories", merged)

    def test_merge_does_not_overwrite_nonempty_vertical_defaults(self):
        home = [{"id": "menu_melas", "title": "Melas", "opens_submenu": "menu_melas"}]
        existing = {
            "menu_melas": [
                {"id": "menu_kumbh", "title": "Kumbh Mela", "enabled": True},
            ]
        }
        hm = {
            "records": [{"record_id": "other", "title": "Other Fair"}],
            "main_menu": [{"id": "dataset_group_melas", "title": "Melas"}],
            "submenus": {
                "dataset_group_melas": {"title": "Melas", "record_ids": ["other"]},
            },
        }
        merged = merge_catalog_groups_into_opens_submenu(
            home, hm, existing_submenus=existing,
        )
        self.assertEqual(merged["menu_melas"][0]["id"], "menu_kumbh")
        self.assertEqual(len(merged["menu_melas"]), 1)

    def test_fill_empty_submenu_slots(self):
        target = {"menu_starters": [], "menu_mains": [{"id": "keep", "title": "Keep"}]}
        n = fill_empty_submenu_slots(
            target,
            {
                "menu_starters": [{"id": "a", "title": "A"}],
                "menu_mains": [{"id": "b", "title": "B"}],
            },
        )
        self.assertEqual(n, 1)
        self.assertEqual(target["menu_starters"][0]["title"], "A")
        self.assertEqual(target["menu_mains"][0]["title"], "Keep")

    def test_sanitize_submenu_action_any_vertical(self):
        raw = [
            {
                "id": "starters",
                "title": "Starters",
                "description": "Soups",
                "section": "Menu",
                "action": "submenu",
            }
        ]
        for vertical in ("ecommerce", "generic", "banking", "spiritual"):
            out = _sanitize_menu_buttons(raw, vertical=vertical)
            self.assertEqual(out[0].get("opens_submenu"), "menu_starters", vertical)

    def test_whatsapp_preview_screens_main_and_submenu(self):
        shell = menu_shell({
            "menu": {
                "header": "SpiceRoute",
                "body": "What would you like?",
                "button_text": "Show Options",
                "buttons": [
                    {
                        "id": "menu_starters",
                        "title": "Starters",
                        "opens_submenu": "menu_starters",
                        "enabled": True,
                        "sort_order": 0,
                    },
                    {
                        "id": "menu_mains",
                        "title": "Mains",
                        "opens_submenu": "menu_mains",
                        "enabled": True,
                        "sort_order": 1,
                    },
                    {
                        "id": "menu_drinks",
                        "title": "Drinks",
                        "opens_submenu": "menu_drinks",
                        "enabled": True,
                        "sort_order": 2,
                    },
                    {
                        "id": "menu_help",
                        "title": "Help",
                        "enabled": True,
                        "sort_order": 3,
                    },
                ],
                "submenus": {
                    "menu_starters": [
                        {"id": "menu_soup", "title": "Tomato Soup", "enabled": True},
                        {"id": "menu_tikka", "title": "Paneer Tikka", "enabled": True},
                    ],
                    "menu_mains": [
                        {"id": "menu_biryani", "title": "Biryani", "enabled": True},
                    ],
                    "menu_drinks": [
                        {"id": "menu_lassi", "title": "Lassi", "enabled": True},
                    ],
                },
            }
        })
        preview = build_whatsapp_menu_screens(shell)
        self.assertEqual(preview["start_screen"], "home")
        self.assertGreaterEqual(preview["screen_count"], 4)
        by_id = {s["id"]: s for s in preview["screens"]}
        self.assertIn("home", by_id)
        self.assertIn("menu_starters", by_id)
        # >3 home rows → list drawer (WhatsApp list, not reply buttons)
        home_wa = by_id["home"]["whatsapp"]
        self.assertEqual(home_wa["kind"], "list")
        self.assertEqual(home_wa["header"], "SpiceRoute")
        self.assertTrue(home_wa["sections"][0]["rows"])
        self.assertEqual(by_id["home"]["navigation"]["menu_starters"], "menu_starters")
        # ≤3 submenu rows → reply buttons
        starters = by_id["menu_starters"]["whatsapp"]
        self.assertEqual(starters["kind"], "buttons")
        self.assertEqual(len(starters["buttons"]), 2)

    def test_whatsapp_preview_batches_over_ten_rows(self):
        rows = [
            {"id": f"menu_item_{i}", "title": f"Item {i}", "enabled": True, "sort_order": i}
            for i in range(12)
        ]
        shell = menu_shell({"menu": {"header": "Big", "buttons": rows, "submenus": {}}})
        preview = build_whatsapp_menu_screens(shell)
        home = preview["screens"][0]
        self.assertEqual(len(home["messages"]), 2)
        self.assertEqual(home["messages"][0]["kind"], "list")
        self.assertEqual(len(home["messages"][0]["sections"][0]["rows"]), 10)
        self.assertEqual(len(home["messages"][1]["sections"][0]["rows"]), 2)


if __name__ == "__main__":
    unittest.main()
