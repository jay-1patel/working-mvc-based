"""Entity structure of knowledge-base documents, derived from each tenant's own data.

A multi-entity document is one whose contents list names sections that reappear
later as headings. At ingestion it is stored as one row per entity section
(title + tags = the section heading, source = the uploaded file), so retrieval
can keep one entity's chunks apart from another's. The entity catalogue used
at answer time is read from the tenant's own KB titles/tags; nothing here names
a tenant, place, product or model.
"""
import json
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime
from typing import Callable, Dict, List, Optional

from db.core import get_db_context, use_mongodb
from routing.config import logger

MIN_SECTION_CHARS = 200
RUNNING_HEADER_MIN_REPEATS = 4
MIN_LOCATED_FRACTION = 0.5
MAX_SECTION_SHARE = 0.75
MAX_HEADING_WORDS = 14
TOC_MAX_LINES = 800
TOC_SEARCH_FRACTION = 0.3
CATALOG_TTL_SECONDS = 300.0
try:
    KEY_TOKEN_MAX_DF = float(os.getenv("KB_ENTITY_KEY_TOKEN_MAX_DF", "0.05"))
except ValueError:
    KEY_TOKEN_MAX_DF = 0.05

_TOC_HEADING_RE = re.compile(r"^\s*(?:table\s+of\s+contents|contents|index)\s*$", re.I)
_PAGE_MARKER_RE = re.compile(r"^\s*-{2,}\s*page\s+(\d+)\s*-{2,}\s*$", re.I)
_LEADER_RE = re.compile(r"(?:\s*\.){3,}\s*(?:page\s*)?(\d{1,4})?\s*$", re.I)
_PAGE_ONLY_RE = re.compile(r"^\s*(?:page\s*)?(\d{1,4})(?:\s+of\s+\d+)?\s*$", re.I)
_NUMBERING_RE = re.compile(
    r"^\s*(?:(?i:chapter|part|section)\s+[\w.]+\s*[—–:\-.·]?\s*"
    r"|[A-Z]{2,6}-\d{1,4}\s*[·:\-—–.]?\s*"
    r"|\d+(?:\.\d+)*\.?\s+)"
)
_HEAD_SPLIT_RE = re.compile(r"\s+[—–]\s+|\s+-\s+|\s*·\s*|\s*\(|\s*:\s+|\s*\|\s*")
_HEADER_SEGMENT_RE = re.compile(r"\s+[|—–·]\s+")
_STOPWORDS = frozenset({
    "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at", "be",
    "before", "but", "by", "can", "do", "does", "for", "from", "get", "give", "has",
    "have", "how", "i", "if", "in", "into", "is", "it", "its", "me", "more", "my",
    "near", "not", "of", "on", "or", "our", "over", "per", "please", "show", "tell",
    "than", "that", "the", "their", "there", "this", "to", "under", "us", "via", "vs",
    "was", "we", "what", "when", "where", "which", "who", "why", "will", "with",
    "you", "your",
})
# Menu topic leaves are retrieval words, not entity names. "guide" in
# "Sapta Puri Pilgrimage Guide" must not make every Guide tap name that document.
_TOPIC_KEY_STOPWORDS = frozenset({
    "guide", "darshan", "arti", "stay", "travel", "reach", "bathing",
    "calendar", "emergency", "history", "nearby", "prasad", "senior", "overview",
})


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def strip_numbering(text: str) -> str:
    return _NUMBERING_RE.sub("", str(text or ""), count=1).strip()


def entity_head(text: str) -> str:
    """The naming part of a heading: numbering and qualifiers removed."""
    raw = strip_numbering(str(text or "").strip())
    for segment in _HEAD_SPLIT_RE.split(raw):
        if segment and re.search(r"[A-Za-z]{3,}", segment):
            return segment.strip()
    return raw


def _looks_like_heading(text: str) -> bool:
    text = str(text or "").strip()
    if not text or text[0].islower() or text[0] in "•*-–—(" or text[-1] in ".,;":
        return False
    return len(text.split()) <= MAX_HEADING_WORDS


def _parse_tags(value) -> List[str]:
    if isinstance(value, list):
        tags = value
    elif value:
        try:
            tags = json.loads(value)
        except (TypeError, ValueError):
            tags = []
    else:
        tags = []
    return [str(t).strip() for t in tags if str(t or "").strip()] if isinstance(tags, list) else []


# ── ingestion: split a multi-entity document ─────────────────────────────

def _toc_entries(lines: List[str]):
    """Return (entries, body_start) for the document's contents list, or ([], None)."""
    limit = max(1, int(len(lines) * TOC_SEARCH_FRACTION))
    start = next((i for i in range(min(limit, len(lines))) if _TOC_HEADING_RE.match(lines[i])), None)
    if start is None:
        return [], None
    entries: List[dict] = []
    end = min(len(lines), start + 1 + TOC_MAX_LINES)
    i = start + 1
    while i < end:
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        marker = _PAGE_MARKER_RE.match(line)
        if marker:
            pages = [e["page"] for e in entries if e["page"] is not None]
            if pages and int(marker.group(1)) >= min(pages):
                return entries, i
            i += 1
            continue
        leader = _LEADER_RE.search(line)
        text = _LEADER_RE.sub("", line).strip() if leader else line
        if not text:
            if leader and leader.group(1) and entries and entries[-1]["page"] is None:
                entries[-1]["page"] = int(leader.group(1))
            i += 1
            continue
        page_only = _PAGE_ONLY_RE.match(line)
        if page_only:
            if entries and entries[-1]["page"] is None:
                entries[-1]["page"] = int(page_only.group(1))
            i += 1
            continue
        if len(text) > 120 or not re.search(r"[A-Za-z]{2,}", text):
            if entries:
                return entries, i
            i += 1
            continue
        if entries and _norm(text) == _norm(entries[0]["text"]):
            return entries, i
        page = int(leader.group(1)) if leader and leader.group(1) else None
        entries.append({"text": text, "page": page})
        i += 1
    return entries, i if entries else None


def split_entity_sections(content: str) -> Optional[dict]:
    """Split one document into entity sections using its own contents list.

    Returns ``{"preamble": str, "sections": [{"title", "content"}]}`` or None
    when the document does not describe at least two separate entities.
    Contents entries that repeat (the same sub-heading under every entity)
    stay inside their entity; running page headers are ignored.
    """
    lines = str(content or "").split("\n")
    entries, body_start = _toc_entries(lines)
    if not entries or body_start is None:
        return None
    body = lines[body_start:]
    norm_body = [_norm(line) for line in body]
    norm_body_s = [_norm(strip_numbering(line)) for line in body]
    body_counts = Counter(norm_body)
    last_segment = [_norm(_HEADER_SEGMENT_RE.split(line.strip())[-1]) if _HEADER_SEGMENT_RE.search(line) else ""
                    for line in body]
    page_pos: Dict[int, int] = {}
    for j, line in enumerate(body):
        marker = _PAGE_MARKER_RE.match(line.strip())
        if marker:
            page_pos.setdefault(int(marker.group(1)), j)
    running_header_repeats = max(RUNNING_HEADER_MIN_REPEATS, len(page_pos) // 2)

    repeats = Counter(_norm(strip_numbering(e["text"])) for e in entries)
    boundaries: List[tuple] = []
    candidates = 0
    pointer = 0
    for entry in entries:
        key = _norm(entry["text"])
        key_s = _norm(strip_numbering(entry["text"]))
        if not key_s or repeats[key_s] > 1 or not _looks_like_heading(entry["text"]):
            continue
        if max(body_counts.get(key, 0), body_counts.get(key_s, 0)) >= running_header_repeats:
            continue
        candidates += 1
        pos = None
        for j in range(pointer, len(body)):
            line, line_s = norm_body[j], norm_body_s[j]
            if not line:
                continue
            if line in (key, key_s) or line_s == key_s or last_segment[j] == key_s:
                pos = j
                break
            if (len(key_s.split()) >= 2 and line_s and key_s.startswith(line_s + " ")
                    and j + 1 < len(body)):
                joined = f"{line_s} {norm_body[j + 1]}".strip()
                if joined == key_s or joined.startswith(key_s + " "):
                    pos = j
                    break
        if pos is None and entry["page"] is not None and page_pos.get(entry["page"], -1) >= pointer:
            pos = page_pos[entry["page"]]
        if pos is None:
            continue
        if boundaries and boundaries[-1][0] == pos:
            continue
        boundaries.append((pos, entry["text"]))
        pointer = pos + 1

    if len(boundaries) < 2 or len(boundaries) < MIN_LOCATED_FRACTION * candidates:
        return None
    sections = []
    for n, (pos, title) in enumerate(boundaries):
        stop = boundaries[n + 1][0] if n + 1 < len(boundaries) else len(body)
        sections.append({"title": title, "content": "\n".join(body[pos:stop]).strip()})

    merged: List[dict] = []
    carry = ""
    for section in sections:
        text = (carry + "\n" + section["content"]).strip() if carry else section["content"]
        if len(text) - len(section["title"]) < MIN_SECTION_CHARS:
            carry = text
            continue
        merged.append({"title": section["title"], "content": text})
        carry = ""
    if carry and merged:
        merged[-1]["content"] = (merged[-1]["content"] + "\n" + carry).strip()
    if len(merged) < 2:
        return None
    sizes = [len(s["content"]) for s in merged]
    if max(sizes) > MAX_SECTION_SHARE * sum(sizes):
        return None
    preamble = "\n".join(lines[:body_start] + body[:boundaries[0][0]]).strip()
    return {"preamble": preamble, "sections": merged}


def split_multi_entity_rows(chunker: Callable[[str], List[str]], tenant_id: Optional[str] = None,
                            only_unembedded: bool = True) -> Dict[str, int]:
    """Store each untagged multi-entity KB row as one row per entity section.

    Runs on rows that have no embeddings yet (new uploads), or on one tenant's
    rows when ``only_unembedded`` is False. Section rows keep the original
    ``source`` so re-upload and delete by file still cover them.
    """
    counts: Dict[str, int] = {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _new_row(row: dict, section: dict) -> dict:
        return {
            "title": section["title"],
            "category": row.get("category") or "",
            "content": section["content"],
            "chunks_json": chunker(section["content"]),
            "tags": json.dumps([section["title"]]),
            "source": row.get("source") or row.get("title"),
            "embedding_blob": None,
            "created_at": now,
            "media_url": row.get("media_url"),
            "media_type": row.get("media_type"),
            "tenant_id": row.get("tenant_id"),
        }

    if use_mongodb():
        from db.mongo import Repository
        repo = Repository("knowledge_base")
        scope = {"tenant_id": tenant_id} if tenant_id else {}
        filters = dict(scope)
        if only_unembedded:
            filters["$or"] = [{"embedding_blob": None}, {"embedding_blob": {"$exists": False}}]
        rows = repo.find_all(filters, limit=None) or []
        if not rows:
            return counts
        split_sources = {
            (str(r.get("tenant_id")), r.get("source") or r.get("title"))
            for r in repo.collection.find(
                {**scope, "tags": {"$nin": [None, "", "[]", []]}},
                {"_id": 0, "tenant_id": 1, "source": 1, "title": 1, "tags": 1},
            )
            if _parse_tags(r.get("tags"))
        }
        for row in rows:
            if _parse_tags(row.get("tags")) or (only_unembedded and row.get("embedding_blob")):
                continue
            key = (str(row.get("tenant_id")), row.get("source") or row.get("title"))
            if key in split_sources:
                continue
            result = split_entity_sections(row.get("content") or "")
            if not result:
                continue
            for section in result["sections"]:
                repo.insert(_new_row(row, section))
            if result["preamble"]:
                repo.update({"id": row["id"]}, {
                    "content": result["preamble"],
                    "chunks_json": chunker(result["preamble"]),
                    "embedding_blob": None,
                })
            else:
                repo.delete_many({"id": row["id"]})
            split_sources.add(key)
            counts[str(row.get("tenant_id"))] = counts.get(str(row.get("tenant_id")), 0) + len(result["sections"])
            logger.info("KB_ENTITY_SPLIT | tenant=%s | source=%s | sections=%d",
                        row.get("tenant_id"), key[1], len(result["sections"]))
    else:
        with get_db_context() as conn:
            sql = "SELECT * FROM knowledge_base" + (" WHERE tenant_id = ?" if tenant_id else "")
            rows = [dict(r) for r in conn.execute(sql, (tenant_id,) if tenant_id else ()).fetchall()]
            split_sources = {
                (str(r.get("tenant_id")), r.get("source") or r.get("title"))
                for r in rows if _parse_tags(r.get("tags"))
            }
            for row in rows:
                if _parse_tags(row.get("tags")) or (only_unembedded and row.get("embedding_blob")):
                    continue
                key = (str(row.get("tenant_id")), row.get("source") or row.get("title"))
                if key in split_sources:
                    continue
                result = split_entity_sections(row.get("content") or "")
                if not result:
                    continue
                for section in result["sections"]:
                    values = _new_row(row, section)
                    values["chunks_json"] = json.dumps(values["chunks_json"])
                    conn.execute(
                        "INSERT INTO knowledge_base (title, category, content, chunks_json, tags, source, "
                        "embedding_blob, created_at, media_url, media_type, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tuple(values[k] for k in ("title", "category", "content", "chunks_json", "tags", "source",
                                                  "embedding_blob", "created_at", "media_url", "media_type", "tenant_id")),
                    )
                if result["preamble"]:
                    conn.execute(
                        "UPDATE knowledge_base SET content = ?, chunks_json = ?, embedding_blob = NULL WHERE id = ?",
                        (result["preamble"], json.dumps(chunker(result["preamble"])), row["id"]),
                    )
                else:
                    conn.execute("DELETE FROM knowledge_base WHERE id = ?", (row["id"],))
                split_sources.add(key)
                counts[str(row.get("tenant_id"))] = counts.get(str(row.get("tenant_id")), 0) + len(result["sections"])
    if counts:
        invalidate_entity_catalog()
    return counts


# ── answer time: per-tenant entity catalogue ─────────────────────────────

_catalog_lock = threading.Lock()
_catalog_cache: Dict[str, tuple] = {}


def invalidate_entity_catalog() -> None:
    with _catalog_lock:
        _catalog_cache.clear()


def _tenant_variants(tenant_id: str) -> List[str]:
    variants = {str(tenant_id)}
    try:
        from shared.tenancy import store
        rec = store.get_tenant(str(tenant_id))
        if rec:
            variants.update(str(v) for v in (rec.get("id"), rec.get("slug")) if v)
    except Exception:
        logger.debug("KB_ENTITY_TENANT_VARIANTS_SKIPPED | tid=%s", tenant_id, exc_info=True)
    return sorted(variants)


def _load_catalog_rows(tenant_id: str) -> List[dict]:
    variants = _tenant_variants(tenant_id)
    if use_mongodb():
        from db.mongo import Repository
        coll = Repository("knowledge_base").collection
        return list(coll.find({"tenant_id": {"$in": variants}}, {"_id": 0, "id": 1, "title": 1, "tags": 1, "chunks_json": 1}))
    with get_db_context() as conn:
        marks = ",".join("?" for _ in variants)
        return [dict(r) for r in conn.execute(
            f"SELECT id, title, tags, chunks_json FROM knowledge_base WHERE tenant_id IN ({marks})", variants,
        ).fetchall()]


def tenant_entity_catalog(tenant_id: str) -> dict:
    """Entities named by the tenant's own KB tags, with rare (naming) tokens."""
    tid = str(tenant_id or "").strip()
    empty = {"entities": {}, "doc_entities": {}, "token_entities": {}}
    if not tid:
        return empty
    now = time.monotonic()
    with _catalog_lock:
        hit = _catalog_cache.get(tid)
        if hit and hit[0] > now:
            return hit[1]
    try:
        rows = _load_catalog_rows(tid)
    except Exception:
        logger.warning("KB_ENTITY_CATALOG_LOAD_FAILED | tid=%s", tid, exc_info=True)
        return empty

    df: Counter = Counter()
    row_df: Dict = {}
    row_chunks: Dict = {}
    n_chunks = 0
    for row in rows:
        chunks = row.get("chunks_json")
        if isinstance(chunks, str):
            try:
                chunks = json.loads(chunks)
            except ValueError:
                chunks = []
        own_df: Counter = Counter()
        for chunk in chunks or []:
            text = chunk if isinstance(chunk, str) else (chunk or {}).get("content") or (chunk or {}).get("text") or ""
            own_df.update(set(_norm(text).split()))
        n = len(chunks or [])
        n_chunks += n
        df.update(own_df)
        row_df[row.get("id")] = own_df
        row_chunks[row.get("id")] = n

    entities: Dict[str, dict] = {}
    doc_entities: Dict = {}
    for row in rows:
        title = _norm(row.get("title") or "")
        for tag in _parse_tags(row.get("tags")):
            head = _norm(entity_head(tag))
            # A row names an entity when its tag is its own title; other tags
            # (e.g. workflow labels) are not entities.
            if not head or _norm(tag) != title:
                continue
            ent = entities.setdefault(head, {"display": entity_head(tag), "doc_ids": set(), "key_tokens": set()})
            ent["doc_ids"].add(row.get("id"))
            doc_entities.setdefault(row.get("id"), set()).add(head)
    token_entities: Dict[str, set] = {}
    for head, ent in entities.items():
        # Rarity is measured outside the entity's own rows, so a name that
        # fills its own section still counts as naming it in a small KB.
        n_outside = n_chunks - sum(row_chunks.get(d, 0) for d in ent["doc_ids"])
        for token in head.split():
            if len(token) < 3 or token.isdigit() or token in _STOPWORDS or token in _TOPIC_KEY_STOPWORDS:
                continue
            outside = df.get(token, 0) - sum(row_df.get(d, {}).get(token, 0) for d in ent["doc_ids"])
            if n_outside > 0 and outside / n_outside > KEY_TOKEN_MAX_DF:
                continue
            ent["key_tokens"].add(token)
            token_entities.setdefault(token, set()).add(head)

    catalog = {"entities": entities, "doc_entities": doc_entities, "token_entities": token_entities}
    with _catalog_lock:
        _catalog_cache[tid] = (now + CATALOG_TTL_SECONDS, catalog)
    return catalog


def _collapse(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _edit_distance_le(a: str, b: str, limit: int = 2) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr.append(val)
            if val < row_min:
                row_min = val
        if row_min > limit:
            return False
        prev = curr
    return prev[-1] <= limit


def named_entities(text: str, catalog: dict) -> set:
    """Entities (normalized heads) that the text names.

    Exact token / phrase matches win first. Near-miss collapsed spellings
    (edit distance <= 2 on names of length >= 6) then catch typos such as
    "ganga sugar" for "gangasagar" so retrieval stays on the right entity.
    """
    norm = _norm(text)
    if not norm or not catalog.get("entities"):
        return set()
    tokens = set(norm.split())
    named = set()
    for token in tokens & set(catalog["token_entities"]):
        named.update(catalog["token_entities"][token])
    padded = f" {norm} "
    for head in catalog["entities"]:
        if len(head.split()) >= 2 and f" {head} " in padded:
            named.add(head)
        collapsed_head = _collapse(head)
        if collapsed_head and collapsed_head in _collapse(norm):
            named.add(head)
    if named:
        return named

    # Fuzzy: adjacent word pairs and long tokens vs collapsed entity heads.
    words = norm.split()
    candidates = [_collapse(w) for w in words if len(_collapse(w)) >= 6]
    for i in range(len(words) - 1):
        pair = _collapse(words[i] + words[i + 1])
        if len(pair) >= 6:
            candidates.append(pair)
    for head, ent in catalog["entities"].items():
        targets = {_collapse(head)}
        targets.update(_collapse(tok) for tok in ent.get("key_tokens") or ())
        targets = {t for t in targets if len(t) >= 6}
        if any(
            _edit_distance_le(cand, target, 2)
            for cand in candidates
            for target in targets
        ):
            named.add(head)
    return named


def chunk_conflicts(text: str, doc_id, named: set, catalog: dict) -> bool:
    """True when a chunk belongs to (or only names) an entity other than the named ones."""
    if not named:
        return False
    own = catalog["doc_entities"].get(doc_id) if doc_id is not None else None
    if own:
        return not (own & named)
    tokens = set(_norm(text).split())
    named_keys = set().union(*(catalog["entities"][h]["key_tokens"] for h in named if h in catalog["entities"]))
    if tokens & named_keys:
        return False
    return any(heads - named for token, heads in catalog["token_entities"].items() if token in tokens)


def chunk_names_entity(text: str, doc_id, named: set, catalog: dict) -> bool:
    if not named:
        return False
    own = catalog["doc_entities"].get(doc_id) if doc_id is not None else None
    if own and own & named:
        return True
    tokens = set(_norm(text).split())
    return any(tokens & catalog["entities"][h]["key_tokens"] for h in named if h in catalog["entities"])


def entity_display_names(named: set, catalog: dict) -> List[str]:
    return sorted(catalog["entities"][h]["display"] for h in named if h in catalog["entities"])
