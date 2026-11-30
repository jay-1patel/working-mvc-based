#!/usr/bin/env python3
"""Restore exported JSON collections into a local MongoDB database.

Reads bson.json_util JSON files from exported_data/json/ and inserts them
into mongodb://localhost:27017/tmpdbtest (overridable via CLI args).

Usage:
    python restore_data.py
    python restore_data.py --uri mongodb://localhost:27017/tmpdbtest
    python restore_data.py --drop   # drop each collection before insert
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bson import json_util
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError

DEFAULT_URI = "mongodb://localhost:27017/tmpdbtest"
DEFAULT_JSON_DIR = Path(__file__).resolve().parent / "exported_data" / "json"
BATCH_SIZE = 1000


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Restore exported_data/json/*.json into a local MongoDB database."
    )
    parser.add_argument(
        "--uri",
        default=DEFAULT_URI,
        help=f"MongoDB URI (default: {DEFAULT_URI})",
    )
    parser.add_argument(
        "--json-dir",
        type=Path,
        default=DEFAULT_JSON_DIR,
        help=f"Directory of JSON exports (default: {DEFAULT_JSON_DIR})",
    )
    parser.add_argument(
        "--drop",
        action="store_true",
        help="Drop each target collection before inserting (safe re-run).",
    )
    parser.add_argument(
        "--database",
        default=None,
        help="Override database name (default: taken from URI path).",
    )
    return parser.parse_args()


def load_docs(path: Path) -> list:
    text = path.read_text(encoding="utf-8")
    data = json_util.loads(text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    raise ValueError(f"Unexpected JSON root type in {path.name}: {type(data).__name__}")


def insert_batches(collection, docs: list) -> int:
    inserted = 0
    for i in range(0, len(docs), BATCH_SIZE):
        batch = docs[i : i + BATCH_SIZE]
        if not batch:
            continue
        result = collection.insert_many(batch, ordered=False)
        inserted += len(result.inserted_ids)
    return inserted


def main() -> int:
    args = parse_args()
    json_dir: Path = args.json_dir

    if not json_dir.is_dir():
        print(f"ERROR: JSON directory not found: {json_dir}", file=sys.stderr)
        return 1

    files = sorted(json_dir.glob("*.json"))
    if not files:
        print(f"ERROR: No *.json files in {json_dir}", file=sys.stderr)
        return 1

    print(f"Connecting to {args.uri} ...")
    try:
        client = MongoClient(args.uri, serverSelectionTimeoutMS=8000)
        client.admin.command("ping")
    except (ConnectionFailure, ServerSelectionTimeoutError) as exc:
        print(
            "ERROR: Cannot reach MongoDB. Is mongod running on localhost:27017?\n"
            f"  {exc}",
            file=sys.stderr,
        )
        return 1

    db_name = args.database or (client.get_default_database().name if client.get_default_database() is not None else "tmpdbtest")
    db = client[db_name]
    print(f"Target database: {db_name}")
    print(f"Source files:    {len(files)} in {json_dir}")
    print(f"Drop existing:   {args.drop}")
    print("-" * 60)

    total_docs = 0
    restored = 0
    failed = 0

    for path in files:
        name = path.stem
        try:
            docs = load_docs(path)
            if not docs:
                print(f"SKIP  {name}: empty file")
                continue

            coll = db[name]
            if args.drop and name in db.list_collection_names():
                coll.drop()
                print(f"DROP  {name}")

            count = insert_batches(coll, docs)
            total_docs += count
            restored += 1
            print(f"OK    {name}: inserted {count} docs")
        except Exception as exc:  # noqa: BLE001 — report per-collection and continue
            failed += 1
            print(f"FAIL  {name}: {exc}", file=sys.stderr)

    client.close()
    print("-" * 60)
    print(f"Done. Restored {restored} collections ({total_docs} docs). Failures: {failed}")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
