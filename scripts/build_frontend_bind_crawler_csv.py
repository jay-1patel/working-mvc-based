"""Website crawler page APIs → frontend-bind CSV (same columns as frontend-bind-apis.csv)."""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend-bind-crawler-apis.csv"
BASE = "http://10.100.100.43:9000"

FIELDS = [
    "flow_order",
    "ui_screen",
    "api_name",
    "what_it_does",
    "http_method",
    "url",
    "auth_required",
    "auth_headers",
    "request_body_json",
    "response_json",
    "curl",
]

AUTH_H = "username: japan | session_id: <live session>"


def curl_json(path: str, body: str) -> str:
    return (
        f"curl --location '{BASE}{path}' "
        f"--header 'Content-Type: application/json' "
        f"--header 'username: japan' "
        f"--header 'session_id: YOUR_SESSION' "
        f"--data '{body}'"
    )


def row(**kwargs):
    out = {k: "" for k in FIELDS}
    for k, v in kwargs.items():
        if k in FIELDS:
            out[k] = v
    out["http_method"] = out.get("http_method") or "POST"
    out["auth_required"] = out.get("auth_required") or "Yes"
    out["auth_headers"] = out.get("auth_headers") or AUTH_H
    return out


ROWS = [
    row(
        flow_order=1,
        ui_screen="Website crawler — runs list",
        api_name="List crawl runs",
        what_it_does="Lists crawl history + latest run + schedule for the session tenant.",
        url=f"{BASE}/api/admin/tenants/crawl-runs",
        request_body_json='{"limit":20}',
        response_json=(
            '{"success":1,"ok":true,"tenant_id":"c","latest":{"id":1,"status":"staged",'
            '"source_url":"https://example.com",...},"history":[...],"schedule":null}'
        ),
        curl=curl_json("/api/admin/tenants/crawl-runs", '{"limit":20}'),
    ),
    row(
        flow_order=2,
        ui_screen="Website crawler — Start crawl",
        api_name="Start crawl",
        what_it_does="Queues a website crawl (async). Returns run_id. X-Api-Code may be 202.",
        url=f"{BASE}/api/admin/tenants/crawl",
        request_body_json='{"url":"https://example.com","max_pages":20,"max_depth":3}',
        response_json=(
            '{"success":1,"ok":true,"status":"queued","run_id":1,'
            '"run":{"id":1,"tenant_id":"c","source_url":"https://example.com","status":"queued",...}}'
        ),
        curl=curl_json(
            "/api/admin/tenants/crawl",
            '{"url":"https://example.com","max_pages":20,"max_depth":3}',
        ),
    ),
    row(
        flow_order=3,
        ui_screen="Website crawler — Review staged",
        api_name="Get staged crawl payload",
        what_it_does=(
            "Returns staged bifurcation summary + full payload for a run. "
            "While queued/running returns status without payload."
        ),
        url=f"{BASE}/api/admin/tenants/crawl-runs/staged",
        request_body_json='{"run_id":1}',
        response_json=(
            '{"success":1,"ok":true,"run_id":1,"tenant_id":"c","status":"staged",'
            '"summary":{"brand":null,"vertical":null,"offerings_count":0,"faqs_count":0,'
            '"pages_found":0,"pages_scraped":0,"kb_chunks_count":0,...},"payload":{...}}'
        ),
        curl=curl_json("/api/admin/tenants/crawl-runs/staged", '{"run_id":1}'),
    ),
    row(
        flow_order=4,
        ui_screen="Website crawler — Export",
        api_name="Export crawl run",
        what_it_does="Downloads staged crawl knowledge as json|csv|pdf (file download, not success envelope).",
        url=f"{BASE}/api/admin/tenants/crawl-runs/export",
        request_body_json='{"run_id":1,"format":"json"}',
        response_json=(
            'FILE DOWNLOAD — Content-Disposition: attachment; filename=crawl-run-1-knowledge.json '
            '(or .csv / .pdf). Body is export document, not {"success":1}.'
        ),
        curl=curl_json(
            "/api/admin/tenants/crawl-runs/export",
            '{"run_id":1,"format":"json"}',
        ),
    ),
    row(
        flow_order=5,
        ui_screen="Website crawler — Approve",
        api_name="Approve crawl run",
        what_it_does="Publishes staged crawl knowledge into the tenant (offerings/FAQ/KB).",
        url=f"{BASE}/api/admin/tenants/crawl-runs/approve",
        request_body_json='{"run_id":1}',
        response_json=(
            '{"success":1,"ok":true,"result":{"tenant_id":"c","status":"published",'
            '"offerings_created":0,"faqs_saved":0,"kb_chunks_indexed":0,"run_id":1,...}}'
        ),
        curl=curl_json("/api/admin/tenants/crawl-runs/approve", '{"run_id":1}'),
    ),
    row(
        flow_order=6,
        ui_screen="Website crawler — Reject",
        api_name="Reject crawl run",
        what_it_does="Rejects staged crawl and cleans up staged images.",
        url=f"{BASE}/api/admin/tenants/crawl-runs/reject",
        request_body_json='{"run_id":1}',
        response_json=(
            '{"success":1,"ok":true,"result":{"run_id":1,"tenant_id":"c",'
            '"status":"rejected","images_deleted":0}}'
        ),
        curl=curl_json("/api/admin/tenants/crawl-runs/reject", '{"run_id":1}'),
    ),
    row(
        flow_order=7,
        ui_screen="Website crawler — Uploads tab / Files list",
        api_name="List files",
        what_it_does="Lists uploaded FAQ/KB/brochure files for the session tenant.",
        url=f"{BASE}/api/admin/tenants/files",
        request_body_json="{}",
        response_json=(
            '{"success":1,"files":[{"id":1,"name":"doc.pdf","ext":"pdf","module":"kb",'
            '"size":12345,"url":"...","status":"ready","chunks_count":0,"tenant_id":"c",...}]}'
        ),
        curl=curl_json("/api/admin/tenants/files", "{}"),
    ),
    row(
        flow_order=8,
        ui_screen="Website crawler — Uploads tab / Upload",
        api_name="Upload file",
        what_it_does="Uploads a document (base64 JSON). module=faq|kb|brochure|…",
        url=f"{BASE}/api/admin/tenants/files/upload",
        request_body_json=(
            '{"filename":"note.pdf","content":"<REAL_BASE64>","module":"kb",'
            '"media_type":"application/pdf"}'
        ),
        response_json=(
            '{"success":1,"status":"ok","state":"processing","filename":"note.pdf",'
            '"module":"kb","chunks":0,"size":12345,"file_url":"...","message":"..."}'
        ),
        curl=curl_json(
            "/api/admin/tenants/files/upload",
            '{"filename":"note.pdf","content":"<REAL_BASE64>","module":"kb","media_type":"application/pdf"}',
        ),
    ),
    row(
        flow_order=9,
        ui_screen="Website crawler — Uploads tab / Delete",
        api_name="Delete file",
        what_it_does="Deletes an uploaded file and related FAQ/KB chunks.",
        url=f"{BASE}/api/admin/tenants/files/delete",
        request_body_json='{"filename":"note.pdf"}',
        response_json=(
            '{"success":1,"status":"ok","filename":"note.pdf","deleted_faq":0,"deleted_kb":0}'
        ),
        curl=curl_json("/api/admin/tenants/files/delete", '{"filename":"note.pdf"}'),
    ),
    row(
        flow_order=10,
        ui_screen="Website crawler — Uploads tab / Preview",
        api_name="Preview file",
        what_it_does="Returns file bytes inline (binary FileResponse — no JSON envelope).",
        url=f"{BASE}/api/admin/tenants/files/preview",
        request_body_json='{"filename":"note.pdf"}',
        response_json="BINARY FileResponse (inline) — not JSON",
        curl=curl_json("/api/admin/tenants/files/preview", '{"filename":"note.pdf"}'),
    ),
    row(
        flow_order=11,
        ui_screen="Website crawler — Uploads tab / Download",
        api_name="Download file",
        what_it_does="Returns file as attachment download (binary — no JSON envelope).",
        url=f"{BASE}/api/admin/tenants/files/download",
        request_body_json='{"filename":"note.pdf"}',
        response_json="BINARY FileResponse (attachment) — not JSON",
        curl=curl_json("/api/admin/tenants/files/download", '{"filename":"note.pdf"}'),
    ),
    row(
        flow_order=12,
        ui_screen="Website crawler — Uploads tab / Bifurcate",
        api_name="Bifurcate existing files",
        what_it_does="Runs auto-bifurcation on already-uploaded files (stage for review; auto_publish=false).",
        url=f"{BASE}/api/admin/tenants/files/bifurcate-existing",
        request_body_json='{"filenames":["note.pdf"],"auto_publish":false}',
        response_json=(
            '{"success":1,"tenant_id":"c","vertical":"generic","brand":{},'
            '"offerings_created":0,"faqs_saved":0,"kb_chunks_indexed":0,"staged":true,...}'
        ),
        curl=curl_json(
            "/api/admin/tenants/files/bifurcate-existing",
            '{"filenames":["note.pdf"],"auto_publish":false}',
        ),
    ),
    row(
        flow_order=13,
        ui_screen="Website crawler — Knowledge gaps",
        api_name="List knowledge gaps",
        what_it_does="Lists unanswered / low-confidence queries for the tenant.",
        url=f"{BASE}/api/admin/tenants/knowledge-gaps",
        request_body_json='{"resolved":false,"limit":50}',
        response_json=(
            '{"success":1,"gaps":[{"id":1,"query":"…","reason":"…","resolved":0,...}],'
            '"summary":{"total_unresolved":0,"top_queries":[...]}}'
        ),
        curl=curl_json(
            "/api/admin/tenants/knowledge-gaps",
            '{"resolved":false,"limit":50}',
        ),
    ),
    row(
        flow_order=14,
        ui_screen="Website crawler — Resolve gap",
        api_name="Resolve knowledge gap",
        what_it_does="Marks a knowledge gap as resolved.",
        url=f"{BASE}/api/admin/tenants/knowledge-gaps/resolve",
        request_body_json='{"gap_id":1,"notes":"answered in FAQ"}',
        response_json='{"success":1,"status":"ok","gap_id":1,"resolved":true}',
        curl=curl_json(
            "/api/admin/tenants/knowledge-gaps/resolve",
            '{"gap_id":1,"notes":"answered in FAQ"}',
        ),
    ),
    row(
        flow_order=15,
        ui_screen="Website crawler — Create FAQ from gap",
        api_name="Create FAQ from gap",
        what_it_does="Creates a live FAQ from a knowledge-gap question/answer.",
        url=f"{BASE}/api/admin/tenants/knowledge-gaps/create-faq",
        request_body_json='{"gap_id":1,"question":"What are your hours?","answer":"9am–6pm"}',
        response_json=(
            '{"success":1,"status":"ok","question":"What are your hours?",'
            '"answer":"9am–6pm","tenant_id":"c"}'
        ),
        curl=curl_json(
            "/api/admin/tenants/knowledge-gaps/create-faq",
            '{"gap_id":1,"question":"What are your hours?","answer":"9am–6pm"}',
        ),
    ),
]


def main() -> None:
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(ROWS)
    print(f"Wrote {len(ROWS)} rows -> {OUT}")


if __name__ == "__main__":
    main()
