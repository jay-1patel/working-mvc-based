"""LIKE-style FAQ/KB keyword search data access — extracted from backend/database.py."""
import re as _re

from .core import get_db_context, use_mongodb
from .products import _resolve_tenant, _row_to_dict


def _tenant_ids(effective_tid):
    t_id_str = None
    t_slug = None
    if effective_tid:
        try:
            from shared.tenancy import store
            rec = store.get_tenant(str(effective_tid))
            if rec:
                t_id_str = str(rec.get("id"))
                t_slug = str(rec.get("slug"))
            else:
                t_id_str = str(effective_tid)
                t_slug = str(effective_tid)
        except Exception:
            t_id_str = str(effective_tid)
            t_slug = str(effective_tid)
    return t_id_str, t_slug


def _mongo_tenant_filter(t_id_str, t_slug, effective_tid):
    values = []
    for v in (t_id_str, t_slug, str(effective_tid) if effective_tid else None):
        if v is None or v == "":
            continue
        values.append(v)
        if isinstance(v, str) and v.isdigit():
            values.append(int(v))
    if not values:
        return {}
    # de-dupe while preserving order
    seen = set()
    uniq = []
    for v in values:
        key = (type(v), v)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(v)
    return {"tenant_id": {"$in": uniq}}


def search_faq_db(query: str, limit: int = 5, tenant_id: str = None) -> list:
    words = [w for w in _re.findall(r"[a-zA-Z]{2,}", query.lower())]
    if not words:
        return []

    effective_tid = str(tenant_id or "").strip() or _resolve_tenant()
    # Fail closed: never scan all tenants' FAQ when scope is missing.
    if not effective_tid:
        return []
    t_id_str, t_slug = _tenant_ids(effective_tid)
    allowed_tids = {v for v in (t_id_str, t_slug, str(effective_tid)) if v}

    if use_mongodb():
        from .mongo import Repository
        repo = Repository("faq_dataset")
        filters = {"content": {"$regex": _re.escape(query), "$options": "i"}}
        filters.update(_mongo_tenant_filter(t_id_str, t_slug, effective_tid))
        rows = repo.find(filters, sort=[("id", -1)], limit=limit)
        if rows:
            return [dict(r) for r in rows]
        all_rows = repo.find_all({"tenant_id": {"$in": list(allowed_tids)}}) if allowed_tids else []
        scored = []
        for d in all_rows:
            row_tid = str(d.get("tenant_id") or "")
            if row_tid not in allowed_tids:
                continue
            searchable = " ".join([
                (d.get("source_file") or "").lower(),
                (d.get("content") or "").lower(),
            ])
            score = sum(2 for w in words if w in searchable)
            if score > 0:
                scored.append((score, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:limit]]

    if t_id_str and t_slug and t_id_str != t_slug:
        tenant_clause = " AND (tenant_id = ? OR tenant_id = ? OR tenant_id = ?)"
        tenant_params = [t_id_str, int(t_id_str) if t_id_str.isdigit() else t_id_str, t_slug]
    else:
        tenant_clause = " AND (tenant_id = ? OR tenant_id = ?)"
        tenant_params = [t_id_str or effective_tid, int(t_id_str) if (t_id_str or "").isdigit() else (t_id_str or effective_tid)]

    with get_db_context() as conn:
        rows = conn.execute(
            f"""SELECT * FROM faq_dataset
               WHERE content LIKE ?{tenant_clause}
               ORDER BY id DESC LIMIT ?""",
            ([f"%{query}%"] + tenant_params + [limit]),
        ).fetchall()
        if rows:
            return [_row_to_dict(r) for r in rows]
        placeholders = ",".join("?" for _ in allowed_tids) or "?"
        all_rows = conn.execute(
            f"SELECT * FROM faq_dataset WHERE tenant_id IN ({placeholders})",
            list(allowed_tids),
        ).fetchall()
        scored = []
        for r in all_rows:
            d = _row_to_dict(r)
            row_tid = str(d.get("tenant_id") or "")
            if row_tid not in allowed_tids:
                continue
            searchable = " ".join([
                (d.get("source_file") or "").lower(),
                (d.get("content") or "").lower(),
            ])
            score = sum(2 for w in words if w in searchable)
            if score > 0:
                scored.append((score, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:limit]]


def search_source_chunks(query: str, limit: int = 5, tenant_id: str = None) -> list:
    """Find tenant-owned document sections stored by the structured ingester."""
    from collections import Counter
    from math import log

    tenant = str(tenant_id or "").strip() or _resolve_tenant()
    if not tenant or not use_mongodb():
        return []
    from .mongo import Repository

    words = set(_re.findall(r"[^\W\d_]{3,}", query.casefold()))
    if not words:
        return []
    scope = _mongo_tenant_filter(*_tenant_ids(tenant), tenant)
    if not scope:
        return []
    rows = Repository("source_chunks").find_all(scope)
    candidates = []
    frequencies = Counter()
    for row in rows:
        heading = str(row.get("content_heading") or "")
        for text in row.get("chunks") or []:
            if not isinstance(text, str):
                continue
            body = set(_re.findall(r"[^\W\d_]{3,}", text.casefold()))
            title = set(_re.findall(r"[^\W\d_]{3,}", heading.casefold()))
            hits = words & (title | body)
            if hits:
                frequencies.update(hits)
                candidates.append((row, text, hits, words & title))
    if not candidates:
        return []
    count = len(candidates)
    def rank(candidate):
        _, _, hits, title_hits = candidate
        return sum(log(1 + count / frequencies[w]) * (2 if w in title_hits else 1) for w in hits)
    ranked = sorted(candidates, key=rank, reverse=True)[:max(1, limit)]
    best = rank(ranked[0])
    return [
        {"text": text, "score": min(1.0, rank(candidate) / best),
         "metadata": {key: row.get(key) for key in ("source_file", "content_heading", "name", "page")}}
        for candidate in ranked
        for row, text, _, _ in [candidate]
    ]


def search_knowledge_base_db(query: str, limit: int = 5, tenant_id: str = None) -> list:
    words = [w for w in _re.findall(r"[a-zA-Z]{2,}", query.lower())]
    if not words:
        return []

    effective_tid = str(tenant_id or "").strip() or _resolve_tenant()
    # Fail closed: never scan all tenants' KB when scope is missing.
    if not effective_tid:
        return []
    t_id_str, t_slug = _tenant_ids(effective_tid)
    allowed_tids = {v for v in (t_id_str, t_slug, str(effective_tid)) if v}

    if use_mongodb():
        from .mongo import Repository
        repo = Repository("knowledge_base")
        pattern = _re.escape(query)
        filters = {"$or": [
            {"title": {"$regex": pattern, "$options": "i"}},
            {"content": {"$regex": pattern, "$options": "i"}},
            {"tags": {"$regex": pattern, "$options": "i"}},
        ]}
        filters.update(_mongo_tenant_filter(t_id_str, t_slug, effective_tid))
        rows = repo.find(filters, sort=[("id", -1)], limit=limit)
        if rows:
            return [dict(r) for r in rows]
        all_rows = repo.find_all({"tenant_id": {"$in": list(allowed_tids)}}) if allowed_tids else []
        scored = []
        for d in all_rows:
            row_tid = str(d.get("tenant_id") or "")
            if row_tid not in allowed_tids:
                continue
            tags = d.get("tags") or ""
            if isinstance(tags, (list, dict)):
                tags = str(tags)
            searchable = " ".join([
                (d.get("title") or "").lower(),
                (d.get("content") or "").lower(),
                tags.lower(),
            ])
            score = sum(2 for w in words if w in searchable)
            if score > 0:
                scored.append((score, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:limit]]

    if t_id_str and t_slug and t_id_str != t_slug:
        tenant_clause = " AND (tenant_id = ? OR tenant_id = ? OR tenant_id = ?)"
        tenant_params = [t_id_str, int(t_id_str) if t_id_str.isdigit() else t_id_str, t_slug]
    else:
        tenant_clause = " AND (tenant_id = ? OR tenant_id = ?)"
        tenant_params = [t_id_str or effective_tid, int(t_id_str) if (t_id_str or "").isdigit() else (t_id_str or effective_tid)]

    with get_db_context() as conn:
        rows = conn.execute(
            f"""SELECT * FROM knowledge_base
               WHERE (title LIKE ? OR content LIKE ? OR tags LIKE ?){tenant_clause}
               ORDER BY id DESC LIMIT ?""",
            ([f"%{query}%", f"%{query}%", f"%{query}%"] + tenant_params + [limit]),
        ).fetchall()
        if rows:
            return [_row_to_dict(r) for r in rows]
        placeholders = ",".join("?" for _ in allowed_tids) or "?"
        all_rows = conn.execute(
            f"SELECT * FROM knowledge_base WHERE tenant_id IN ({placeholders})",
            list(allowed_tids),
        ).fetchall()
        scored = []
        for r in all_rows:
            d = _row_to_dict(r)
            row_tid = str(d.get("tenant_id") or "")
            if row_tid not in allowed_tids:
                continue
            searchable = " ".join([
                (d.get("title") or "").lower(),
                (d.get("content") or "").lower(),
                (d.get("tags") or "").lower(),
            ])
            score = sum(2 for w in words if w in searchable)
            if score > 0:
                scored.append((score, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:limit]]
