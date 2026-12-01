"""Rebuild key-apis-report.csv: full curls + Response Output; drop unused cols."""
from __future__ import annotations

import csv
import json
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "docs" / "api-test-report" / "key-apis-report.csv"
BASE = "http://10.100.100.43:9000"
USER = "japan"
SESSION = "YOUR_SESSION"

OUT_FIELDS = [
    "No",
    "Module",
    "API Name",
    "In Plain Words (which API is for what)",
    "Method",
    "Endpoint",
    "Purpose",
    "Auth",
    "Request Body",
    "Curl",
    "Response Output",
]

# POST-only path fixes after migration
ENDPOINT_FIXES = {
    "5": ("POST", "/api/auth/menu-privileges/menus", "{}"),
    "19": ("POST", "/api/admin/tenants/apitest/crawl-schedule", "{}"),
    "20": (
        "POST",
        "/api/admin/tenants/apitest/crawl-schedule/update",
        None,  # keep body
    ),
    "21": ("POST", "/api/admin/tenants/apitest/crawl-schedule/delete", "{}"),
    "29": ("POST", "/api/admin/tenants/apitest/onboarding/publish", None),
    "30": ("POST", "/api/admin/tenants/apitest/publish", None),
}


def _normalize_body(raw: str) -> str:
    text = (raw or "").strip()
    if not text or text.lower() in {"(none)", "none"}:
        return "{}"
    # Strip trailing notes like: {}  (optional query: ...)
    if text.startswith("{") or text.startswith("["):
        # keep only JSON object/array if a note follows
        brace = 0
        end = None
        for i, ch in enumerate(text):
            if ch == "{":
                brace += 1
            elif ch == "}":
                brace -= 1
                if brace == 0:
                    end = i + 1
                    break
            elif ch == "[" and brace == 0:
                pass
        if end:
            return text[:end].strip()
    return text


def _endpoint_url(endpoint: str, query: str = "") -> str:
    ep = endpoint
    # Prefer concrete tenant in curl for path params still containing placeholder
    ep = ep.replace("{tenant_id}", "apitest")
    url = f"{BASE}{ep}"
    if query:
        url = f"{url}?{query}"
    return url


def _query_from_old_body(raw: str) -> str:
    # e.g. "{}  (optional query: ?days=7&limit=8)"
    if "days=7" in (raw or ""):
        return "days=7&limit=8"
    return ""


def build_curl(method: str, endpoint: str, body: str, query: str = "") -> str:
    url = _endpoint_url(endpoint, query)
    body_json = _normalize_body(body)
    # Compact single-line JSON for -d
    try:
        body_json = json.dumps(json.loads(body_json), separators=(",", ":"), ensure_ascii=False)
    except Exception:
        body_json = body_json.replace("\n", " ").strip() or "{}"
    # Escape for embedding in CSV / shell single quotes
    body_for_shell = body_json.replace("'", "'\\''")
    return (
        f"curl --location '{url}' "
        f"--header 'Content-Type: application/json' "
        f"--header 'username: {USER}' "
        f"--header 'session_id: {SESSION}' "
        f"--data '{body_for_shell}'"
    )


def main() -> None:
    with SRC.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    out_rows = []
    for r in rows:
        no = str(r.get("No") or "").strip()
        method = (r.get("Method") or "POST").strip().upper()
        endpoint = (r.get("Endpoint") or "").strip()
        body = r.get("Request Body") or "{}"
        query = _query_from_old_body(body)

        if no in ENDPOINT_FIXES:
            method, endpoint, body_override = ENDPOINT_FIXES[no]
            if body_override is not None:
                body = body_override

        # Path-param rows that still have {tenant_id}
        endpoint = endpoint.replace("{tenant_id}", "apitest")
        body_norm = _normalize_body(body)
        response = (r.get("Success Response") or "").strip()

        out_rows.append(
            {
                "No": no,
                "Module": r.get("Module") or "",
                "API Name": r.get("API Name") or "",
                "In Plain Words (which API is for what)": r.get(
                    "In Plain Words (which API is for what)"
                )
                or "",
                "Method": method,
                "Endpoint": endpoint,
                "Purpose": r.get("Purpose") or "",
                "Auth": r.get("Auth") or "",
                "Request Body": body_norm,
                "Curl": build_curl(method, endpoint, body_norm, query=query),
                "Response Output": response,
            }
        )

    with SRC.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_FIELDS, quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(out_rows)

    print(f"wrote {len(out_rows)} rows -> {SRC}")
    print("cols:", OUT_FIELDS)
    print("sample curl #1:", out_rows[0]["Curl"][:180], "...")
    print("sample curl #5:", out_rows[4]["Curl"][:180], "...")
    print("sample curl #20:", out_rows[19]["Curl"][:180], "...")


if __name__ == "__main__":
    main()
