"""Migrate backend panel routes to POST-only."""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTE_FILES = list((ROOT / "backend" / "routes").glob("*.py"))
ROUTE_FILES.append(ROOT / "backend" / "app" / "services" / "whatsapp" / "webhook.py")

DEC = re.compile(
    r"^(\s*)@(?P<router>router|flat_router)\.(?P<kind>get|post|put|delete|patch|api_route)\((?P<args>.*)\)\s*$"
)

KEEP_GET_PATH: set[tuple[str, str]] = {
    ("conversations.py", "/inbox/events"),
    ("google_connect.py", "/api/tenants/google-connect/callback"),
    ("google_connect.py", "/api/tenants/{tenant_id}/google-connect/callback"),
}
KEEP_GET_FUNC: set[tuple[str, str]] = {
    ("webhook.py", "verify_webhook"),
    ("conversations.py", "inbox_events_stream"),
}


def extract_path(args: str) -> str:
    m = re.search(r'["\']([^"\']+)["\']', args)
    return m.group(1) if m else ""


def methods_for(kind: str, args: str) -> list[str]:
    if kind != "api_route":
        return [kind.upper()]
    mm = re.search(r"methods\s*=\s*\[([^\]]+)\]", args)
    return re.findall(r'["\'](\w+)["\']', mm.group(1)) if mm else ["GET"]


def find_functions(text: str) -> list[dict]:
    lines = text.splitlines(keepends=True)
    out = []
    i = 0
    while i < len(lines):
        if not DEC.match(lines[i].rstrip("\n")):
            i += 1
            continue
        dec_start = i
        dec_indices = []
        while i < len(lines) and DEC.match(lines[i].rstrip("\n")):
            dec_indices.append(i)
            i += 1
        if i >= len(lines):
            break
        m = re.match(r"(\s*)(async\s+)?def\s+(\w+)\s*\(", lines[i])
        if not m:
            continue
        func_start = i
        func_name = m.group(3)
        try:
            tree = ast.parse("".join(lines[func_start:]))
            end = func_start + tree.body[0].end_lineno - 1
        except SyntaxError:
            end = func_start
            while end + 1 < len(lines) and (
                lines[end + 1].startswith(" ") or lines[end + 1].strip() == ""
            ):
                end += 1
        decs = []
        for di in dec_indices:
            dm = DEC.match(lines[di].rstrip("\n"))
            decs.append(
                {
                    "idx": di,
                    "router": dm.group("router"),
                    "kind": dm.group("kind"),
                    "args": dm.group("args"),
                    "path": extract_path(dm.group("args")),
                    "methods": methods_for(dm.group("kind"), dm.group("args")),
                    "line": lines[di],
                }
            )
        out.append(
            {
                "name": func_name,
                "dec_start": dec_start,
                "func_start": func_start,
                "func_end": end,
                "decs": decs,
            }
        )
        i = end + 1
    return out


def post_paths(functions: list[dict]) -> set[str]:
    paths = set()
    for fn in functions:
        for d in fn["decs"]:
            if "POST" in d["methods"]:
                paths.add(d["path"])
    return paths


def post_update_exists(path: str, posts: set[str]) -> bool:
    if path.endswith("/update"):
        return path in posts
    return f"{path}/update" in posts


def post_delete_exists(path: str, posts: set[str]) -> bool:
    if path.endswith("/delete"):
        return path in posts
    return f"{path}/delete" in posts


def new_post_line(old: str, http_method: str, path: str) -> str:
    dm = DEC.match(old.rstrip("\n"))
    indent, router, kind, args = dm.group(1), dm.group("router"), dm.group("kind"), dm.group("args")
    deps_suffix = ""
    if kind == "api_route":
        dm2 = re.search(r"(,\s*dependencies\s*=\s*\[[^\]]+\])", args)
        if dm2:
            deps_suffix = dm2.group(1)
        new_path = path
        return f"{indent}@{router}.post({repr(new_path)}{deps_suffix})\n"
    # preserve dependencies= from original args when not path-only
    extra = ""
    if "," in args:
        path_lit = re.search(r'["\'][^"\']+["\']', args)
        if path_lit:
            rest = args[path_lit.end() :].strip()
            if rest.startswith(","):
                extra = rest
    if http_method == "GET":
        target = path
    elif http_method in ("PUT", "PATCH"):
        target = path if path.endswith("/update") else f"{path}/update"
    elif http_method == "DELETE":
        target = path if path.endswith("/delete") else f"{path}/delete"
    else:
        target = path
    if extra:
        return f"{indent}@{router}.post({repr(target)}{extra})\n"
    return f"{indent}@{router}.post({repr(target)})\n"


def migrate_file(file_path: Path) -> tuple[int, int, int, list[str]]:
    fname = file_path.name
    text = file_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    functions = find_functions(text)
    posts = post_paths(functions)
    removed_funcs = 0
    converted = 0
    removed_decs = 0
    logs: list[str] = []
    delete_ranges: list[tuple[int, int]] = []
    line_repl: dict[int, str] = {}

    for fn in functions:
        actions = []
        for d in fn["decs"]:
            path = d["path"]
            kind = d["kind"]
            if kind == "post":
                actions.append(("keep", d))
                continue
            if kind == "api_route":
                if "GET" in d["methods"] and "POST" in d["methods"]:
                    actions.append(("to_post", d))
                    converted += 1
                    logs.append(f"api_route->post {fname}:{fn['name']} {path}")
                else:
                    actions.append(("keep", d))
                continue
            method = d["methods"][0]
            keep = method == "GET" and (
                (fname, path) in KEEP_GET_PATH or (fname, fn["name"]) in KEEP_GET_FUNC
            )
            if keep:
                actions.append(("keep", d))
                logs.append(f"KEEP GET {fname}:{fn['name']} {path}")
                continue
            if method == "GET" and path in posts:
                actions.append(("drop_dec", d))
                removed_decs += 1
                logs.append(f"drop twin GET {fname}:{fn['name']} {path}")
                continue
            if method in ("PUT", "PATCH") and post_update_exists(path, posts):
                actions.append(("drop_dec", d))
                removed_decs += 1
                logs.append(f"drop twin {method} {fname}:{fn['name']} {path}")
                continue
            if method == "DELETE" and post_delete_exists(path, posts):
                actions.append(("drop_dec", d))
                removed_decs += 1
                logs.append(f"drop twin DELETE {fname}:{fn['name']} {path}")
                continue
            actions.append(("to_post", d))
            converted += 1
            logs.append(f"convert {method} {fname}:{fn['name']} {path}")

        has_post_on_fn = any(d["kind"] == "post" for d in fn["decs"])
        surviving_actions = [a for a in actions if a[0] != "drop_dec"]
        if not surviving_actions:
            delete_ranges.append((fn["dec_start"], fn["func_end"]))
            removed_funcs += 1
            continue
        if not has_post_on_fn and all(a[0] == "drop_dec" for a in actions):
            delete_ranges.append((fn["dec_start"], fn["func_end"]))
            removed_funcs += 1
            continue

        for a in actions:
            if a[0] == "drop_dec":
                line_repl[a[1]["idx"]] = ""
            elif a[0] == "to_post":
                m = a[1]["methods"][0] if a[1]["kind"] != "api_route" else "GET"
                line_repl[a[1]["idx"]] = new_post_line(a[1]["line"], m, a[1]["path"])

    if not delete_ranges and not line_repl:
        return 0, 0, 0, logs

    delete_set = set()
    for start, end in delete_ranges:
        for n in range(start, end + 1):
            delete_set.add(n)

    new_lines = []
    for i, line in enumerate(lines):
        if i in delete_set:
            continue
        if i in line_repl:
            rep = line_repl[i]
            if rep:
                new_lines.append(rep)
            continue
        new_lines.append(line)

  # strip orphan blank runs from removed decorators
    text_out = "".join(new_lines)
    text_out = re.sub(r"\n{3,}", "\n\n", text_out)
    file_path.write_text(text_out, encoding="utf-8")
    return removed_funcs, removed_decs, converted, logs


def main():
    total_rf = total_rd = total_cv = 0
    for p in sorted(ROUTE_FILES):
        if not p.exists():
            continue
        rf, rd, cv, logs = migrate_file(p)
        if rf or rd or cv:
            print(f"=== {p.name}: removed_funcs={rf} removed_decs={rd} converted={cv} ===")
            for L in logs:
                print(f"  {L}")
        total_rf += rf
        total_rd += rd
        total_cv += cv
    print(f"\nTOTAL removed_funcs={total_rf} removed_decs={total_rd} converted={total_cv}")


if __name__ == "__main__":
    main()