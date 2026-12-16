"""Ingest a PDF (or raw text) into the source_chunks collection in canonical format:
source_file, name, content_heading, chunks, embedding, tenant_id.

Content heading strategy: split the document into sections using markdown-style
headings (#..###) when present, else paragraph breaks; each chunk inherits the
enclosing heading as its content_heading (e.g. "Holy Bathing", "Temple Darshan and Arti",
"History", "Nearby Places"), falling back to "general" when no heading exists.

PDFs are read via text extraction (pdfplumber for .pdf) — the LLM cannot read PDF
bytes directly, which is why "[PDF 1] ERROR: Cannot read ... (this model does not support
pdf input)" occurred before.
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
    chunk_by_sections,
    chunk_text,
    extract_text_from_file,
)


def split_sections(text: str):
    """Return list of (content_heading, body_text) tuples."""
    header_pattern = re.compile(r"^#{1,3}\s+.+$", re.MULTILINE)
    if header_pattern.search(text):
        parts = re.split(r"(?m)(?=^#{1,3}\s+.+$)", text)
    else:
        parts = re.split(r"\n{2,}", text)
    sections = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"^#{1,3}\s+(.+)$", p, re.MULTILINE)
        heading = m.group(1).strip() if m else None
        sections.append((heading, p))
    return sections


def ingest(source_file: str, name: str, tenant_id: str, text: str = None) -> dict:
    if text is None:
        text = extract_text_from_file(str(source_file))
    text = clean_text(text)
    if not text.strip():
        return {"ok": False, "error": "No text extracted"}

    source_file = str(source_file)
    name = str(name or source_file)
    from kb.services.pdf_evidence import pdf_sections

    pages = pdf_sections(text)
    sections = pages or [(None, heading, body) for heading, body in split_sections(text)]
    rows = []
    for page, heading, body in sections:
        chunks = chunk_text(body) if len(body) > CHUNK_SIZE else [body]
        if not chunks:
            chunks = [body] if body.strip() else []
        content_heading = (heading or "general").strip()
        for c in chunks:
            c = c.strip()
            if not c:
                continue
            rows.append({
                "source_file": source_file,
                "name": name,
                "content_heading": content_heading,
                **({"page": page} if page is not None else {}),
                "chunks": [c],
                "tenant_id": tenant_id,
            })

    if not rows:
        return {"ok": False, "error": "No chunks produced"}

    embs = _get_embeddings([r["chunks"][0] for r in rows])
    for r, vec in zip(rows, embs):
        r["embedding"] = np.asarray(vec, dtype="float32").tobytes()

    repo = Repository("source_chunks")
    inserted = [repo.insert(r) for r in rows]
    return {
        "ok": True,
        "source_file": source_file,
        "name": name,
        "tenant_id": tenant_id,
        "inserted": len(inserted),
        "headings": [r["content_heading"] for r in rows][:40],
        "sample": inserted[0],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest a PDF into source_chunks.")
    parser.add_argument("--source_file", required=True, help="Path/filename of the PDF.")
    parser.add_argument("--name", default=None, help="Top-level entity name (temple/mela/product).")
    parser.add_argument("--tenant_id", default="spiritual", help="Tenant slug/id to scope the insert.")
    parser.add_argument("--text", default=None, help="Optional pre-extracted text to skip extraction.")
    args = parser.parse_args()

    database = get_database()
    initialize_indexes(database)
    result = ingest(args.source_file, args.name, args.tenant_id, text=args.text)
    print("INGEST_RESULT:" + str(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
