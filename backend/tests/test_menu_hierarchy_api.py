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
    collect_vertical_submenus_for_buttons,
    hierarchical_dataset_to_profile_menu,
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


if __name__ == "__main__":
    unittest.main()
