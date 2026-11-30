"""Bulk-update TestClient HTTP verbs for POST-only panel APIs (heuristic)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "backend" / "tests"

# Paths that must stay GET (OAuth, SSE, webhook, static smoke)
KEEP_GET_SUBSTR = (
    "/inbox/events",
    "google-connect/callback",
    "/webhook/",
    "/crawl_images/",
    "does-not-exist",
)

# DELETE -> POST .../delete when path doesn't already include /delete
DELETE_PAT = re.compile(
    r'\.client\.delete\(\s*(f?["\'])([^"\']+)\1',
)
PUT_PAT = re.compile(
    r'\.client\.put\(\s*(f?["\'])([^"\']+)\1',
)
PATCH_PAT = re.compile(
    r'\.client\.patch\(\s*(f?["\'])([^"\']+)\1',
)
GET_PAT = re.compile(
    r'\.client\.get\(\s*(f?["\'])([^"\']+)\1',
)


def suffix_path(path: str, suffix: str) -> str:
    if suffix == "delete" and (path.endswith("/delete") or "/delete/" in path):
        return path
    if suffix == "update" and (path.endswith("/update") or "/update/" in path):
        return path
    return f"{path}/{suffix}"


def should_keep_get(path: str) -> bool:
    return any(s in path for s in KEEP_GET_SUBSTR)


def main():
    changed_files = 0
    for path in sorted(TESTS.glob("test_*.py")):
        text = path.read_text(encoding="utf-8")
        orig = text

        def repl_delete(m):
            quote, p = m.group(1), m.group(2)
            if should_keep_get(p):
                return m.group(0)
            return f'.client.post({quote}{suffix_path(p, "delete")}{quote}'

        def repl_put(m):
            quote, p = m.group(1), m.group(2)
            return f'.client.post({quote}{suffix_path(p, "update")}{quote}'

        def repl_patch(m):
            quote, p = m.group(1), m.group(2)
            return f'.client.post({quote}{suffix_path(p, "update")}{quote}'

        def repl_get(m):
            quote, p = m.group(1), m.group(2)
            if should_keep_get(p):
                return m.group(0)
            if not (p.startswith("/api/") or p.startswith("/chat-history") or p.startswith("/webhook")):
                return m.group(0)
            return f'.client.post({quote}{p}{quote}'

        text = DELETE_PAT.sub(repl_delete, text)
        text = PUT_PAT.sub(repl_put, text)
        text = PATCH_PAT.sub(repl_patch, text)
        text = GET_PAT.sub(repl_get, text)
        if text != orig:
            path.write_text(text, encoding="utf-8")
            changed_files += 1
            print(path.name)
    print(f"updated {changed_files} test files")


if __name__ == "__main__":
    main()