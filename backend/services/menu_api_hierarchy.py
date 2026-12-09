"""Menu hierarchy helpers for admin APIs and auto-bifurcation.

WhatsApp menus are stored as:
  menu.buttons[]              — home / main list
  menu.submenus{id: buttons[]} — nested lists opened via opens_submenu

Admin list/add/update/delete and bifurcation must keep both layers in sync
and return a tree the UI can render.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


def _clean_buttons(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict) or row.get("__remove__"):
            continue
        out.append(dict(row))
    out.sort(key=lambda b: int(b.get("sort_order") or 0))
    return out


def _clean_submenus(raw: Any) -> Dict[str, List[Dict[str, Any]]]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for key, rows in raw.items():
        kid = str(key or "").strip()
        if not kid:
            continue
        out[kid] = _clean_buttons(rows)
    return out


def build_menu_hierarchy(
    buttons: List[Dict[str, Any]],
    submenus: Dict[str, List[Dict[str, Any]]],
    *,
    parent_id: str | None = None,
    level: str = "main",
    seen: set[str] | None = None,
) -> List[Dict[str, Any]]:
    """Nested tree for API clients: main → submenu → nested submenus."""
    seen = seen if seen is not None else set()
    tree: List[Dict[str, Any]] = []
    for btn in buttons:
        bid = str(btn.get("id") or "").strip()
        node: Dict[str, Any] = {
            "id": bid,
            "title": str(btn.get("title") or ""),
            "description": str(btn.get("description") or ""),
            "section": str(btn.get("section") or ""),
            "enabled": bool(btn.get("enabled", True)),
            "sort_order": int(btn.get("sort_order") or 0),
            "level": level,
            "parent_id": parent_id,
            "opens_submenu": btn.get("opens_submenu") or None,
            "flow": btn.get("flow"),
            "intent": btn.get("intent"),
            "children": [],
        }
        child_key = str(btn.get("opens_submenu") or "").strip()
        if child_key and child_key not in seen:
            seen.add(child_key)
            child_rows = submenus.get(child_key) or []
            node["children"] = build_menu_hierarchy(
                child_rows,
                submenus,
                parent_id=bid or child_key,
                level="submenu",
                seen=seen,
            )
            node["child_count"] = len(node["children"])
        else:
            node["child_count"] = 0
        tree.append(node)
    return tree


def menu_shell(payload: dict) -> dict:
    """Stable API shape including main buttons, submenus, and hierarchy tree."""
    menu = payload.get("menu") if isinstance(payload, dict) else None
    if not isinstance(menu, dict):
        menu = {}
    buttons = _clean_buttons(menu.get("buttons"))
    submenus = _clean_submenus(menu.get("submenus"))
    hierarchy = build_menu_hierarchy(buttons, submenus)
    return {
        "key": str(menu.get("key") or "kb_main"),
        "header": str(menu.get("header") or ""),
        "body": str(menu.get("body") or ""),
        "footer": str(menu.get("footer") or ""),
        "button_text": str(menu.get("button_text") or "Show Options"),
        "buttons": buttons,
        "submenus": submenus,
        "hierarchy": hierarchy,
        "main_count": len(buttons),
        "submenu_count": len(submenus),
    }


def rows_for_parent(
    shell: dict,
    parent_submenu: str | None,
) -> Tuple[List[Dict[str, Any]], str]:
    """Return (rows, scope) for main menu or a named submenu list."""
    parent = str(parent_submenu or "").strip()
    if not parent or parent in ("main", "home", "root"):
        return list(shell.get("buttons") or []), "main"
    return list((shell.get("submenus") or {}).get(parent) or []), parent


def apply_rows_to_shell(
    shell: dict,
    parent_submenu: str | None,
    rows: List[Dict[str, Any]],
) -> dict:
    """Write rows back onto main buttons or a submenu key; return new menu dict."""
    parent = str(parent_submenu or "").strip()
    menu = {
        "key": shell.get("key") or "kb_main",
        "header": shell.get("header") or "",
        "body": shell.get("body") or "",
        "footer": shell.get("footer") or "",
        "button_text": shell.get("button_text") or "Show Options",
        "buttons": list(shell.get("buttons") or []),
        "submenus": dict(shell.get("submenus") or {}),
    }
    if not parent or parent in ("main", "home", "root"):
        menu["buttons"] = rows
    else:
        menu["submenus"][parent] = rows
    return menu


def ensure_submenu_slot(menu: dict, submenu_id: str) -> None:
    """Create an empty submenu list when a parent opens a new nested id."""
    sid = str(submenu_id or "").strip()
    if not sid:
        return
    subs = menu.setdefault("submenus", {})
    if not isinstance(subs, dict):
        menu["submenus"] = {}
        subs = menu["submenus"]
    if sid not in subs or not isinstance(subs.get(sid), list):
        subs[sid] = []


def collect_vertical_submenus_for_buttons(
    buttons: List[Dict[str, Any]],
    vertical: str,
    *,
    previous_submenus: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Copy nested lists from vertical defaults for any opens_submenu parents.

    Walks default submenu trees so Melas → Gangasagar → topics all land in the
    draft when the home button opens ``menu_melas``.
    """
    try:
        from shared.tenancy.defaults import get_vertical_defaults
        defaults = (get_vertical_defaults(vertical) or {}).get("menu") or {}
    except Exception:
        defaults = {}
    default_subs = defaults.get("submenus") if isinstance(defaults, dict) else {}
    if not isinstance(default_subs, dict):
        default_subs = {}

    out: Dict[str, List[Dict[str, Any]]] = {}
    if isinstance(previous_submenus, dict):
        for key, rows in previous_submenus.items():
            kid = str(key or "").strip()
            if kid and isinstance(rows, list):
                out[kid] = [dict(r) for r in rows if isinstance(r, dict)]

    pending: List[str] = []
    for btn in buttons or []:
        if not isinstance(btn, dict):
            continue
        key = str(btn.get("opens_submenu") or "").strip()
        if key:
            pending.append(key)

    seen: set[str] = set()
    while pending:
        key = pending.pop(0)
        if not key or key in seen:
            continue
        seen.add(key)
        if key in out and out[key]:
            # Still walk children so deeper levels are filled from defaults.
            for row in out[key]:
                child = str(row.get("opens_submenu") or "").strip()
                if child and child not in seen:
                    pending.append(child)
            continue
        source = default_subs.get(key)
        if not isinstance(source, list):
            out.setdefault(key, [])
            continue
        copied = [dict(r) for r in source if isinstance(r, dict)]
        out[key] = copied
        for row in copied:
            child = str(row.get("opens_submenu") or "").strip()
            if child and child not in seen:
                pending.append(child)
    return out


def hierarchical_dataset_to_profile_menu(
    hierarchical_menu: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    """Turn ai_dataset_menu_builder output into MenuSpec buttons + submenus."""
    if not isinstance(hierarchical_menu, dict):
        return [], {}
    records = {
        str(r.get("record_id") or ""): r
        for r in (hierarchical_menu.get("records") or [])
        if isinstance(r, dict) and r.get("record_id")
    }
    main: List[Dict[str, Any]] = []
    submenus: Dict[str, List[Dict[str, Any]]] = {}
    for index, group in enumerate(hierarchical_menu.get("main_menu") or []):
        if not isinstance(group, dict):
            continue
        gid = str(group.get("id") or "").strip()
        title = str(group.get("title") or "").strip()
        if not gid or not title:
            continue
        main.append({
            "id": gid if gid.startswith("menu_") else f"menu_{gid}",
            "title": title[:24],
            "description": str(group.get("description") or "")[:72],
            "section": "Explore",
            "sort_order": index,
            "enabled": True,
            "opens_submenu": gid if gid.startswith("menu_") else f"menu_{gid}",
        })
        submenu_key = main[-1]["opens_submenu"]
        group_meta = (hierarchical_menu.get("submenus") or {}).get(gid) or {}
        record_ids = list(group_meta.get("record_ids") or [])[:10]
        rows: List[Dict[str, Any]] = []
        for ridx, rid in enumerate(record_ids):
            rec = records.get(str(rid)) or {}
            rtitle = str(rec.get("title") or rid)[:24]
            leaf_id = re.sub(r"[^a-z0-9]+", "_", str(rid).lower()).strip("_") or f"item_{ridx}"
            if not leaf_id.startswith("menu_"):
                leaf_id = f"menu_{leaf_id}"
            rows.append({
                "id": leaf_id[:64],
                "title": rtitle,
                "description": "View details"[:72],
                "section": title[:24],
                "sort_order": ridx,
                "enabled": True,
                "intent": str(rid),
            })
        submenus[submenu_key] = rows
    return main, submenus


def _norm_menu_label(value: Any) -> str:
    """Normalize titles / ids so Starters ≈ menu_starters ≈ dataset_group_starters."""
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    raw = re.sub(r"^menu_", "", raw)
    raw = re.sub(r"^dataset_group_", "", raw)
    return re.sub(r"[^a-z0-9]+", "", raw)


def merge_catalog_groups_into_opens_submenu(
    buttons: List[Dict[str, Any]],
    hierarchical_menu: Dict[str, Any],
    *,
    existing_submenus: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Fill empty ``opens_submenu`` slots from catalog/category groups.

    Applies to **every** tenant/vertical: kits that already declare a home
    WHATSAPP MENU with ``Action=submenu`` still need child rows from CATALOG
    categories (Starters → dishes). Does not replace non-empty lists
    (vertical defaults / prior publish win).
    """
    out: Dict[str, List[Dict[str, Any]]] = {}
    if isinstance(existing_submenus, dict):
        for key, rows in existing_submenus.items():
            kid = str(key or "").strip()
            if kid and isinstance(rows, list):
                out[kid] = [dict(r) for r in rows if isinstance(r, dict)]

    hm_buttons, hm_subs = hierarchical_dataset_to_profile_menu(hierarchical_menu)
    by_label: Dict[str, List[Dict[str, Any]]] = {}
    for hb in hm_buttons:
        if not isinstance(hb, dict):
            continue
        sk = str(hb.get("opens_submenu") or "").strip()
        rows = list(hm_subs.get(sk) or [])
        if not rows:
            continue
        for label in (hb.get("title"), hb.get("id"), sk):
            norm = _norm_menu_label(label)
            if norm and norm not in by_label:
                by_label[norm] = [dict(r) for r in rows]

    filled = 0
    for btn in buttons or []:
        if not isinstance(btn, dict):
            continue
        key = str(btn.get("opens_submenu") or "").strip()
        if not key:
            continue
        if out.get(key):
            continue
        rows: List[Dict[str, Any]] = []
        for label in (btn.get("title"), btn.get("id"), key):
            norm = _norm_menu_label(label)
            if norm and norm in by_label:
                rows = [dict(r) for r in by_label[norm]]
                break
        if rows:
            out[key] = rows
            filled += 1
        else:
            out.setdefault(key, [])

    # Keep any catalog-only group keys that were not mapped (admin/debug).
    for sk, rows in hm_subs.items():
        if sk and isinstance(rows, list) and sk not in out and rows:
            out[sk] = [dict(r) for r in rows if isinstance(r, dict)]

    if filled:
        try:
            import logging
            logging.getLogger("services.menu_api_hierarchy").info(
                "MENU_CATALOG_SUBMENU_MERGE | filled=%s | opens=%s",
                filled,
                filled,
            )
        except Exception:
            pass
    return out


def fill_empty_submenu_slots(
    target: Dict[str, List[Dict[str, Any]]],
    source: Dict[str, Any],
) -> int:
    """Copy non-empty ``source`` lists into ``target`` only where the slot is empty."""
    if not isinstance(target, dict) or not isinstance(source, dict):
        return 0
    n = 0
    for key, rows in source.items():
        kid = str(key or "").strip()
        if not kid or not isinstance(rows, list) or not rows:
            continue
        if target.get(kid):
            continue
        target[kid] = [dict(r) for r in rows if isinstance(r, dict)]
        n += 1
    return n
