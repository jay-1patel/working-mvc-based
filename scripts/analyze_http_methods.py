"""Analyze GET/PUT/DELETE/PATCH routes vs existing POST twins."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTES = list((ROOT / "backend" / "routes").glob("*.py"))
ROUTES.append(ROOT / "backend" / "app" / "services" / "whatsapp" / "webhook.py")

PAT = re.compile(
    r"@(?:router|flat_router)\.(get|post|put|delete|patch|api_route)\((.*?)\)\s*\n(?:async\s+)?def\s+(\w+)",
    re.S,
)

by_file: dict[str, list[dict]] = {}
for path in ROUTES:
    if not path.exists():
        continue
    text = path.read_text(encoding="utf-8")
    entries = []
    for m in PAT.finditer(text):
        method, args, func = m.group(1), m.group(2), m.group(3)
        sm = re.search(r'["\']([^"\']+)["\']', args)
        route_path = sm.group(1) if sm else ""
        if method == "api_route":
            mm = re.search(r"methods\s*=\s*\[([^\]]+)\]", args)
            methods = re.findall(r'["\'](\w+)["\']', mm.group(1)) if mm else ["GET"]
        else:
            methods = [method.upper()]
        entries.append(
            {
                "file": path.name,
                "full": str(path),
                "func": func,
                "path": route_path,
                "methods": methods,
                "decorator": method,
                "span": (m.start(), m.end()),
            }
        )
    by_file[path.name] = entries

post_paths = set()
non_post = []
for fname, entries in by_file.items():
    for e in entries:
        for meth in e["methods"]:
            if meth == "POST":
                post_paths.add((fname, e["path"]))
            else:
                non_post.append({**e, "method": meth})

print(f"TOTAL non-POST handlers: {len(non_post)}")
print(f"TOTAL POST path keys: {len(post_paths)}")
twins = [e for e in non_post if (e["file"], e["path"]) in post_paths]
no_twin = [e for e in non_post if (e["file"], e["path"]) not in post_paths]
print(f"twins={len(twins)} no_twin={len(no_twin)}")
print("\n=== TWINS (can remove legacy non-POST) ===")
for e in twins:
    print(f"TWIN  {e['method']:6} {e['file']}:{e['func']}  {e['path']}")
print("\n=== NO TWIN (convert method to POST) ===")
for e in no_twin:
    print(f"{e['method']:6} {e['file']}:{e['func']}  {e['path']}")
