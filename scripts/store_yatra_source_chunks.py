"""Store Yatra_Dossiers.pdf into source_chunks in per-entity format:
name = yatra (Amarnath / Kanwar / Kailash Mansarovar / Shirdi Sai),
content_heading = topic (the 8 dossier sections + "Route Stages"),
chunks = topic body.

The PDF has two layouts:
  * section pages: 2-column field tables (label column x<163, value column
    x>=165). Labels wrap across several visual lines while the value flows
    underneath, so lines are emitted in reading order (left word then right
    word), which keeps every label and value intact;
  * route pages: a 5-column route-stages table (column starts x=37/153/280/
    348/411). Visual lines are grouped into rows by vertical gap (>=12pt) and
    each row is re-joined column by column, so a stage reads as
    corridor | camp | altitude | distance | facilities.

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

SOURCE_FILE = "Yatra_Dossiers.pdf"
TENANT_ID = "spiritual"

SECTIONS = [
    "1. Basic Identification & Geography",
    "2. History & Mythological Significance",
    "3. Schedule, Permits, Registration & Medical Fitness Rules",
    "4. Rituals, Types Of Yatra & Key Events",
    "5. Transport & Transit (How To Reach & Route Mobility)",
    "6. Named Accommodations & Base Camps",
    "7. Safety, Lost & Found, Police Stations & Emergency Helplines",
    "8. Data Sources Used",
]
ROUTE_TOPIC = "Route Stages"

SKIP_PREFIXES = ("YATRA DOSSIERS", "Compiled 30 Nov 2026")
DOSSIER_TITLE_RE = re.compile(r"^(?P<yatra>.+?) — A-to-Z Verified Yatra Dossier$")
ROUTE_HEADER_PREFIX = "Route Corridor /"
ROUTE_CONTINUED_PREFIX = "Route Stages (continued)"
ROUTE_COL_STARTS = (37, 153, 280, 348, 411)   # word x0 boundaries per column
ROUTE_MIN_X = 36.0     # table text never starts left of this; prose/notes do
ROUTE_ROW_GAP = 12.0   # visual gap (pt) that separates two table rows
Y_TOL = 4.0            # max top-delta for words of the same visual line


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _visual_lines(page):
    """Yield (top, [words]) groups sorted top->x0."""
    words = page.extract_words() or []
    groups = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if groups and w["top"] - groups[-1][0] <= Y_TOL:
            groups[-1][1].append(w)
        else:
            groups.append([w["top"], [w]])
    for top, ws in groups:
        ws.sort(key=lambda w: w["x0"])
        yield top, ws


def _line_text(ws) -> str:
    return _norm(" ".join(w["text"] for w in ws))


def _route_row_text(visual) -> str:
    """Re-join one route-table row (several visual lines) into its 5 columns.

    Cells wrap across visual lines, so the column buckets are accumulated over
    the whole row rather than per line: corridor | camp | altitude | distance |
    facilities.
    """
    cols = [[] for _ in ROUTE_COL_STARTS]
    for _, ws in visual:
        for w in ws:
            # allow a small tolerance: wrapped cell words ("ft", "≈") can start
            # a fraction of a point left of the nominal column start
            idx = 0
            for i, start in enumerate(ROUTE_COL_STARTS):
                if w["x0"] >= start - 4:
                    idx = i
            cols[idx].append(w["text"])
    return _norm(" | ".join(_norm(" ".join(c)) for c in cols if c))


def build_rows(pdf_path: str, verbose: bool = False):
    import pdfplumber

    rows = []
    yatra = None
    section = None
    section_body: list = []
    route_active = False
    route_rows: list = []      # list of list-of-visual-lines (one per stage)
    route_plain: list = []     # notes / prose lines around the route table

    def flush_section():
        nonlocal section, section_body
        heading, body_lines = section, section_body
        section, section_body = None, []
        if not heading or not yatra:
            return
        text = clean_text(" ".join(l for l in body_lines if l))
        if not text:
            return
        chunks = chunk_text(text) if len(text) > CHUNK_SIZE else [text]
        for c in chunks:
            c = c.strip()
            if not c:
                continue
            rows.append({
                "source_file": SOURCE_FILE,
                "name": yatra,
                "content_heading": heading,
                "chunks": [c],
                "tenant_id": TENANT_ID,
            })

    def flush_route():
        nonlocal route_active, route_rows, route_plain
        if not yatra:
            route_active, route_rows, route_plain = False, [], []
            return
        for visual in route_rows:
            text = clean_text(_route_row_text(visual))
            if text:
                rows.append({
                    "source_file": SOURCE_FILE,
                    "name": yatra,
                    "content_heading": ROUTE_TOPIC,
                    "chunks": [text],
                    "tenant_id": TENANT_ID,
                })
        notes = clean_text(" ".join(route_plain))
        if notes:
            chunks = chunk_text(notes) if len(notes) > CHUNK_SIZE else [notes]
            for c in chunks:
                c = c.strip()
                if c:
                    rows.append({
                        "source_file": SOURCE_FILE,
                        "name": yatra,
                        "content_heading": ROUTE_TOPIC,
                        "chunks": [c],
                        "tenant_id": TENANT_ID,
                    })
        route_active, route_rows, route_plain = False, [], []

    def flush_all():
        flush_section()
        flush_route()

    with pdfplumber.open(pdf_path) as pdf:
        for page_no, page in enumerate(pdf.pages):
            prev_top = None
            for top, ws in _visual_lines(page):
                text = _line_text(ws)
                if not text or text.startswith(SKIP_PREFIXES):
                    prev_top = top
                    continue

                m = DOSSIER_TITLE_RE.match(text)
                if m:
                    flush_all()
                    yatra = _norm(m.group("yatra"))
                    prev_top = top
                    continue

                if text in SECTIONS:
                    flush_section()
                    section = text
                    route_active = False
                    prev_top = top
                    continue

                if text.startswith(ROUTE_CONTINUED_PREFIX):
                    prev_top = top
                    continue

                if text.startswith(ROUTE_HEADER_PREFIX):
                    flush_section()
                    route_active = True
                    route_rows, route_plain = [], []
                    prev_top = top
                    continue

                if route_active:
                    min_x = ws[0]["x0"]
                    if min_x >= ROUTE_MIN_X:
                        if (route_rows and prev_top is not None
                                and top - prev_top >= ROUTE_ROW_GAP):
                            route_rows.append([])
                        if not route_rows:
                            route_rows.append([])
                        route_rows[-1].append((top, ws))
                    else:
                        route_plain.append(text)
                    prev_top = top
                    continue

                if section is not None:
                    section_body.append(text)
                prev_top = top
            # page boundary: route rows must not swallow the next page
            if route_active and page_no + 1 < len(pdf.pages):
                nxt = _visual_lines(pdf.pages[page_no + 1])
                first = next(nxt, None)
                if first is None or first[1][0]["x0"] < ROUTE_MIN_X:
                    flush_route()
        flush_all()

    if verbose:
        print("YATRAS:", sorted({r["name"] for r in rows}))
        for y in sorted({r["name"] for r in rows}):
            topics = [t for t in dict.fromkeys(
                r["content_heading"] for r in rows if r["name"] == y)]
            print(f"  {y}: {sum(1 for r in rows if r['name'] == y)} rows / "
                  f"{len(topics)} topics -> {', '.join(topics)}")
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

    rows = build_rows(args.pdf, verbose=True)
    print("ROWS:", len(rows))
    for r in rows:
        print("ROW:", r["name"], "||", r["content_heading"], "||",
              r["chunks"][0][:170])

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
    print("TOTAL source_chunks now:",
          database["source_chunks"].count_documents({}), "(was", before, ")")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
