"""Fill spiritual menu intent answers from uploaded FAQ + KB content.

Prefer KB section headings (e.g. \"Sacred History & Heritage\") over loose
keyword hits so menu taps like History never pull Do's/Don'ts or unrelated FAQ.

Also fills place_topic intents (gangasagar_calendar, kumbh_arti, …) from the
matching pilgrimage KB documents so Calendar/Arti/Guide replies keep dates,
timings, places, and contacts.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

env_path = ROOT / "routing" / ".env"
for line in env_path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, _, val = line.partition("=")
    os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

os.environ.setdefault("DATABASE_BACKEND", "mongodb")

from pymongo import MongoClient  # noqa: E402
from shared.tenancy import cache as tenancy_cache  # noqa: E402
from shared.tenancy import store as tenancy_store  # noqa: E402
from shared.tenancy.defaults import get_vertical_defaults  # noqa: E402
from shared.tenancy.loader import reload_profile  # noqa: E402

TENANT_ID = "spiritual"

# Primary: match these heading patterns against KB chunks / markdown sections.
# Secondary keywords only used inside a matched section (or as weak fallback).
INTENT_SECTIONS = {
    "prasad_info": {
        "title": "Prasad",
        "headings": [r"prasad", r"prasadam", r"blessed food"],
        "keywords": ["prasad", "prasadam", "bhog"],
        "examples": ["prasad", "prasad timing", "prasad offerings"],
    },
    "arti_time": {
        "title": "Arti Time",
        "headings": [r"daily\s+aarti", r"aarti\s+schedule", r"arti\s+time", r"aarti"],
        "keywords": ["aarti", "arti", "mangala", "sandhya", "schedule"],
        "examples": ["arti time", "aarti timing", "when is arti"],
    },
    "how_to_reach": {
        "title": "How to Reach",
        "headings": [r"how\s+to\s+reach", r"directions?", r"location", r"getting\s+here"],
        "keywords": ["reach", "direction", "address", "location", "airport", "station"],
        "examples": ["how to reach", "directions", "location", "address"],
    },
    "where_to_stay": {
        "title": "Where to Stay",
        "headings": [r"where\s+to\s+stay", r"stay\s+options?", r"accommodation", r"lodging", r"dharamshala"],
        "keywords": ["stay", "lodge", "hotel", "dharamshala", "accommodation"],
        "examples": ["where to stay", "stay options", "lodging", "dharamshala"],
    },
    "advantage_info": {
        "title": "Advantage",
        "headings": [r"why\s+devotees\s+visit", r"advantage", r"benefits?\s+of", r"why\s+visit"],
        "keywords": ["advantage", "benefit", "seva", "blessing", "why visit"],
        "examples": ["advantage", "benefits", "why visit"],
    },
    "history_info": {
        "title": "History",
        "headings": [
            r"sacred\s+history",
            r"history\s*[&/]\s*heritage",
            r"history\s+and\s+heritage",
            r"^#?\s*history\b",
        ],
        "keywords": ["swayambhu", "lingam", "heritage", "merchant family", "mahashivratri"],
        # Avoid loose \"history\" alone — it matches school-trip FAQ / do's-and-don'ts.
        "examples": ["history", "heritage", "origin"],
    },
    "vehicle_type": {
        "title": "Vehicle Type",
        "headings": [r"parking\s*[&/]\s*vehicle", r"vehicle\s+guidance", r"parking", r"vehicle\s+type"],
        "keywords": ["vehicle", "parking", "two-wheeler", "car", "bus"],
        "examples": ["vehicle type", "parking", "car parking"],
    },
}

PLACE_LABELS = {
    "kumbh": "Kumbh Mela",
    "gangasagar": "Gangasagar Mela",
    "rath_yatra": "Jagannath Rath Yatra",
    "char_dham": "Char Dham",
    "sapta_puri": "Sapta Puri",
    "north_temples": "North Temples",
    "south_temples": "South Temples",
    "gujarat": "Gujarat Temples",
    "jyotirling": "12 Jyotirlingas",
}

PLACE_DOC_HINTS = {
    "kumbh": ("mahakumbh", "prayagraj", "kumbh"),
    "gangasagar": ("gangasagar",),
    "rath_yatra": ("jagannath", "rath_yatra", "rath yatra", "puri"),
    "char_dham": ("char dham", "chardham"),
    "sapta_puri": ("sapta puri", "saptapuri"),
    "north_temples": ("north temple", "north india"),
    "south_temples": ("south temple", "south india"),
    "gujarat": ("gujarat", "somnath", "dwarka"),
    "jyotirling": ("jyotirling", "jyotirlinga"),
}

TOPIC_SPECS = {
    "guide": {
        "title": "Spiritual Guide",
        "headings": [
            r"overview",
            r"about\s+",
            r"spiritual\s+guide",
            r"pilgrim(?:age)?\s+guide",
            r"chapter\s+1",
        ],
        "keywords": [
            "overview", "about", "pilgrim", "guide", "place", "dates", "mela", "yatra",
        ],
    },
    "darshan": {
        "title": "Temple Darshan",
        "headings": [r"darshan", r"temple\s+visit", r"kapil\s+muni", r"shri\s+mandir"],
        "keywords": ["darshan", "temple", "queue", "visit", "mandir", "kapil"],
    },
    "arti": {
        "title": "Temple Arti",
        "headings": [r"aarti", r"arti", r"ritual\s+calendar", r"temple\s+ritual"],
        "keywords": ["aarti", "arti", "mangala", "sandhya", "ritual", "timings"],
    },
    "stay": {
        "title": "Accommodation",
        "headings": [r"accommodation", r"where\s+to\s+stay", r"tent", r"dharamshala", r"lodge"],
        "keywords": ["stay", "accommodation", "tent", "dharamshala", "hotel", "lodge", "camp"],
    },
    "travel": {
        "title": "Travel Assistance",
        "headings": [
            r"how\s+to\s+reach",
            r"transport\s*&\s*transit",
            r"ferry",
            r"railway",
            r"pilgrim\s*&\s*travel",
            r"chapter\s+3",
            r"chapter\s+5",
        ],
        "keywords": [
            "reach", "ferry", "train", "railway", "bus", "airport", "transport", "lot 8",
            "kachuberia", "timetable", "vessel",
        ],
    },
    "bathing": {
        "title": "Holy Bathing",
        "headings": [r"holy\s+bath", r"snan", r"bathing", r"makar\s+sankranti", r"amrit\s+snan"],
        "keywords": ["bathing", "snan", "dip", "ghat", "makar sankranti", "sangam"],
    },
    "calendar": {
        "title": "Calendar",
        "headings": [
            r"official\s+dates",
            r"panchang",
            r"calendar",
            r"coverage\s+window",
            r"snan\s+schedule",
            r"rituals?\s*&\s*snan",
        ],
        "keywords": [
            "calendar", "date", "panchang", "muhurat", "schedule", "window", "january",
            "snan", "makar sankranti",
        ],
    },
    "emergency": {
        "title": "Emergency Help",
        "headings": [
            r"emergency",
            r"helpline",
            r"safety",
            r"medical",
            r"police",
            r"contact",
        ],
        "keywords": [
            "helpline", "emergency", "police", "medical", "ambulance", "contact", "phone",
            "toll-free",
        ],
    },
}

_PLACEHOLDER_MARKERS = (
    "will be shared here",
    "details will be shared",
    "to be updated",
    "coming soon",
    "ask your question about",
)


def _is_placeholder(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    return any(m in low for m in _PLACEHOLDER_MARKERS)


def _collect_kb_docs(db) -> list[dict]:
    docs: list[dict] = []
    for row in db.knowledge_base.find({"tenant_id": TENANT_ID}):
        title = str(row.get("title") or row.get("name") or row.get("filename") or "")
        blobs: list[str] = []
        content = str(row.get("content") or "").strip()
        if content:
            blobs.append(content)
        chunks = row.get("chunks_json")
        if isinstance(chunks, list):
            for chunk in chunks:
                c = str(chunk or "").strip()
                if c:
                    blobs.append(c)
        if blobs:
            docs.append({"title": title, "blobs": blobs})
    return docs


def _collect_faq_blobs(db) -> list[str]:
    texts: list[str] = []
    for row in db.faq_dataset.find({"tenant_id": TENANT_ID}):
        content = str(row.get("content") or "").strip()
        if content:
            texts.append(content)
    return texts


def _docs_for_place(docs: list[dict], place: str) -> list[dict]:
    """Match KB docs by title/filename only — never by body text.

    Body matching wrongly attaches Gangasagar pages to Kumbh (and similar)
    because those PDFs mention other melas for comparison.
    """
    hints = PLACE_DOC_HINTS.get(place) or (place.replace("_", " "),)
    matched = []
    for doc in docs:
        title = str(doc.get("title") or "").lower().replace("-", "_")
        if any(h.replace("-", "_") in title for h in hints):
            matched.append(doc)
    return matched


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Return (heading, body) pairs from markdown / titled blocks."""
    parts = re.split(r"(?m)^(#{1,3}\s+.+|[A-Z][A-Za-z0-9 &/'—\-]{8,80})$", text)
    if len(parts) == 1:
        return [("", text.strip())] if text.strip() else []

    out: list[tuple[str, str]] = []
    if parts[0].strip():
        out.append(("", parts[0].strip()))
    i = 1
    while i + 1 < len(parts):
        heading = re.sub(r"^#+\s*", "", parts[i]).strip()
        body = (parts[i + 1] or "").strip()
        if heading or body:
            out.append((heading, body))
        i += 2
    return out


def _heading_matches(heading: str, patterns: list[str]) -> bool:
    h = heading.strip()
    if not h:
        return False
    for pat in patterns:
        if re.search(pat, h, flags=re.I):
            return True
    return False


def _chunk_matches_heading(chunk: str, patterns: list[str]) -> bool:
    """True when the chunk opens with / is titled as the target section."""
    head = "\n".join(chunk.strip().splitlines()[:4])
    for pat in patterns:
        if re.search(pat, head, flags=re.I):
            return True
    return False


def _looks_like_toc(text: str) -> bool:
    sample = text[:1200]
    if sample.count(". . .") >= 4 or sample.count(" . . ") >= 4:
        return True
    if sample.lower().count("table of contents") and sample.count(".") > 40:
        return True
    return False


def _pick_section_text(
    kb_blobs: list[str],
    headings: list[str],
    keywords: list[str] | None = None,
) -> str:
    """Prefer whole KB chunks / markdown sections whose title matches."""
    keys = [k.lower() for k in (keywords or []) if k]
    scored_chunks: list[tuple[int, str]] = []
    for blob in kb_blobs:
        if _looks_like_toc(blob):
            continue
        if not _chunk_matches_heading(blob, headings):
            continue
        head = "\n".join(blob.strip().splitlines()[:2]).lower()
        low = blob.lower()
        score = 10 + sum(1 for k in keys if k in low)
        if "sacred history" in head or "history & heritage" in head or "history and heritage" in head:
            score += 20
        if "official dates" in head or "panchang" in head or "coverage window" in head:
            score += 18
        if "helpline" in head or "emergency" in head:
            score += 16
        # Prefer reformatted searchable chunks over raw OCR/TOC pages.
        if "reformatted for ai" in blob[:300].lower() or "compiled 25 nov" in blob[:300].lower():
            score += 5
        # Reject weak heading hits that barely mention the topic.
        if keys and sum(1 for k in keys if k in low) < 2 and score < 20:
            continue
        scored_chunks.append((score, blob.strip()[:4500]))
    if scored_chunks:
        scored_chunks.sort(key=lambda x: (-x[0], -len(x[1])))
        return scored_chunks[0][1]

    for blob in kb_blobs:
        if _looks_like_toc(blob):
            continue
        for heading, body in _split_sections(blob):
            if _heading_matches(heading, headings) and len(body) >= 80:
                return f"{heading}\n\n{body}".strip()[:4500]
    return ""


def _score_block(text: str, keywords: list[str]) -> int:
    low = text.lower()
    score = 0
    for key in keywords:
        if key.lower() in low:
            score += 2
    # Prefer blocks that already carry pilgrim-useful facts.
    if re.search(r"\b20\d{2}\b", text):
        score += 3
    if re.search(r"\b(?:AM|PM|IST)\b", text, flags=re.I):
        score += 3
    if re.search(r"(?:\+?\d[\d\-\s]{7,}\d)|helpline|toll[\s-]?free", text, flags=re.I):
        score += 4
    if re.search(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\b", text, flags=re.I):
        score += 2
    return score


def _pick_keyword_fallback(blobs: list[str], keywords: list[str], limit: int = 4) -> str:
    keys = [k.lower() for k in keywords]
    scored: list[tuple[int, str]] = []
    for blob in blobs:
        if _looks_like_toc(blob):
            continue
        for block in re.split(r"\n{2,}", blob):
            cleaned = block.strip()
            if len(cleaned) < 60 or _looks_like_toc(cleaned):
                continue
            low = cleaned.lower()
            if cleaned.lstrip().lower().startswith("q:") and "history" in keys:
                if "school" in low or "group" in low:
                    continue
            score = _score_block(cleaned, keys)
            if score:
                scored.append((score, cleaned[:1600]))
    scored.sort(key=lambda x: (-x[0], -len(x[1])))
    seen = set()
    picked = []
    for _, block in scored:
        key = re.sub(r"\s+", " ", block.lower())[:140]
        if key in seen:
            continue
        seen.add(key)
        picked.append(block)
        if len(picked) >= limit:
            break
    return "\n\n".join(picked)


def _clean_answer_body(text: str) -> str:
    text = re.sub(r"(?m)^#+\s*", "", text).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Collapse PDF letter-spacing artefacts lightly when present.
    text = re.sub(r"(?<=\b\w) (?=\w\b)", "", text) if re.search(r"(?:\b\w ){8,}", text) else text
    return text.strip()


def _format_topic_answer(place: str, topic: str, body: str) -> str:
    place_label = PLACE_LABELS.get(place, place.replace("_", " ").title())
    topic_title = (TOPIC_SPECS.get(topic) or {}).get("title") or topic.replace("_", " ").title()
    body = _clean_answer_body(body)
    return f"*{place_label} — {topic_title}*\n\n{body}".strip()


def _update_intent(intents: list[dict], by_name: dict, name: str, payload: dict) -> None:
    if name in by_name:
        by_name[name].update(payload)
    else:
        row = {"name": name, **payload}
        intents.append(row)
        by_name[name] = row


def main() -> int:
    db = MongoClient(os.environ["MONGODB_URI"])[os.environ["MONGODB_DATABASE"]]
    docs = _collect_kb_docs(db)
    all_kb_blobs = [b for d in docs for b in d["blobs"]]
    faq_blobs = _collect_faq_blobs(db)
    print("kb docs", len(docs), "kb blobs", len(all_kb_blobs), "faq blobs", len(faq_blobs))

    base = tenancy_store.get_current_payload(TENANT_ID) or {}
    intents = list(base.get("intents") or [])
    by_name = {
        str(i.get("name")): i
        for i in intents
        if isinstance(i, dict) and i.get("name")
    }

    updated: list[str] = []

    # 1) Legacy single-temple intents
    for name, spec in INTENT_SECTIONS.items():
        body = _pick_section_text(all_kb_blobs, spec["headings"], spec["keywords"])
        source = "section"
        if not body:
            body = _pick_keyword_fallback(all_kb_blobs + faq_blobs, spec["keywords"])
            source = "keyword-fallback"
        if not body:
            print("NO DATA for", name)
            continue
        body = _clean_answer_body(body)
        answer = f"*{spec['title']}*\n\n{body}"
        _update_intent(
            intents,
            by_name,
            name,
            {
                "enabled": True,
                "examples": spec.get("examples") or spec["keywords"][:4],
                "keywords": spec["keywords"],
                "answer": answer,
            },
        )
        updated.append(name)
        print("updated", name, "via", source, "chars", len(answer))

    # 2) Place + topic hierarchical menu intents
    for place, place_label in PLACE_LABELS.items():
        place_docs = _docs_for_place(docs, place)
        # Prefer reformatted *_kb.pdf blobs when available.
        place_docs_sorted = sorted(
            place_docs,
            key=lambda d: (0 if "_kb" in str(d.get("title") or "").lower() else 1),
        )
        place_blobs = [b for d in place_docs_sorted for b in d["blobs"]]
        print(f"place {place}: docs={len(place_docs)} blobs={len(place_blobs)}")
        if not place_blobs:
            # Drop previously mis-attributed answers for places with no KB docs.
            default_by_name = {
                str(i.get("name")): i
                for i in (get_vertical_defaults("spiritual").get("intents") or [])
                if isinstance(i, dict) and i.get("name")
            }
            for topic in TOPIC_SPECS:
                name = f"{place}_{topic}"
                stub = default_by_name.get(name)
                if stub:
                    _update_intent(
                        intents,
                        by_name,
                        name,
                        {
                            "enabled": stub.get("enabled", True),
                            "examples": stub.get("examples") or [],
                            "keywords": stub.get("keywords") or [],
                            "answer": stub.get("answer") or "",
                        },
                    )
                    updated.append(name)
            print(f"  reset {place}_* to vertical stubs (no place-scoped KB)")
            continue
        for topic, spec in TOPIC_SPECS.items():
            name = f"{place}_{topic}"
            body = _pick_section_text(place_blobs, spec["headings"], spec["keywords"])
            source = "section"
            keyword_body = _pick_keyword_fallback(
                place_blobs,
                spec["keywords"] + [place_label, place.replace("_", " ")],
                limit=4,
            )
            # Prefer keyword packs when the heading hit is only a short TOC blurb.
            if keyword_body and (not body or (len(body) < 700 and len(keyword_body) > len(body) + 200)):
                body = keyword_body
                source = "keyword-fallback"
            if not body:
                print("NO DATA for", name)
                continue
            answer = _format_topic_answer(place, topic, body)
            keywords = list(dict.fromkeys(
                [place_label.lower(), place.replace("_", " "), topic, spec["title"].lower()]
                + list(spec["keywords"][:6])
            ))
            _update_intent(
                intents,
                by_name,
                name,
                {
                    "enabled": True,
                    "examples": [
                        f"{place_label} {spec['title']}",
                        f"{place_label} {topic}",
                    ],
                    "keywords": keywords,
                    "answer": answer,
                },
            )
            updated.append(name)
            print("updated", name, "via", source, "chars", len(answer))
            print("  head:", re.sub(r"\s+", " ", body)[:140])

    draft = {**base, "intents": intents}
    version = tenancy_store.publish_version(
        TENANT_ID,
        draft,
        published_by="enrich-spiritual-intents",
    )
    tenancy_cache.purge(TENANT_ID)
    profile = reload_profile(TENANT_ID)
    print("published", version, "updated", len(updated))
    for intent in profile.intents:
        if intent.name in ("history_info", "gangasagar_calendar", "kumbh_arti", "gangasagar_emergency"):
            print(f"=== {intent.name} preview ===")
            print((intent.answer or "")[:900])
            print("---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
