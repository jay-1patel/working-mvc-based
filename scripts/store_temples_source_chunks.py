"""Store top_10 north_south.pdf into source_chunks in per-temple format:
name = temple name, content_heading = topic, chunks = topic body text."""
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

TOPICS = [
    ("Primary Deity & Sampradaya", re.compile(r"Primary Deity &\s*Sampradaya", re.I)),
    ("Temple History & Architectural Significance", re.compile(r"Temple History & Architectural Significance", re.I)),
    ("Darshan Timings", re.compile(r"Darshan Timings", re.I)),
    ("Aarti & Seva Timings", re.compile(r"Aarti & Seva Timings", re.I)),
    ("Transport / Transit (Nearest Airport)", re.compile(r"Transport / Transit\s*\(Nearest Airport\)", re.I)),
    ("Transport / Transit (Nearest Railway Station)", re.compile(r"Transport / Transit\s*\(Nearest Railway Station\)", re.I)),
    ("Transport / Transit (Road & Bus Connectivity)", re.compile(r"Transport / Transit \(Road & Bus Connectivity\)", re.I)),
    ("Local Vehicles for Nearby Sightseeing", re.compile(r"Local Vehicles for Nearby\s*Sightseeing", re.I)),
    ("Nearby Places to Visit", re.compile(r"Nearby Places to Visit", re.I)),
    ("Accommodations Near Temple (Govt / Trust / Private)", re.compile(r"Accommodations Near\s*Temple", re.I)),
    ("Prasad Availability & Details", re.compile(r"Prasad Availability &", re.I)),
    ("Official Website URL", re.compile(r"Official Website URL", re.I)),
    ("Data Sources Used", re.compile(r"Data Sources Used", re.I)),
]

TEMPLE_BLOCK_RE = re.compile(r"^(?P<name>.+?)[ \t]+(?:South|North)[ \t]+Top[ \t]+\d+[ \t]*/[ \t]*\d+[ \t]*$", re.M)


def build_rows(text: str):
    blocks = []
    matches = list(TEMPLE_BLOCK_RE.finditer(text))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        blocks.append((m.group(1).strip(), text[m.end():end]))
    rows = []
    for temple, block in blocks:
        found = []
        for topic, rx in TOPICS:
            m = rx.search(block)
            if not m:
                continue
            found.append((m.start(), m.end(), topic))
        found.sort(key=lambda x: x[0])
        for i, (s, e, topic) in enumerate(found):
            body_end = found[i + 1][0] if i + 1 < len(found) else len(block)
            body = block[e:body_end].strip()
            body = clean_text(body)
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
    database = get_database()
    initialize_indexes(database)

    # Clean slate for the spiritual tenant before re-ingesting in the new format.
    deleted = database["source_chunks"].delete_many({"tenant_id": TENANT_ID})
    print("DELETED spiritual source_chunks:", deleted.deleted_count)

    text = clean_text(extract_text_from_file(SOURCE_FILE))
    rows = build_rows(text)

    embs = _get_embeddings([r["chunks"][0] for r in rows])
    repo = Repository("source_chunks")
    inserted = []
    for r, vec in zip(rows, embs):
        r["embedding"] = np.asarray(vec, dtype="float32").tobytes()
        inserted.append(repo.insert(r))

    print("INGESTED_ROWS:", len(inserted))
    for r in inserted[:25]:
        print("ROW:", r.get("name"), "|", r.get("content_heading"), "|", str(r.get("chunks"))[:160])
    total = database["source_chunks"].count_documents({})
    print("TOTAL source_chunks now:", total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
