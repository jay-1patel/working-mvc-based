"""Final per-temple storage into source_chunks for top_10 north_south.pdf (clean bodies)."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

env_path = REPO / "routing" / ".env"
for line in env_path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, val = line.partition("=")
    os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

from backend.db.mongo import get_database, initialize_indexes, Repository  # noqa: E402
from kb.services.rag import (  # noqa: E402
    CHUNK_SIZE,
    _get_embeddings,
    clean_text,
    chunk_text,
    extract_text_from_file,
)

SOURCE_FILE = "top_10 north_south.pdf"
TENANT_ID = "spiritual"

import argparse as _argparse

_PARSER = _argparse.ArgumentParser(description="Final per-temple storage into source_chunks for a PDF.")
_PARSER.add_argument("--source_file", default=SOURCE_FILE)
_PARSER.add_argument("--tenant_id", default=TENANT_ID)
_PARSER.add_argument("--no_delete", action="store_true", help="Do not delete existing source_chunks for the tenant before ingesting.")
_ARGS = _PARSER.parse_args()

TOPIC_PREFIXES = [
    "Primary Deity & Sampradaya",
    "Temple History & Architectural Significance",
    "Darshan Timings",
    "Aarti & Seva Timings",
    "Transport / Transit (Nearest Airport)",
    "Transport / Transit (Nearest Railway Station)",
    "Transport / Transit (Road & Bus Connectivity)",
    "Local Vehicles for Nearby Sightseeing",
    "Nearby Places to Visit",
    "Accommodations Near Temple (Govt / Trust / Private)",
    "Prasad Availability & Details",
    "Official Website URL",
    "Data Sources Used",
]

TEMPLE_BLOCK_RE = re.compile(r"^(?P<name>.+?)[ \t]+(?:South|North)[ \t]+Top[ \t]+\d+[ \t]*/[ \t]*\d+[ \t]*$", re.M)


def clean_body(raw: str) -> str:
    lines = []
    for ln in raw.split("\n"):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("|") or s.strip("|- ").startswith("---") or set(s) <= set("|- "):
            continue
        lines.append(s)
    body = " ".join(lines)
    body = clean_text(body)
    return body.strip()


def build_rows(text: str):
    matches = list(TEMPLE_BLOCK_RE.finditer(text))
    rows = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        temple = m.group("name").strip()
        block = text[m.end():end]
        lines = [ln for ln in block.split("\n") if ln.strip()]
        sections = []
        current_topic = None
        current_lines = []
        for ln in lines:
            stripped = ln.strip()
            hit = None
            for tp in TOPIC_PREFIXES:
                if stripped.startswith(tp):
                    hit = tp
                    break
            if hit is not None:
                if current_topic is not None:
                    sections.append((current_topic, "\n".join(current_lines).strip()))
                current_topic = hit
                current_lines = []
            if current_topic is not None:
                current_lines.append(stripped)
        if current_topic is not None:
            sections.append((current_topic, "\n".join(current_lines).strip()))

        for topic, body in sections:
            body = clean_body(body)
            if not body:
                continue
            chunks = chunk_text(body) if len(body) > CHUNK_SIZE else [body]
            for c in chunks:
                c = c.strip()
                if c:
                    rows.append({
                        "source_file": SOURCE_FILE,
                        "name": temple,
                        "content_heading": topic,
                        "chunks": [c],
                        "tenant_id": TENANT_ID,
                    })
    return rows


def main() -> int:
    global SOURCE_FILE, TENANT_ID
    SOURCE_FILE = str(_ARGS.source_file)
    TENANT_ID = str(_ARGS.tenant_id)

    database = get_database()
    initialize_indexes(database)
    if not _ARGS.no_delete:
        deleted = database["source_chunks"].delete_many({"tenant_id": TENANT_ID})
        print("DELETED spiritual source_chunks:", deleted.deleted_count)
    else:
        deleted = None
        print("NO_DELETE set - skipping delete")

    text = clean_text(extract_text_from_file(SOURCE_FILE))
    rows = build_rows(text)

    embs = _get_embeddings([r["chunks"][0] for r in rows])
    repo = Repository("source_chunks")
    inserted = []
    for r, vec in zip(rows, embs):
        r["embedding"] = np.asarray(vec, dtype="float32").tobytes()
        inserted.append(repo.insert(r))

    print("INGESTED_ROWS:", len(inserted))
    for r in inserted:
        print("ROW:", r.get("name"), "||", r.get("content_heading"), "||", str(r.get("chunks"))[:150])
    print("TOTAL source_chunks now:", database["source_chunks"].count_documents({}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
