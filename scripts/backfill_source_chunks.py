"""Backfill the new `source_chunks` collection from the existing FAQ + KB chunk stores.

Source rows are reshaped into the canonical structure:
    source_file, name, content_heading, chunks, embedding, tenant_id

* `faq_dataset` rows -> one source_chunks row per FAQ answer
  (source_file = source doc, name = faq module/intent, content_heading = bucket,
  chunks = [answer], embedding = stored answer vector).
* `knowledge_base` rows -> one source_chunks row per heading chunk
  (source_file = source doc, name = doc title, content_heading = section heading,
  chunks = [chunk text], embedding = chunk vector sliced from the doc's embedding matrix).

Run:  py -3 scripts/backfill_source_chunks.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

env_path = REPO / "routing" / ".env"
for _line in env_path.read_text(encoding="utf-8").splitlines():
    _line = _line.strip()
    if not _line or _line.startswith("#") or "=" not in _line:
        continue
    _key, _, _val = _line.partition("=")
    os.environ.setdefault(_key.strip(), _val.strip().strip('"').strip("'"))

from backend.db.mongo import get_database, initialize_indexes, Repository  # noqa: E402


def _json_loads(value, default=None):
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def backfill_faq_rows() -> int:
    repo = Repository("faq_dataset")
    rows = repo.find_all({}, sort=[("id", 1)], limit=None)
    inserted = 0
    for row in rows:
        content = str(row.get("content") or "")
        if not content.strip():
            continue
        source_file = str(row.get("source_file") or "")
        module = str(row.get("module") or row.get("category") or "") or source_file
        metadata = _json_loads(row.get("metadata_json"), {}) or {}
        if isinstance(metadata, dict):
            module = module or str(metadata.get("intent") or metadata.get("category") or "")
        name = module or source_file
        heading = module or str(metadata.get("category") or "faq")
        embedding = row.get("embedding")
        values = {
            "source_file": source_file,
            "name": name,
            "content_heading": heading,
            "chunks": [content],
            "tenant_id": row.get("tenant_id"),
        }
        if embedding is not None and len(embedding) > 0:
            values["embedding"] = bytes(embedding)
        Repository("source_chunks").insert(values)
        inserted += 1
    return inserted


def backfill_kb_rows() -> int:
    repo = Repository("knowledge_base")
    rows = repo.find_all({}, sort=[("id", 1)], limit=None)
    inserted = 0
    for row in rows:
        chunks_raw = _json_loads(row.get("chunks_json"), [])
        chunks = [str(c) for c in chunks_raw if isinstance(c, (str, dict)) and str(c).strip()]
        if not chunks:
            content = str(row.get("content") or "")
            if content.strip():
                chunks = [content]
        if not chunks:
            continue
        source = str(row.get("source") or row.get("title") or "")
        name = str(row.get("title") or source)
        heading = str(row.get("category") or "")
        tenant_id = row.get("tenant_id")
        blob = row.get("embedding_blob")
        n = len(chunks)
        matrix = None
        if blob is not None and len(blob) > 0:
            try:
                flat = np.frombuffer(bytes(blob), dtype=np.float32)
                dim = flat.size // max(1, n)
                matrix = flat.reshape(max(1, n), dim)
            except Exception:
                matrix = None
        for idx, chunk in enumerate(chunks):
            values = {
                "source_file": source,
                "name": name,
                "content_heading": heading,
                "chunks": [chunk],
                "tenant_id": tenant_id,
            }
            if matrix is not None:
                values["embedding"] = matrix[idx].tobytes()
            Repository("source_chunks").insert(values)
            inserted += 1
    return inserted


def main() -> int:
    database = get_database()
    initialize_indexes(database)
    source_chunks = database["source_chunks"]
    source_chunks.delete_many({})
    print("source_chunks cleared for backfill")

    faq_count = backfill_faq_rows()
    kb_count = backfill_kb_rows()
    total = faq_count + kb_count
    print(json.dumps({"ok": True, "faq_rows_written": faq_count, "kb_rows_written": kb_count, "total_written": total}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
