"""Store Sapta_Puri_Part1_Ayodhya_Mathura_Haridwar (1).pdf into source_chunks
in per-entity format: name = city (Ayodhya / Mathura / Haridwar),
content_heading = topic, chunks = topic body.

The PDF is table-structured, so the parser is table-driven rather than
line-driven: every content page renders each topic as its own table whose first
row is the topic heading, followed by (label, value) field rows - the label cell
already contains the full wrapped label, so nothing gets interleaved. The
per-city "Major Temples & Darshan Timings" sub-table is a 4-column table and is
emitted as one row per temple. Plain lines are only used for the city header;
page header/footer/intro lines are dropped.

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

SOURCE_FILE = "Sapta_Puri_Part1_Ayodhya_Mathura_Haridwar (1).pdf"
TENANT_ID = "spiritual"

# Canonical form for headings that are rendered in ALL CAPS in the PDF.
HEADING_ALIASES = {
    "TEMPLE OPENING / CLOSING TIMINGS & AARTI SCHEDULE":
        "Temple Opening / Closing Timings & Aarti Schedule",
}
TEMPLE_TABLE_HEADER = ["Temple / Site", "Deity / Significance",
                       "Daily Darshan / Aarti Timing", "Booking, Access Notes & Source"]
TEMPLE_TABLE_TOPIC = "Major Temples & Darshan Timings"

CITY_RE = re.compile(r"^Sapta Puri Pilgrimage Guide\s*\|\s*(?P<city>.+?)\s+\d+\s+major sites$")
SKIP_PREFIXES = ("SAPTA PURI PILGRIMAGE GUIDE", "Compiled 2026-12-02")


def cell_text(cell) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", str(cell)).strip()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _emit(rows: list, city: str, heading: str, body: list):
    text = clean_text(" ".join(p for p in body if p))
    if not heading or not text or not city:
        return
    chunks = chunk_text(text) if len(text) > CHUNK_SIZE else [text]
    for c in chunks:
        c = c.strip()
        if not c:
            continue
        rows.append({
            "source_file": SOURCE_FILE,
            "name": city,
            "content_heading": heading,
            "chunks": [c],
            "tenant_id": TENANT_ID,
        })


def build_rows(pdf_path: str, verbose: bool = False):
    import pdfplumber

    rows = []
    city = None
    unhandled = []

    with pdfplumber.open(pdf_path) as pdf:
        for page_no, page in enumerate(pdf.pages):
            # --- plain lines: city header + header/footer/intro drops --------
            for raw in (page.extract_text() or "").splitlines():
                line = _norm(raw)
                if not line or line.startswith(SKIP_PREFIXES):
                    continue
                m = CITY_RE.match(line)
                if m:
                    city = _norm(m.group("city"))
                    continue
                if city is not None:
                    unhandled.append((page_no, line))

            # --- tables: every content block --------------------------------
            for table in (page.extract_tables() or []):
                if not table:
                    continue
                header = [cell_text(c) for c in table[0]]
                ncols = len(table[0])

                if ncols == 4 and header == TEMPLE_TABLE_HEADER:
                    for row in table[1:]:
                        cells = [cell_text(c) for c in row]
                        cells += [""] * (4 - len(cells))
                        temple, deity, timing, notes = cells[:4]
                        parts = [temple] if temple else []
                        if deity:
                            parts.append(f"Deity/Significance: {deity}")
                        if timing:
                            parts.append(f"Daily Darshan/Aarti: {timing}")
                        if notes:
                            parts.append(f"Access/Notes: {notes}")
                        if parts:
                            _emit(rows, city, TEMPLE_TABLE_TOPIC, [" — ".join(parts)])
                    continue

                if ncols == 1:
                    heading = HEADING_ALIASES.get(header[0], header[0])
                    body = [cell_text(r[0]) for r in table[1:]]
                    _emit(rows, city, heading, body)
                    continue

                # 2-column field table: first row is the topic heading
                if header and not header[1]:
                    heading = HEADING_ALIASES.get(header[0], header[0])
                    body = []
                    for row in table[1:]:
                        cells = [cell_text(c) for c in row]
                        label = cells[0] if cells else ""
                        value = cells[1] if len(cells) > 1 else ""
                        body.append(f"{label} {value}".strip())
                    _emit(rows, city, heading, body)
                    continue

                # fallback: continuation of whatever is open -> attach to a
                # generic heading so no text is silently dropped
                body = [" ".join(cell_text(c) for c in row) for row in table]
                _emit(rows, city, "Additional Details", body)

    if verbose and unhandled:
        print("UNHANDLED LINES (review):", len(unhandled))
        for p, line in unhandled:
            print(f"   p{p}: {line[:120]}")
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

    rows = build_rows(args.pdf, verbose=args.dry_run)
    print("ROWS:", len(rows))
    cities = sorted({r["name"] for r in rows})
    print("CITIES:", len(cities), "->", ", ".join(cities))
    for r in rows:
        print("ROW:", r["name"], "||", r["content_heading"], "||", r["chunks"][0][:170])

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
