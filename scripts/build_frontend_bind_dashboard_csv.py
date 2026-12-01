"""Dashboard page → single all-in-one API CSV."""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend-bind-dashboard-apis.csv"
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

RESPONSE = (
    '{"success":1,'
    '"kb_files":0,"faq_files":0,"products":0,"top_questions":[],'
    '"total_customers":0,"total_orders":0,"orders_solved":0,'
    '"total_complaints":0,"complaints_solved":0,'
    '"days":7,"total_messages":0,"unique_users":0,"avg_response_ms":0,'
    '"route_breakdown":[],"response_time":[],"frequent_questions":[],'
    '"total_unique_questions":0,"tenant_id":"c",'
    '"identity":{"id":1783,"username":"japan","role":"admin","permissions":{},'
    '"tenant_id":"c","onboarding_approved":true,"is_customer_care":false,'
    '"menu_privileges":{}},'
    '"tenants":{"tenants":[{"id":"c"}],"active_test_tenant":null},'
    '"tenant_detail":{"tenant":{},"current_version":1,"has_draft":false},'
    '"inbox":{"queue":[],"count":0,"handoff_count":0},'
    '"chat_history":{"history":[]},'
    '"crawl":{"latest":null,"history":[],"schedule":null,"staged":null},'
    '"customers":{"customers":[],"count":0},'
    '"errors":{"count":0,"total":0,"offset":0,"has_more":false,"errors":[]},'
    '"send2_credentials":{"configured":false,"last_synced_at":null},'
    '"my_requests":{"requests":[]}}'
)

ROWS = [
    {
        "flow_order": "1",
        "ui_screen": "Dashboard — whole page (single call)",
        "api_name": "Dashboard overview (all-in-one)",
        "what_it_does": (
            "ONE API for the entire Dashboard. Returns metrics + identity + tenants + "
            "tenant_detail + inbox + chat_history + crawl (+ staged) + customers + "
            "errors + send2_credentials + my_requests. Each section soft-fails to empty "
            "defaults. Optional query: days, limit, inbox_limit, customers_limit, "
            "chat_limit, errors_limit."
        ),
        "http_method": "POST",
        "url": f"{BASE}/api/admin/dashboard/overview?days=7&limit=8",
        "auth_required": "Yes",
        "auth_headers": "username: japan | session_id: <live session>",
        "request_body_json": "{}",
        "response_json": RESPONSE,
        "curl": (
            f"curl --location '{BASE}/api/admin/dashboard/overview?days=7&limit=8' "
            "--header 'Content-Type: application/json' "
            "--header 'username: japan' "
            "--header 'session_id: YOUR_SESSION' "
            "--data '{}'"
        ),
    }
]


def main() -> None:
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(ROWS)
    print(f"Wrote {len(ROWS)} rows -> {OUT}")


if __name__ == "__main__":
    main()
