"""Fit delivered replies without rendering incomplete model output."""
import re

_SENTENCE_END = re.compile(r"(?<!\b[A-Za-z])(?<!\b[A-Z][a-z])[.](?=[*_'\x22”’)\]]*(?:\s|$))|[!?。！？।](?=[*_'\x22”’)\]]*(?:\s|$))")
_CLOSERS = "*_'\"”’)]"


def complete_reply_prefix(text: str) -> str:
    body = (text or "").strip()
    if body.startswith(("{", "[", "~~~", "\x60" * 3)):
        return ""
    # In a Markdown list, newline-terminated bullet items are complete
    # even without sentence punctuation. Discard the unfinished final item.
    before_last, newline, _ = body.rpartition("\n")
    if newline and before_last.splitlines() and re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", before_last.splitlines()[-1]):
        if not any(before_last.count(mark) % 2 for mark in ("*", "\x60")):
            return before_last.rstrip()
    ends = list(_SENTENCE_END.finditer(body))
    for match in reversed(ends):
        end = match.end()
        while end < len(body) and body[end] in _CLOSERS:
            end += 1
        prefix = body[:end]
        if not any(prefix.count(mark) % 2 for mark in ("*", "\x60")):
            return prefix
    return ""


_INCOMPLETE_DESTINATION = re.compile(
    r"\b(?:via|at|from|to|on|near|through)\s+[A-Z]\."
    r"(?=$|\s+(?:[A-Z][a-z]+\s+[A-Z]{2,}\b|(?:The|This|These|They|It|We|You)\b))"
)


def prepare_reply_text(text: str) -> str:
    body = (text or "").strip()
    if body.startswith(("{", "[", "~~~", "\x60" * 3)):
        return body
    if _INCOMPLETE_DESTINATION.search(body):
        lines = []
        for line in body.splitlines():
            match = _INCOMPLETE_DESTINATION.search(line)
            if match:
                earlier = max((m.end() for m in _SENTENCE_END.finditer(line[:match.start()])), default=0)
                remainder = line[match.end():].strip()
                label = re.match(r"^(\s*[-*•]\s+\*[^*]+\*:\s*)", line)
                prefix = line[:earlier].rstrip() if earlier else (label[1].rstrip() if label and remainder else "")
                line = " ".join(part for part in (prefix, remainder) if part)
            lines.append(line)
        body = "\n".join(lines).strip()
    # A clipped closing line often leaves an opening WhatsApp emphasis marker.
    # Keep preceding lines, including complete list items without periods.
    if "\n" in body:
        prior, last = body.rsplit("\n", 1)
        if last.count("*") % 2 and re.search(r"(?<!\w)\*(?=\S)", last) and prior.count("*") % 2 == 0:
            body = prior.rstrip()
    return body


def limit_reply(text: str, limit: int) -> str:
    body = prepare_reply_text(text)
    if len(body) <= limit:
        return body
    prefix = complete_reply_prefix(body[:limit + 1])
    if prefix and len(prefix) <= limit:
        return prefix
    # If a single sentence spans the entire cap, stop at a word boundary.
    end = max((m.start() for m in re.finditer(r"\s+", body[:limit])), default=0)
    return body[:end].rstrip() + "…" if end else ""


def recover_provider_reply(text: str, reason: str | None) -> str:
    if reason in {"length", "max_tokens", "max_output_tokens"}:
        return complete_reply_prefix(text)
    return prepare_reply_text(text)
