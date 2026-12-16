"""Extract page and heading boundaries without using document-specific names."""
import re
from collections import Counter


MARKER = re.compile(r"(?m)^\[Page (\d+)\]\n")


def structured_pdf_text(path):
    import fitz

    with fitz.open(path) as pdf:
        sections = []
        heading = ""
        for page in pdf:
            lines = []
            sizes = Counter()
            for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
                for line in block.get("lines", []):
                    spans = line["spans"]
                    value = "".join(s["text"] for s in spans).strip()
                    if value and spans:
                        size = round(max(s["size"] for s in spans), 1)
                        lines.append((value, size))
                        sizes[size] += len(value)
            if not lines:
                continue
            body_size = sizes.most_common(1)[0][0]
            body = []

            def flush():
                if body:
                    prefix = f"## {heading}\n" if heading else ""
                    sections.append(f"[Page {page.number + 1}]\n{prefix}" + "\n".join(body))
                    body.clear()

            for value, size in lines:
                if size >= body_size * 1.33 and 3 <= len(value) <= 145 and re.search(r"[^\W\d_]", value):
                    flush()
                    heading = value
                else:
                    body.append(value)
            flush()
        return "\n\n".join(sections)


def pdf_sections(text):
    markers = list(MARKER.finditer(text))
    if not markers or text[:markers[0].start()].strip():
        return []
    result = []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        body = text[marker.end():end].strip()
        title = ""
        if body.startswith("## "):
            title, _, body = body[3:].partition("\n")
        if body.strip():
            result.append((int(marker[1]), title, body.strip()))
    return result
