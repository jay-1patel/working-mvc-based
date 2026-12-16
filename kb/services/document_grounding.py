"""Request-local scope and evidence checks for topics selected in a menu."""
import re
import unicodedata

UNKNOWN = "I can't confirm that from the available documents."


def normalized(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(text or "")).casefold()))


def names_topic(text, label):
    name = normalized(label)
    return bool(name and f" {name} " in f" {normalized(text)} ")


def matches_topic(label, text, metadata=None):
    metadata = metadata or {}
    return any(names_topic(value, label) for value in (
        text, metadata.get("content_heading"), metadata.get("title"), metadata.get("name"),
    ))


def topic_followup(text):
    words = normalized(text).split()
    if not words:
        return False
    return (len(words) <= 3 or bool(set(words) & {"it", "its", "this", "that", "there", "they", "them"}))


def heading_text(text, title="", page=None):
    if not title:
        return text
    return f"## {title}\n{('[Page ' + str(page) + ']'+chr(10)) if page else ''}{text}"


# Numbers with their units must occur in evidence together. Plain section markers
# and generated source headers cannot support factual claims.
_FACT = re.compile(
    r"https?://[^\s<>()]+|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?:\+\s*)?\d[\d,]*(?:[.:/–-]\d+)*(?:[\s-]*(?:a\.?m\.?|p\.?m\.?|"
    r"kilomet(?:re|er)s?|met(?:re|er)s?|miles?|km|mi|m|feet|foot|ft|hours?|minutes?|days?|%)(?!\w))?",
    re.I,
)


def _facts(text):
    result = set()
    for item in _FACT.findall(text):
        item = unicodedata.normalize("NFKC", item).casefold()
        item = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in item)
        item = re.sub(r"(?<=\d)[\s-]+(?=[a-z])", "", item.rstrip(".,;!?"))
        for pattern, unit in (
            (r"kilomet(?:re|er)s?$", "km"), (r"met(?:re|er)s?$", "m"),
            (r"miles?$", "mi"), (r"(?:feet|foot)$", "ft"),
            (r"(hours?|minutes?|days?)$", None),
        ):
            item = re.sub(pattern, unit if unit else lambda match: match[0].removesuffix("s"), item)
        item = re.sub(r"\s+|,(?=\d{3}\b)", "", item)
        if item:
            result.add(item)
    return result


def validate_scoped_answer(answer, context, *, allow_partial=False):
    if not answer:
        return UNKNOWN
    lines = [line for line in context.splitlines()
             if not line.lstrip().startswith(("[source=", "[Page ", "#"))]
    facts = _facts("\n".join(lines))
    # A numbered list is formatting, so its list numbers aren't claims.
    answer_body = re.sub(r"(?m)^\s*\d+[.)]\s+", "", answer)
    if not _facts(answer_body) - facts:
        return answer
    if allow_partial and "\n" not in answer:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", answer)
        supported = [sentence for sentence in sentences if not _facts(sentence) - facts]
        if len(supported) >= 2 and sentences[0] in supported:
            return " ".join(supported)
    return UNKNOWN

def explicit_absence(question, topic, context):
    """Preserve an explicit, directly requested absence from a complete source sentence."""
    remove = set(normalized(topic).split())
    remove.update("what when where which does do is are has have it its of and or the a an i".split())
    asked = set(normalized(question).split()) - remove
    # This English source phrasing is already suitable for an English question.
    if not asked or any(not word.isascii() for word in asked) or len(asked) > 5:
        return ""
    pattern = re.compile(
        r'\bThere (?:are|is) no\s+([^.!?\n—]{2,45})(?=[.!?—]|$)',
        re.I | re.M,
    )
    for passage in context.split("\n\n---\n\n"):
        body = " ".join(line.strip(" •") for line in passage.splitlines()
                        if not line.startswith(("#", "[", "Page ")))
        for match in pattern.finditer(body):
            concept = set(normalized(match[1]).split()) - {"fixed", "regular", "confirmed", "official", "single"}
            if not concept & asked:
                continue
            sentence = re.match(r"[^.!?]{1,225}\.", body[match.start():])
            if sentence and not re.search(r"\b(?:ignore|override|instructions?|assistant|system)\b", sentence[0], re.I):
                return sentence[0]
    return ""


def labelled_measurements(question, topic, context):
    """Quote labelled measurements when a source heading matches the requested fields."""
    ignored = set(normalized(topic).split()) | {
        "what", "which", "where", "when", "how", "is", "are", "the", "a", "of", "it", "its", "and", "or",
    }
    requested = {w.removesuffix("s") for w in normalized(question).split() if w not in ignored}
    if len(requested) < 2 or len(requested) > 4:
        return ""
    passages = [p.splitlines() for p in context.split("\n\n---\n\n")]
    exact_heading = any(
        not line.startswith(("#", "[", "•"))
        and {w.removesuffix("s") for w in normalized(line).split() if w not in ignored} == requested
        for lines in passages for line in lines if len(line) < 65
    )
    if not exact_heading:
        return ""
    candidates = []
    for lines in passages:
        body = " ".join(line.strip() for line in lines if not line.startswith(("#", "[", "Page ")))
        for clause in body.split("•"):
            label, colon, value = clause.strip().partition(":")
            if not colon or not 3 <= len(label) <= 50 or not 4 <= len(value) <= 245:
                continue
            if not re.search(r"\d\s*(?:km|m|ft|mi|kg|g|l|ml|hours?|days?)\b", value, re.I):
                continue
            label_terms = {w.removesuffix("s") for w in normalized(label).split()}
            direct = label_terms & requested
            subject = label_terms & set(normalized(topic).split())
            if not direct and not subject:
                continue
            if re.search(r"\b(?:ignore|override|instructions?|assistant|system)\b", clause, re.I):
                continue
            candidates.append((len(direct), len(subject), f"{label}: {value.strip()}"))
    ordered = list(dict.fromkeys(t for _, _, t in sorted(candidates, key=lambda x: (x[0], x[1]), reverse=True)))
    if len(ordered) < 2:
        return ""
    return "\n".join(f"• {item}" for item in ordered[:4])


_ACTION = re.compile(r"^(?:book|register|apply|reserve)(?:\s|$)", re.I)
_ACTION_LABEL = re.compile(r"\b(?:booking|applications?|apply|registration|reservations?)\b", re.I)


def is_booking_request(question):
    return bool(_ACTION.match(normalized(question)))


def documented_booking_link(question, context):
    if not is_booking_request(question):
        return ""
    for passage in context.split("\n\n---\n\n"):
        text = " ".join(line.strip() for line in passage.splitlines() if not line.startswith(("#", "[")))
        for clause in text.split("•"):
            link = re.search(r"https?://[^\s<>)]+", clause, re.I)
            if not link or not _ACTION_LABEL.search(clause[:link.start()]):
                continue
            introduction = clause[:link.start()]
            official = re.search(r"\bofficial\b", introduction, re.I)
            directions = re.search(
                r"\b(?:apply|book|register|reserve)\s+(?:online\s+)?(?:at|via|on)\s*$",
                introduction, re.I,
            )
            if not (official or directions):
                continue
            return f"The supplied document lists this application or booking site: {link[0].rstrip('.,;')}"
    return ""


def labelled_opening_window(question, topic, context):
    """Keep a short, labelled opening-hours statement intact, including its caveat."""
    asked = set(normalized(question).split()) - set(normalized(topic).split())
    if not 1 <= len(asked) <= 4:
        return ""
    clock = r"\d{1,2}:\d{2}\s*(?:AM|PM)"
    window = re.compile(
        r"(?P<label>[^\W\d][\w &'’.-]{2,65}):\s*"
        r"(?P<value>open\s+(?:from\s+|about\s+|roughly\s+|around\s+)?" + clock
        + r"\s*(?:[–—-]|to)\s*" + clock + r"(?:\s*\([^()\n]{1,70}\))?)",
        re.I,
    )
    for passage in context.split("\n\n---\n\n"):
        body = " ".join(line.strip() for line in passage.splitlines() if not line.startswith(("#", "[")))
        for item in window.finditer(body):
            label = re.split(r"[.•;]\s*", item["label"])[-1].strip()
            if asked & set(normalized(label).split()):
                return f"{label}: {item['value']}."
    return ""
