"""Store Mela-1.pdf into source_chunks in per-entity format:
name = mela (Ardha Kumbh / Purna Kumbh / Magh / Pushkar / Sonepur /
Ambubachi / Bhavnath / Nauchandi), content_heading = topic, chunks = body.

The PDF is table-structured, so the parser is table-driven:
  * every numbered section renders as its own 2-column table whose first row
    is the section heading (value cell empty), followed by (label, value)
    field rows - the label cell already holds the full wrapped label;
  * tables whose first row already carries a value (e.g. "Lost & Found
    Helplines", "Entry Rules...", "Pilgrim Amenities") are continuations of the
    open section and are appended to it;
  * the 7-column "KEY DATES & SNAN / RITUAL SCHEDULE" table is emitted as one
    row per date entry (edition | host | tithi | date | day | type | notes).

Plain lines are used only for the mela header and for prose that sits outside
any table region (the per-mela intro blurb); page header/footer/TOC lines are
dropped.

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

SOURCE_FILE = "Mela-1.pdf"
TENANT_ID = "spiritual"

KEY_DATES_TOPIC = "Key Dates & Snan / Ritual Schedule"
KEY_DATES_PREFIX = "KEY DATES"

MELA_HEADER_RE = re.compile(r"^MELA DOSSIERS\s+[—-]\s+A-TO-Z VERIFIED\s+(?P<mela>\S.*)$")
DOSSIER_TITLE_RE = re.compile(
    r"^(?P<mela>.+?)\s+[—-]\s+A-to-Z Verified Mela Dossier(?:\s+\d+\s+sections?)?$")
SKIP_PREFIXES = ("MELA DOSSIERS", "Compiled 30 Nov 2026", "Contents")


def cell_text(cell) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", str(cell)).strip()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _visual_lines(page):
    """Yield (top, text) for each visual line of the page, in reading order."""
    words = page.extract_words() or []
    groups = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if groups and w["top"] - groups[-1][0] <= 4:
            groups[-1][1].append(w)
        else:
            groups.append([w["top"], [w]])
    for top, ws in groups:
        yield top, _norm(" ".join(w["text"] for w in sorted(ws, key=lambda w: w["x0"])))


def build_rows(pdf_path: str, verbose: bool = False):
    import pdfplumber

    rows = []
    mela = None
    topic = None
    body: list = []
    intro: list = []        # prose seen before the first section of a mela

    def flush():
        nonlocal topic, body
        heading, parts = topic, body
        topic, body = None, []
        text = clean_text(" ".join(p for p in parts if p)) if parts else ""
        if not heading or not text or not mela:
            return
        chunks = chunk_text(text) if len(text) > CHUNK_SIZE else [text]
        for c in chunks:
            c = c.strip()
            if not c:
                continue
            rows.append({
                "source_file": SOURCE_FILE,
                "name": mela,
                "content_heading": heading,
                "chunks": [c],
                "tenant_id": TENANT_ID,
            })

    def set_mela(name: str):
        nonlocal mela, intro
        name = _norm(name)
        if name == mela:
            return
        flush()
        mela = name
        intro = []

    def start_topic(heading: str):
        nonlocal topic, body, intro
        flush()
        topic = _norm(heading)
        body = list(intro) if intro else []
        intro = []

    def emit_key_dates(table):
        flush()
        for r in table[2:]:
            cells = [cell_text(c) for c in r]
            cells += [""] * (7 - len(cells))
            text = clean_text(" | ".join(c for c in cells[:7] if c))
            if not text:
                continue
            rows.append({
                "source_file": SOURCE_FILE,
                "name": mela,
                "content_heading": KEY_DATES_TOPIC,
                "chunks": [text],
                "tenant_id": TENANT_ID,
            })

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            # table regions, so prose outside them can be recognised
            regions = [t.bbox for t in page.find_tables()]

            def in_table(top: float) -> bool:
                return any(b[1] - 1 <= top <= b[3] + 1 for b in regions)

            for raw_top, raw_line in _visual_lines(page):
                line = _norm(raw_line)
                if not line or line.startswith(SKIP_PREFIXES):
                    continue
                m = MELA_HEADER_RE.match(line) or DOSSIER_TITLE_RE.match(line)
                if m:
                    set_mela(m.group("mela"))
                    continue
                if mela is None:
                    continue  # title page / TOC
                # keep only prose outside every table region
                if in_table(raw_top):
                    continue
                if topic is None:
                    intro.append(line)
                else:
                    body.append(line)

            for table in (page.extract_tables() or []):
                if not table or not any(
                        any((c or "").strip() for c in r) for r in table):
                    continue
                header = [cell_text(c) for c in table[0]]
                ncols = len(table[0])

                if ncols == 7 and header and header[0].startswith(KEY_DATES_PREFIX):
                    emit_key_dates(table)
                    continue

                if ncols == 2:
                    first_label, first_value = header[0], (header[1] if len(header) > 1 else "")
                    if not first_value:
                        # first row is the section heading
                        start_topic(first_label)
                        field_rows = table[1:]
                    else:
                        # continuation of the open section (or its own block
                        # when no section is open yet)
                        if topic is None:
                            start_topic(first_label)
                            field_rows = table[1:]
                        else:
                            field_rows = table
                    for r in field_rows:
                        cells = [cell_text(c) for c in r]
                        label = cells[0] if cells else ""
                        value = cells[1] if len(cells) > 1 else ""
                        line = f"{label} {value}".strip()
                        if line:
                            body.append(line)
                    continue

                # any other shape: keep the text instead of dropping it
                for r in table:
                    line = _norm(" ".join(cell_text(c) for c in r))
                    if line:
                        body.append(line)
        flush()

    if verbose:
        print("MELAS:", sorted({r["name"] for r in rows}))
        for m in sorted({r["name"] for r in rows}):
            topics = list(dict.fromkeys(
                r["content_heading"] for r in rows if r["name"] == m))
            print(f"  {m}: {sum(1 for r in rows if r['name'] == m)} rows / "
                  f"{len(topics)} topics")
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
