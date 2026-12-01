"""Generic hierarchical menu builder for uploaded datasets.

The extractor/LLM supplies records with arbitrary fields. This module keeps
each record once and creates many-to-many links to inferred menu groups.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Iterable


def _slug(value: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")
    return text[:48] or "item"


def _text(value: Any) -> str:
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(v).strip() for v in value if str(v).strip())
    return str(value or "").strip()


def _groups_for_record(record: dict[str, Any], group_fields: Iterable[str]) -> list[str]:
    groups: list[str] = []
    for field in group_fields:
        value = record.get(field)
        values = value if isinstance(value, (list, tuple, set)) else [value]
        for item in values:
            label = _text(item)
            if label and label.lower() not in {g.lower() for g in groups}:
                groups.append(label)
    return groups


def build_hierarchical_menu(
    records: list[dict[str, Any]],
    *,
    title_fields: tuple[str, ...] = ("title", "name", "product_name", "item_name"),
    group_fields: tuple[str, ...] = ("category", "categories", "group", "region", "tags"),
    max_rows: int = 10,
) -> dict[str, Any]:
    """Build a main menu, submenus, and reusable record references.

    Records are not copied into submenu entries. Each submenu contains only
    ``record_id`` references, allowing one record to belong to many groups.
    """
    normalized: list[dict[str, Any]] = []
    groups: dict[str, list[str]] = defaultdict(list)
    seen_ids: set[str] = set()

    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            continue
        title = next((_text(raw.get(field)) for field in title_fields if _text(raw.get(field))), "")
        if not title:
            continue
        record_id = _slug(raw.get("id") or raw.get("code") or title)
        if record_id in seen_ids:
            record_id = f"{record_id}_{index + 1}"
        seen_ids.add(record_id)
        groups_for_record = _groups_for_record(raw, group_fields)
        if not groups_for_record:
            groups_for_record = ["More"]
        normalized.append({"record_id": record_id, "title": title[:24], "data": raw})
        for group in groups_for_record:
            if record_id not in groups[group]:
                groups[group].append(record_id)

    # Stable order, most populated groups first, capped for WhatsApp list rows.
    ordered_groups = sorted(groups, key=lambda name: (-len(groups[name]), name.lower()))
    main_menu = [
        {"id": f"dataset_group_{_slug(group)}", "title": group[:24],
         "description": f"{len(groups[group])} options"[:72]}
        for group in ordered_groups
    ]
    submenus = {
        f"dataset_group_{_slug(group)}": {
            "title": group,
            "record_ids": ids,
            "pages": [ids[i:i + max_rows] for i in range(0, len(ids), max_rows)],
        }
        for group, ids in ((g, groups[g]) for g in ordered_groups)
    }
    return {"records": normalized, "main_menu": main_menu, "submenus": submenus}


def infer_menu_fields(records: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Infer likely title/group fields for LLM or heuristic extraction output."""
    if not records:
        return {"title_fields": [], "group_fields": []}
    keys = list(records[0].keys())
    title = [k for k in keys if any(x in k.lower() for x in ("title", "name", "product", "item"))]
    counts = Counter(_text(row.get(k)) for row in records for k in keys if _text(row.get(k)))
    groups = [k for k in keys if any(x in k.lower() for x in ("category", "group", "region", "type", "tag"))]
    if not groups:
        groups = [k for k in keys if any(counts[_text(row.get(k))] > 1 for row in records)]
    return {"title_fields": title or keys[:1], "group_fields": groups[:4]}
