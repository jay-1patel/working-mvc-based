"""Store chardham-1.pdf (Char Dham yatra directory) into source_chunks in
per-temple format: name = temple, content_heading = topic, chunks = topic body.

The PDF is a 2-column table (label column x<145, value column x>=145), so the
generic flat-text extractor is not enough: wrapped labels ("Temple History &" /
"Significance") are interleaved with value text. This parser splits words by
column, re-joins wrapped labels, then emits one row per (temple, topic).

APPEND ONLY - existing source_chunks rows are never deleted.
Supports --dry_run to print rows without inserting.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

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
)

SOURCE_FILE = "chardham-1.pdf"
TENANT_ID = "spiritual"

# --- layout constants (measured from the PDF) --------------------------------
LABEL_MAX_X = 145.0   # label column words start at x=38..140, values at x>=145.7
Y_TOL = 4.0           # max top-delta for label/value words of the same row

# Detected label text (as re-joined from the label column) -> canonical topic.
TOPIC_LABELS = {
    "CIRCUIT & DIRECTION": "Circuit & Direction / State, District & Town/Village",
    "PRIMARY DEITY & ALTITUDE (IN METERS/FEET)": "Primary Deity & Altitude (metres/feet)",
    "Official Website URL": "Official Website URL",
    "Temple History & Significance": "Temple History & Significance",
    "Opening/Closing Dates &": "Opening/Closing Dates & Seasonal Dates",
    "Darshan/Aarti Timings": "Darshan & Aarti Timings",
    "Transit — Nearest Airport & Heli-Services": "Transit — Nearest Airport & Heli-Services",
    "Transit — Nearest Railway Stations": "Transit — Nearest Railway Stations",
    "Transit — Road, Highway & Bus Connectivity": "Transit — Road, Highway & Bus Connectivity",
    "Local Vehicles for Temple & Nearby Sightseeing": "Local Vehicles for Temple & Nearby Sightseeing",
    "Nearby Places to Visit (with Distances)": "Nearby Places to Visit (with Distances)",
    "Accommodations — Government & Temple Trust Stays (Exact Names)": "Accommodations — Government & Temple Trust Stays",
    "Accommodations — Ashrams & Dharamshalas (Exact Names)": "Accommodations — Ashrams & Dharamshalas",
    "Accommodations — Private Hotels, Lodges & Camps (Exact Names)": "Accommodations — Private Hotels, Lodges & Camps",
    "Prasad Availability & Details": "Prasad Availability & Details",
    "Mandatory Registration / Permits & Pilgrim Advisories": "Mandatory Registration / Permits & Pilgrim Advisories",
    "Safety & Pilgrim Services Provided": "Safety & Pilgrim Services Provided",
    "Data Sources Used": "Data Sources Used",
}

# Body parts that are actually column labels, not content.
BODY_NOISE = {"STATE, DISTRICT & TOWN/VILLAGE"}
# Canonical topics whose body starts with text that belongs to the topic name.
BODY_STRIP_PREFIX = {
    "Opening/Closing Dates & Seasonal Dates": "Seasonal Dates",
}

ENTRY_RE = re.compile(r"^Entry\s+\d+\s*/\s*\d+$", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def match_label(text: str):
    """Return (key, exact) when `text` is a known label or a prefix of one."""
    text = _norm(text)
    if not text:
        return None, False
    prefix_hit = None
    for key in TOPIC_LABELS:
        if key == text:
            return key, True
        if key.startswith(text) and prefix_hit is None:
            prefix_hit = key
    return prefix_hit, False


def iter_rows(page):
    """Yield (left_label_text, right_value_text) per visual row of a page."""
    words = page.extract_words() or []
    groups = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if groups and w["top"] - groups[-1][0] <= Y_TOL:
            groups[-1][1].append(w)
        else:
            groups.append([w["top"], [w]])
    for _, ws in groups:
        ws.sort(key=lambda w: w["x0"])
        left = " ".join(w["text"] for w in ws if w["x0"] < LABEL_MAX_X)
        right = " ".join(w["text"] for w in ws if w["x0"] >= LABEL_MAX_X)
        yield _norm(left), _norm(right)


def finalize_body(parts: list, heading: str) -> str:
    kept = [_norm(p) for p in parts]
    kept = [p for p in kept if p and p not in BODY_NOISE]
    body = clean_text(" ".join(kept))
    body = re.sub(r"^\s*\(\s*", "(", body)
    prefix = BODY_STRIP_PREFIX.get(heading)
    if prefix and body.lower().startswith(prefix.lower()):
        body = body[len(prefix):].lstrip(" :")
    return body.strip(" \t-–—,;")


def build_rows(pdf_path: str):
    import pdfplumber

    rows = []
    temple = None
    label = None          # accumulated label-column text of the open topic
    body_parts: list = []

    def flush():
        nonlocal label, body_parts
        if label is None:
            body_parts = []
            return
        key = label if label in TOPIC_LABELS else next(
            (k for k in TOPIC_LABELS if k.startswith(label)), None)
        heading = TOPIC_LABELS.get(key) if key else None
        body = finalize_body(body_parts, heading) if heading else ""
        label = None
        body_parts = []
        if not heading or not body or not temple:
            return
        chunks = chunk_text(body) if len(body) > CHUNK_SIZE else [body]
        for c in chunks:
            c = c.strip()
            if not c:
                continue
            rows.append({
                "source_file": SOURCE_FILE,
                "name": temple,
                "content_heading": heading,
                "chunks": [c],
                "tenant_id": TENANT_ID,
            })

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for left, right in iter_rows(page):
                if left.startswith("INDIA") or left.startswith("Prepared "):
                    continue
                if ENTRY_RE.match(right):
                    flush()
                    temple = left
                    continue
                if label is None:
                    key, _ = match_label(left)
                    if key:
                        label = left
                        body_parts = [right] if right else []
                    continue  # no open topic -> drop preamble/TOC lines
                cand = f"{label} {left}" if left else label
                key, _ = match_label(cand)
                if key:
                    label = cand
                    if right:
                        body_parts.append(right)
                    continue
                new_key, _ = match_label(left)
                if new_key:
                    flush()
                    label = left
                    body_parts = [right] if right else []
                    continue
                # plain body line (full-width value text)
                for part in (left, right):
                    if part:
                        body_parts.append(part)
        flush()
    return rows


def main() -> int:
    global SOURCE_FILE, TENANT_ID
    ap = argparse.ArgumentParser()
    ap.add_argument("--source_file", default=SOURCE_FILE)
    ap.add_argument("--tenant_id", default=TENANT_ID)
    ap.add_argument("--pdf", default=str(REPO / SOURCE_FILE))
    ap.add_argument("--dry_run", action="store_true")
    args = ap.parse_args()

    SOURCE_FILE = args.source_file
    TENANT_ID = args.tenant_id

    rows = build_rows(args.pdf)
    print("ROWS:", len(rows))
    temples = sorted({r["name"] for r in rows})
    print("TEMPLES:", len(temples), "->", ", ".join(temples))
    for r in rows:
        print("ROW:", r["name"], "||", r["content_heading"], "||", r["chunks"][0][:160])

    if args.dry_run:
        print("DRY_RUN - nothing inserted")
        return 0

    database = get_database()
    initialize_indexes(database)
    before = database["source_chunks"].count_documents({})

    embs = _get_embeddings([r["chunks"][0] for r in rows])
    repo = Repository("source_chunks")
    inserted = []
    for r, vec in zip(rows, embs):
        r["embedding"] = np.asarray(vec, dtype="float32").tobytes()
        inserted.append(repo.insert(r))

    print("INGESTED_ROWS:", len(inserted))
    print("TOTAL source_chunks now:", database["source_chunks"].count_documents({}), "(was", before, ")")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
