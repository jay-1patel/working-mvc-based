"""Store the 12 Jyotirlingas pilgrimage PDF into source_chunks in per-temple format:
name = temple, content_heading = topic, chunks = topic body only.
Supports --dry_run to print rows without inserting."""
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

SOURCE_FILE = "12_Jyotirlingas_Pilgrimage_Directory.pdf"
TENANT_ID = "spiritual"

TOPICS = [
    ("Official Website URL", re.compile(r"^Official\s+Website\s+URL", re.I)),
    ("Region / State / District / City", re.compile(r"^Region\b.*", re.I)),
    ("Jyotirlinga Temple History", re.compile(r"^Jyotirlinga\s+Temple\s+History", re.I)),
    ("Darshan & Aarti Timings", re.compile(r"^Darshan\s*&\s*Aarti\s*Timings", re.I)),
    ("Safety & Temple Services", re.compile(r"^Safety\s*&\s*Temple\s*Services", re.I)),
    ("Senior Citizen Facilities", re.compile(r"^Senior\s+Citizen\s+Facilities", re.I)),
    ("How to Reach", re.compile(r"^How\s+to\s+Reach", re.I)),
    ("Local Vehicles for Nearby Sightseeing", re.compile(r"^Local\s+Vehicles\s+for\s+Sightseeing", re.I)),
    ("Nearby Places to Visit", re.compile(r"^Nearby\s+Places\s+to\s+Visit", re.I)),
    ("Nearby Accommodations", re.compile(r"^Nearby\s+Accommodations", re.I)),
    ("Prasad Availability Mode", re.compile(r"^Prasad\s+Availability\s+Mode", re.I)),
    ("Official Online Prasad Portal", re.compile(r"^Official\s+Online\s+Prasad\s+Portal", re.I)),
    ("Prasad Details & Price (INR)", re.compile(r"^Prasad\s+Details\s*&\s*Price", re.I)),
    ("Data Sources Used", re.compile(r"^Data\s+Sources\s+Used", re.I)),
    ("Temple History (Puranic Legend)", re.compile(r"^Puranic\s+Legend", re.I)),
]

TEMPLE_RE = re.compile(r"(?P<temple>.*?)\s+Entry\s+\d+\s*/\s*\d+", re.I)


def norm_line(s: str) -> str:
    s = re.sub(r"\s*\|\s*", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if set(s) <= set("-"):
        return None
    return s


def clean_body(lines: list, heading: str) -> str:
    parts = []
    for ln in lines:
        s = ln.strip()
        if not s or set(s) <= set("-"):
            continue
        s = re.sub(r"^•\s*", "", s)
        if s:
            parts.append(s)
    body = clean_text(" ".join(parts))
    if heading:
        hm = re.match(heading, body, re.I)
        if hm:
            body = body[hm.end():].strip()
    return body.strip()


def build_rows(text: str):
    matches = list(TEMPLE_RE.finditer(text))
    rows = []
    seen = set()
    for mi, m in enumerate(matches):
        temple = re.sub(r"\s+", " ", m.group("temple")).strip()
        block_start = m.start()
        block_end = matches[mi + 1].start() if mi + 1 < len(matches) else len(text)
        block = text[block_start:block_end]
        lines = block.split("\n")
        current_topic = None
        current_lines = []
        current_heading = None

        def flush():
            nonlocal current_topic, current_lines, current_heading
            if current_topic is None:
                current_lines = []
                return
            body = clean_body(current_lines, current_heading)
            topic_now = current_topic
            current_topic = None
            current_lines = []
            current_heading = None
            if not body:
                return
            key = (temple, topic_now)
            if key in seen:
                return
            seen.add(key)
            rows.append({
                "source_file": SOURCE_FILE,
                "name": temple,
                "content_heading": topic_now,
                "chunks": [body],
                "tenant_id": TENANT_ID,
            })

        for ln in lines:
            s = norm_line(ln)
            if not s:
                continue
            if TEMPLE_RE.match(s) or TEMPLE_RE.match(ln.strip()):
                flush()
                continue
            if re.match(r"^(Contents|Part|Compiled|Page \d)", s, re.I):
                flush()
                continue
            hit = None
            hit_m = None
            for tp, rx in TOPICS:
                mm = rx.match(s)
                if mm:
                    hit = tp
                    hit_m = mm
                    break
            if hit is not None:
                flush()
                heading_phrase = s[: hit_m.end()].strip()
                rest = s[hit_m.end():].strip()
                if "•" in rest:
                    rest = rest.split("•", 1)[1].strip()
                current_topic = hit
                current_heading = heading_phrase
                current_lines = [rest] if rest else []
                continue
            if current_topic is not None:
                current_lines.append(s)
        flush()
    return rows


if __name__ == "__main__":
    import argparse
    _p = argparse.ArgumentParser()
    _p.add_argument("--source_file", default=SOURCE_FILE)
    _p.add_argument("--tenant_id", default=TENANT_ID)
    _p.add_argument("--dry_run", action="store_true")
    _a = _p.parse_args()
    SOURCE_FILE = _a.source_file
    TENANT_ID = _a.tenant_id

    text = clean_text(extract_text_from_file(SOURCE_FILE))
    rows = build_rows(text)

    if _a.dry_run:
        print("ROWS:", len(rows))
        for r in rows:
            print("ROW:", r["name"], "||", r["content_heading"], "||", str(r["chunks"])[:200])
        raise SystemExit(0)

    database = get_database()
    initialize_indexes(database)
    deleted = database["source_chunks"].delete_many({"tenant_id": TENANT_ID})
    print("DELETED source_chunks for tenant:", TENANT_ID, "->", deleted.deleted_count)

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
    raise SystemExit(0)
