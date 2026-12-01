"""Enrich admin-panel-apis-full-documentation.csv with source-traced responses.

Reads the CSV, updates Response Body / Variables / Error Responses from backend
route return shapes, adds HTTP transport + verification columns. Does not call APIs.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

SRC = Path(r"C:\Users\admin\Downloads\admin-panel-apis-full-documentation.csv")
OUT = Path(
    r"C:\Users\admin\Desktop\whatsapp-chatbot\mvc-based-code-main\docs"
    r"\admin-panel-apis-full-documentation-with-responses.csv"
)
OUT_DESKTOP = Path(
    r"C:\Users\admin\Desktop\admin-panel-apis-full-documentation-with-responses.csv"
)

# Compact permission object note (exact keys from ALL_PERMISSIONS in auth.py)
PERMS = {
    "manage_admins": True,
    "upload_faq": True,
    "upload_kb": True,
    "view_files": True,
    "delete_files": True,
    "view_products": True,
    "edit_delete_products": True,
    "add_product": True,
    "edit_product": True,
    "delete_product": True,
    "manage_services": True,
    "manage_projects": True,
    "manage_technologies": True,
    "manage_careers": True,
    "manage_benefits": True,
    "manage_operations": True,
    "chat": True,
    "chat_history": True,
    "catalogue_new_arrival": True,
    "view_orders": True,
    "manage_orders": True,
    "view_complaints": True,
    "manage_complaints": True,
    "view_customers": True,
    "view_analytics": True,
    "view_inbox": True,
    "view_campaigns": True,
    "manage_campaigns": True,
    "view_distributors": True,
    "manage_distributors": True,
}

MENU_PRIV = {
    "graphic": True,
    "chats": True,
    "profile": True,
    "customer": True,
    "website_crawler": True,
    "setup_chatbot": True,
    "menu": True,
}

ENVELOPE_NOTE = (
    "TRANSPORT: HTTP 200 for all JSON /api responses. "
    "Logical status is body.code (errors) or X-Api-Code header (success often 200/201/202). "
    "Success bodies include success:1. Failures: "
    '{"success":0,"code":<logical>,"detail":...,"error":...,"request_id":"req_…","api":"METHOD path"}.'
)

COMMON_AUTH = [
    '401 — "Not authenticated — send username and session_id (header or JSON body)"',
    '401 — "Invalid credentials"',
    "422 — Request validation failed (detail=[{loc,msg,type}])",
    '400 — "There was an error parsing the body" (malformed JSON)',
]

COMMON_PERM = [
    '403 — "You do not have permission to perform this action"',
]

TENANT_SCOPE = [
    '403 — "No tenant assigned to this session — use a username/session_id bound to a tenant"',
]


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def fail_examples(codes_details: list[tuple[int, str]]) -> str:
    lines = [ENVELOPE_NOTE, "", "Example failure envelope:"]
    code, detail = codes_details[0]
    lines.append(
        dumps(
            {
                "success": 0,
                "code": code,
                "detail": detail,
                "error": detail if isinstance(detail, str) else f"HTTP {code}",
                "request_id": "req_…",
                "api": "METHOD /path",
            }
        )
    )
    lines.append("")
    lines.append("Logical codes from this handler (body.code; transport still 200):")
    for c, d in codes_details:
        lines.append(f"- {c}: {d}")
    return "\n".join(lines)


def normalize_api(api: str) -> str:
    p = (api or "").strip()
    # CSV uses concrete tenant id "c"
    p = re.sub(r"/tenants/c(/|$)", r"/tenants/{tenant_id}\1", p)
    p = re.sub(r"/admins/\{username\}", "/admins/{username}", p)
    p = re.sub(r"/intents/\{name\}", "/intents/{name}", p)
    p = re.sub(r"/tenant-change-requests/\{id\}", "/tenant-change-requests/{id}", p)
    return p


CHAT_HISTORY_ROW = {
    "id": 1,
    "wa_id": "919999999999",
    "sender_name": "Customer",
    "message": "hello",
    "response": "Hi!",
    "route": "faq|kb|…",
    "created_at": "2026-11-28T00:00:00",
    "tenant_id": "c",
}

ADMIN_FILE_ROW = {
    "id": 1,
    "name": "brochure.pdf",
    "ext": "pdf",
    "module": "kb",
    "size": 12345,
    "doc_id": None,
    "file_path": "/path/…",
    "url": "/uploaded_files/kb/brochure.pdf",
    "created_at": "2026-11-28T00:00:00",
    "tenant_id": "c",
    "status": "ready",
    "chunks_count": 0,
    "error_message": None,
    "bifurcation_stats": None,
}

GAP_ROW = {
    "id": 1,
    "tenant_id": "c",
    "wa_id": "919999999999",
    "query": "…",
    "reason": "low_confidence|…",
    "confidence_score": 0.0,
    "created_at": "2026-11-28T00:00:00",
    "resolved": 0,
    "resolved_at": None,
    "resolved_by": None,
    "resolution_notes": None,
}

RUN_ROW = {
    "id": 1,
    "tenant_id": "c",
    "source_url": "https://example.com",
    "trigger": "manual",
    "status": "queued|running|staged|approved|rejected",
    "started_at": None,
    "finished_at": None,
    "pages_found": 0,
    "pages_scraped": 0,
    "error": None,
    "created_by": None,
    "created_at": None,
}

CHANGE_REQ = {
    "id": 1,
    "request_type": "create_tenant|publish_profile",
    "tenant_id": "c",
    "payload": {},
    "summary": "…",
    "status": "pending|approved|rejected",
    "requester_id": 1,
    "requester_username": "admin",
    "reviewer_id": None,
    "reviewer_username": None,
    "decision_note": "",
    "decided_at": None,
    "applied": 0,
    "applied_version": None,
    "created_at": "…",
    "updated_at": "…",
    "tenant_display_name": "…",
    "tenant_vertical": "generic",
    "tenant_waba_phone_id": "",
}

BIFURCATION_SUMMARY = {
    "tenant_id": "c",
    "vertical": "generic",
    "brand": {"UNVERIFIED_nested": "from profile brand dump"},
    "menu_buttons_count": 0,
    "intents_count": 0,
    "offerings_created": 0,
    "offerings_sample": [],
    "offerings_rejected": 0,
    "offerings_rejected_sample": [],
    "faqs_saved": 0,
    "kb_chunks_indexed": 0,
    "brand_updated": False,
    "version": 0,
    "status": "configured|published|staged",
    "staged": False,
    "UNVERIFIED_optional_keys": (
        "vertical_extracted, vertical_locked, files_processed, "
        "faqs_rejected, info_pages_updated, publish_blocked, …"
    ),
}

# path -> catalog entry
CATALOG: dict[str, dict] = {}


def add(path: str, **kwargs):
    CATALOG[path] = kwargs


add(
    "/api/auth/login",
    source="backend/routes/auth.py:919",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "token": "<base64 of '{id}:{session_id}'>",
        "id": 1783,
        "user_id": 1783,
        "username": "Leeway",
        "session_id": "1783_…_…",
        "role": "admin",
        "permissions": PERMS,
        "tenant_id": "apex-horizon-motors-pune",
    },
    variables="success:int, status:str, token:str, id:int, user_id:int, username:str, session_id:str, role:str, permissions:object(bool map of ALL_PERMISSIONS), tenant_id:str|null",
    errors=[
        (401, "Invalid credentials"),
        (422, "Request validation failed — body needs username + session_id"),
        (429, "Too many requests. Try again in … (when rate limit enabled)"),
        (400, "There was an error parsing the body"),
    ],
)

add(
    "/api/auth/me",
    source="backend/routes/auth.py:1488",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "id": 1783,
        "username": "Leeway",
        "role": "admin",
        "permissions": PERMS,
        "tenant_id": "apex-horizon-motors-pune",
        "onboarding_approved": True,
        "is_customer_care": False,
        "menu_privileges": MENU_PRIV,
    },
    variables="success:int, id:int, username:str, role:str, permissions:object, tenant_id:str|null, onboarding_approved:bool, is_customer_care:bool, menu_privileges:object",
    errors=[
        (401, "Not authenticated — send username and session_id (header or JSON body)"),
        (401, "Invalid credentials"),
        (400, "There was an error parsing the body"),
    ],
)

add(
    "/api/auth/status",
    source="backend/routes/auth.py:857",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "has_admins": True},
    variables="success:int, has_admins:bool",
    errors=[(400, "There was an error parsing the body")],
)

add(
    "/api/auth/first-login/complete",
    source="backend/routes/auth.py:1540",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "spiritual",
        "version": 1,
        "vertical": "generic",
        "username": "spiritual",
        "onboarding_approved": True,
        "tenant": {
            "id": "spiritual",
            "slug": "spiritual",
            "waba_phone_id": "9198…",
            "vertical": "generic",
            "status": "active",
            "display_name": "…",
            "company_name": "",
            "webhook_secret": "",
            "created_at": "…",
            "updated_at": "…",
            "domain": None,
            "mobile_number": "9198…",
        },
        "upload": {
            "status": "published|failed",
            "summary": BIFURCATION_SUMMARY,
            "detail": "only when status=failed (legacy inline upload)",
        },
    },
    variables="success:int, ok:bool, tenant_id:str, version:int, vertical:str, username:str, onboarding_approved:bool, tenant:object, upload:object|omitted",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Only a company admin can complete first-login setup"),
        (403, "Set up chatbot is blocked until a super admin grants the setup_chatbot menu privilege"),
        (400, "No tenant assigned — signup must create tenant_id before Set up chatbot"),
        (409, "Setup already completed — chatbot profile is already published"),
        (404, "Tenant '{tid}' not found — signup tenant is missing from the registry"),
        (422, "Invalid vertical / mobile_number required / Profile failed validation / Missing required profile fields"),
        (409, "mobile_number already registered / phone id already bound"),
        (500, "Tenant was updated but the admin could not be scoped to it"),
    ],
)

add(
    "/api/admin/tenants/list",
    source="backend/routes/tenants.py:338",
    verification="PARTIAL — tenant object nested keys from registry; webhook_secret stripped",
    http_transport=200,
    success={
        "success": 1,
        "tenants": [
            {
                "id": "c",
                "current_version": 1,
                "UNVERIFIED_registry_keys": "slug, display_name, vertical, status, waba_phone_id, … (webhook_secret removed)",
            }
        ],
        "active_test_tenant": None,
    },
    variables="success:int, tenants:array<object>, active_test_tenant:str|null (super_admin only)",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "You do not have permission to perform this action (manage_operations)"),
    ],
)

add(
    "/api/admin/tenants/resolved",
    source="backend/routes/tenants.py:618",
    verification="PARTIAL — nested brand/menu/features from TenantProfile.model_dump(); vocabulary/guardrails scrubbed",
    http_transport=200,
    success={
        "success": 1,
        "tenant_id": "c",
        "vertical": "generic",
        "version": 1,
        "source": "live|draft|…",
        "features": {},
        "brand": {},
        "business_hours": {},
        "notifications": {},
        "menu": {},
        "active_intents": [],
        "inactive_intents": [],
        "flows": [],
    },
    variables="success:int, tenant_id:str, vertical:str, version:int, source:str, features:object, brand:object, business_hours:object, notifications:object, menu:object, active_intents:array, inactive_intents:array, flows:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "No tenant assigned / permission / authorize_tenant_access"),
    ],
)

add(
    "/api/admin/tenants/{tenant_id}/detail",
    source="backend/routes/tenants.py:1011",
    verification="PARTIAL — tenant/layers/effective/pending nested UNVERIFIED beyond top-level keys",
    http_transport=200,
    success={
        "success": 1,
        "tenant": {},
        "layers": {},
        "current_version": 1,
        "versions": [],
        "effective": {},
        "effective_error": None,
        "has_draft": False,
        "pending": None,
        "pending_error": None,
    },
    variables="success:int, tenant:object, layers:object, current_version:int, versions:array, effective:object, effective_error:str|null, has_draft:bool, pending:object|null, pending_error:str|null",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "tenant_id is required"),
        (403, "authorize_tenant_access / manage_operations"),
    ],
)

add(
    "/api/admin/tenants/send2-credentials/status",
    source="backend/routes/send2_credentials.py:39",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "configured": True, "last_synced_at": None},
    variables="success:int, configured:bool, last_synced_at:str|null",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "No tenant assigned to this session"),
    ],
)

add(
    "/api/admin/tenants/{tenant_id}/send2-credentials/resync",
    source="backend/routes/send2_credentials.py:55",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "c",
        "last_synced_at": None,
        "configured": True,
    },
    variables="success:int, ok:bool, tenant_id:str, last_synced_at:str|null, configured:bool",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Super admin access required"),
        (400, "tenant_id is required / ValueError message"),
        (503, "Send2 credentials API not configured"),
        (502, "Send2 credentials sync failed"),
    ],
)

add(
    "/api/admin/tenants/inbox",
    source="backend/routes/conversations.py:324",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "queue": [
            {
                "wa_id": "919999999999",
                "name": "Customer",
                "last_message": "",
                "last_message_at": None,
                "turns": 0,
                "bot_state": None,
                "handover_mode": "bot",
                "assigned_agent_id": None,
                "resolved": False,
            }
        ],
        "count": 0,
        "handoff_count": 0,
    },
    variables="success:int, queue:array, count:int, handoff_count:int",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox / No tenant assigned"),
    ],
)

add(
    "/api/admin/tenants/chat-history",
    source="backend/routes/conversations.py:305 + db/conversations_ops.py:201",
    verification="SOURCE_VERIFIED — history rows = SELECT ch.* (schema columns)",
    http_transport=200,
    success={"success": 1, "history": [CHAT_HISTORY_ROW]},
    variables="success:int, history:array[{id,wa_id,sender_name,message,response,route,created_at,tenant_id}]",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "chat_history permission / No tenant assigned"),
    ],
)

add(
    "/api/admin/tenants/crawl-runs",
    source="backend/routes/crawl.py:173",
    verification="PARTIAL — schedule object nested UNVERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "c",
        "latest": RUN_ROW,
        "history": [],
        "schedule": None,
    },
    variables="success:int, ok:bool, tenant_id:str, latest:object|null, history:array, schedule:object|null",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "authorize_tenant_access"),
    ],
)

add(
    "/api/admin/tenants/crawl-runs/staged",
    source="backend/routes/crawl.py:226",
    verification="PARTIAL — payload nested UNVERIFIED; summary keys from handler",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "run_id": 1,
        "tenant_id": "c",
        "status": "staged",
        "decided_by": None,
        "decided_at": None,
        "summary": {
            "brand": None,
            "vertical": None,
            "offerings_count": 0,
            "faqs_count": 0,
            "pages_found": None,
            "pages_scraped": None,
            "images": None,
            "yield": None,
            "kb_chunks_count": 0,
            "knowledge_images": [],
            "offerings_sample": [{"name": None, "price": None, "media_url": None}],
            "faqs_sample": [],
            "pages": [],
        },
        "payload": {"UNVERIFIED": "full staged crawl payload"},
        "run": RUN_ROW,
    },
    variables="success:int, ok:bool, run_id:int, tenant_id:str, status:str, decided_by, decided_at, summary:object, payload:object|null, run:object",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "Crawl run not found"),
        (404, "No staged payload for this run"),
    ],
)

add(
    "/api/admin/tenants/crawl",
    source="backend/routes/crawl.py:88",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "status": "queued",
        "run_id": 1,
        "run": RUN_ROW,
    },
    variables="success:int, ok:bool, status:str, run_id:int, run:object — X-Api-Code may be 202",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "Website URL is required / BlockedUrlError"),
        (409, "A crawl is already running for this tenant (run_id=…)"),
    ],
)

add(
    "/api/admin/tenants/crawl-runs/approve",
    source="backend/routes/crawl.py:591",
    verification="PARTIAL — result merges apply_bifurcation keys; extras UNVERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "result": {
            **BIFURCATION_SUMMARY,
            "status": "published",
            "run_id": 1,
            "products_live": 0,
            "images_promoted": 0,
            "kb_chunks_published": 0,
            "knowledge_images": [],
            "skipped_fields": [],
            "rule1_locked_sections": [],
            "profile_sections_restored": [],
        },
    },
    variables="success:int, ok:bool, result:object",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "Crawl run not found"),
        (409, "PermissionError e.g. already_published"),
        (500, "Approve failed: …"),
    ],
)

add(
    "/api/admin/tenants/crawl-runs/reject",
    source="backend/routes/crawl.py:616",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "result": {
            "run_id": 1,
            "tenant_id": "c",
            "status": "rejected",
            "images_deleted": 0,
        },
    },
    variables="success:int, ok:bool, result:{run_id,tenant_id,status,images_deleted}",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "Crawl run not found"),
        (409, "PermissionError"),
        (500, "Reject failed: …"),
    ],
)

add(
    "/api/admin/tenants/customers",
    source="backend/routes/tenant_operations.py:61",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "customers": [
            {
                "wa_id": "919999999999",
                "name": "…",
                "mobile": None,
                "email": None,
                "city": None,
                "state": None,
                "company": None,
                "language": None,
                "message_count": 0,
                "first_seen": None,
                "last_active": None,
                "total_orders": 0,
                "total_complaints": 0,
                "open_complaints": 0,
                "total_spent": 0.0,
            }
        ],
        "count": 0,
    },
    variables="success:int, customers:array, count:int",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_customers / No tenant assigned"),
    ],
)

add(
    "/api/admin/tenants/customers/export",
    source="backend/routes/tenant_operations.py:74",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "_non_json": True,
        "content_type": "text/csv OR application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "body": "StreamingResponse file download — NO success envelope",
        "note": "Query/body format must be csv or xlsx",
    },
    variables="BINARY/STREAM download — not JSON envelope",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_customers"),
        (422, "format must be csv or xlsx"),
    ],
)

add(
    "/api/admin/errors",
    source="backend/routes/api_errors.py:43",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "count": 0,
        "total": 0,
        "offset": 0,
        "has_more": False,
        "errors": [
            {
                "id": 1,
                "created_at": "…",
                "provider": "api|auto_bifurcator|…",
                "api": "POST /path",
                "severity": "error|warning",
                "message": "…",
                "detail": "…",
                "http_status": None,
                "tenant_id": None,
                "wa_id": None,
                "request_id": None,
            }
        ],
    },
    variables="success:int, count:int, total:int, offset:int, has_more:bool, errors:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Admin access required / tenant scope"),
        (422, "Invalid offset/search/severity/HTTP status/date filters"),
    ],
)

add(
    "/api/admin/tenants/conversations",
    source="backend/routes/conversations.py:258",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "conversations": [
            {
                "wa_id": "919999999999",
                "name": "Customer",
                "last_message": "",
                "last_at": None,
                "turns": 0,
                "inbound": 0,
                "handover": False,
                "bot_state": None,
            }
        ],
        "count": 0,
    },
    variables="success:int, conversations:array, count:int",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox OR chat_history required"),
        (422, "limit must be less than or equal to 500"),
    ],
)

add(
    "/api/admin/tenants/chat/thread",
    source="backend/routes/conversations.py:286",
    verification="SOURCE_VERIFIED — messages = chat_history rows + user_message",
    http_transport=200,
    success={
        "success": 1,
        "wa_id": "919999999999",
        "messages": [{**CHAT_HISTORY_ROW, "user_message": "hello"}],
    },
    variables="success:int, wa_id:str, messages:array (chat_history fields + user_message:str)",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox OR chat_history"),
        (404, "This conversation does not belong to this tenant"),
        (422, "limit must be less than or equal to 1000"),
    ],
)

add(
    "/api/admin/tenants/agents",
    source="backend/routes/conversations.py:641",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "agents": [
            {
                "agent_id": "…",
                "username": "…",
                "status": "offline",
                "active_chats": 0,
            }
        ],
    },
    variables="success:int, agents:array[{agent_id,username,status,active_chats}]",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox"),
    ],
)

add(
    "/api/admin/tenants/inbox/reply",
    source="backend/routes/conversations.py:486",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "status": "ok", "wa_id": "919999999999", "sent": True},
    variables="success:int, status:str, wa_id:str, sent:bool",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "message or attachment is required"),
        (404, "This conversation does not belong to this tenant"),
        (502, "WhatsApp message could not be sent"),
    ],
)

add(
    "/api/admin/tenants/inbox/menu",
    source="backend/routes/conversations.py:583",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "status": "ok", "wa_id": "919999999999", "sent": True},
    variables="success:int, status:str, wa_id:str, sent:bool",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "This tenant has no enabled menu options"),
        (404, "This conversation does not belong to this tenant"),
        (502, "WhatsApp menu could not be sent"),
    ],
)

add(
    "/api/admin/tenants/inbox/handover",
    source="backend/routes/conversations.py:412",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "status": "ok", "wa_id": "919999999999", "mode": "human"},
    variables="success:int, status:str, wa_id:str, mode:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "mode must be 'bot' or 'human'"),
    ],
)

add(
    "/api/admin/tenants/inbox/assign",
    source="backend/routes/conversations.py:429",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "wa_id": "919999999999",
        "agent_id": "agent1",
    },
    variables="success:int, status:str, wa_id:str, agent_id:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox"),
    ],
)

add(
    "/api/admin/tenants/inbox/resolve",
    source="backend/routes/conversations.py:448",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "wa_id": "919999999999",
        "notified": False,
        "message": "Thank you for your patience! Your query has been resolved. The chatbot is now available if you need anything else. 🙏",
    },
    variables="success:int, status:str, wa_id:str, notified:bool, message:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_inbox"),
    ],
)

add(
    "/api/admin/tenants/inbox/attach",
    source="backend/routes/conversations.py:625 → routes/admin.py:1168",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "url": "https://…/api/uploads/chat/…",
        "local_url": "/api/uploads/chat/…",
        "name": "photo.jpg",
        "type": "image",
        "size": 0,
        "media_type": "image/jpeg",
    },
    variables="success:int, url:str, local_url:str, name:str, type:str, size:int, media_type:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "Send the file as multipart/form-data… / field 'file' required / empty file"),
        (413, "Attachments must be under … MB"),
    ],
)

add(
    "/api/admin/tenants/inbox/events",
    source="backend/routes/conversations.py:352",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "_non_json": True,
        "content_type": "text/event-stream",
        "events": [
            "event: ready\\ndata: {}\\n\\n",
            "event: inbox.updated\\ndata: {…JSON…}\\n\\n",
            ": heartbeat",
        ],
        "note": "SSE stream — NO success JSON envelope",
    },
    variables="SSE text/event-stream (ready, inbox.updated, heartbeats)",
    errors=[
        (401, "Not authenticated / Invalid credentials — before stream starts"),
        (403, "view_inbox"),
    ],
)

add(
    "/api/admin/tenants/{tenant_id}/profile",
    source="backend/routes/tenants.py:1108",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "c",
        "has_draft": True,
        "validation": [],
    },
    variables="success:int, ok:bool, tenant_id:str, has_draft:bool, validation:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "tenant not found"),
        (403, "Super admins are view-only inside tenants… / authorize_tenant_access"),
    ],
)

add(
    "/api/admin/tenants/{tenant_id}/publish",
    source="backend/routes/tenants.py:1437",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "c",
        "version": 1,
        "vertical": "generic",
        "active_intents": [],
        "visible_buttons": [],
    },
    variables="success:int, ok:bool, tenant_id:str, version:int, vertical:str, active_intents:array, visible_buttons:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "No draft exists for tenant '…'"),
        (422, "Profile failed validation… / Missing required profile fields…"),
        (403, "write blocked for view-only super admin"),
    ],
)

add(
    "/api/admin/tenants/{tenant_id}/intents/{name}",
    source="backend/routes/tenants.py:1209",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "ok": True,
        "tenant_id": "c",
        "has_draft": True,
        "validation": [],
    },
    variables="success:int, ok:bool, tenant_id:str, has_draft:bool, validation:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "tenant not found / intent '…' is not part of this tenant's profile"),
        (422, "Intent names are lowercase…"),
        (403, "You need the '…' permission to edit this page"),
    ],
)

add(
    "/api/admin/tenants/knowledge-gaps",
    source="backend/routes/tenant_files.py:520",
    verification="SOURCE_VERIFIED — gaps rows from unanswered_queries schema",
    http_transport=200,
    success={
        "success": 1,
        "gaps": [GAP_ROW],
        "summary": {
            "total_unresolved": 0,
            "top_queries": [
                {
                    "query": None,
                    "count": 0,
                    "last_asked": None,
                    "avg_score": 0.0,
                    "reason": None,
                    "sample_id": None,
                }
            ],
        },
    },
    variables="success:int, gaps:array, summary:{total_unresolved, top_queries[]}",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "authorize_tenant_access"),
    ],
)

add(
    "/api/admin/tenants/knowledge-gaps/resolve",
    source="backend/routes/tenant_files.py:535",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "status": "ok", "gap_id": 1, "resolved": True},
    variables="success:int, status:str, gap_id:int, resolved:bool",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "Knowledge gap not found"),
    ],
)

add(
    "/api/admin/tenants/knowledge-gaps/create-faq",
    source="backend/routes/tenant_files.py:558",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "question": "…",
        "answer": "…",
        "tenant_id": "c",
    },
    variables="success:int, status:str, question:str, answer:str, tenant_id:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (400, "Both question and answer are required"),
        (500, "exception string"),
    ],
)

add(
    "/api/admin/tenants/files",
    source="backend/routes/tenant_files.py:201",
    verification="SOURCE_VERIFIED — files = admin_files schema rows",
    http_transport=200,
    success={"success": 1, "files": [ADMIN_FILE_ROW]},
    variables="success:int, files:array[admin_files columns]",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_files"),
    ],
)

add(
    "/api/admin/tenants/files/upload",
    source="backend/routes/tenant_files.py:220 → routes/admin.py:715",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "state": "processing",
        "filename": "doc.pdf",
        "module": "kb",
        "chunks": 0,
        "size": 12345,
        "file_url": "/uploaded_files/kb/doc.pdf",
        "message": "Document 'doc.pdf' uploaded successfully. Vector chunking and index builds are processing in the background.",
    },
    variables="success:int, status:str, state:str|omitted(for images), filename:str, module:str, chunks:int, size:int, file_url:str, message:str|omitted",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "You do not have permission to upload KB/FAQ files"),
        (400, "Invalid Base64 / empty content / unsupported type / missing filename"),
        (413, "Files must be under … MB"),
    ],
)

add(
    "/api/admin/tenants/files/delete",
    source="backend/routes/tenant_files.py:416",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "filename": "doc.pdf",
        "deleted_faq": 0,
        "deleted_kb": 0,
    },
    variables="success:int, status:str, filename:str, deleted_faq:int, deleted_kb:int",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "delete_files"),
        (404, "File not found for this tenant"),
    ],
)

add(
    "/api/admin/tenants/files/preview",
    source="backend/routes/tenant_files.py:369",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "_non_json": True,
        "content_type": "application/pdf|image/*|…",
        "body": "FileResponse inline — NO success envelope",
    },
    variables="BINARY FileResponse (inline)",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_files"),
        (404, "File not found for this tenant / File not found on disk"),
    ],
)

add(
    "/api/admin/tenants/files/download",
    source="backend/routes/tenant_files.py:393",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "_non_json": True,
        "content_type": "application/octet-stream|…",
        "body": "FileResponse attachment — NO success envelope",
    },
    variables="BINARY FileResponse (attachment)",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "view_files"),
        (404, "File not found for this tenant / File not found on disk"),
    ],
)

add(
    "/api/admin/tenants/files/bifurcate-existing",
    source="backend/routes/tenant_files.py:302",
    verification="PARTIAL — apply_bifurcation extras UNVERIFIED",
    http_transport=200,
    success={"success": 1, **BIFURCATION_SUMMARY, "staged": True, "files_processed": []},
    variables="success:int + bifurcation summary fields",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (404, "No uploaded files found for tenant '…'"),
        (400, "Files are registered… could not be read from disk: …"),
        (500, "Auto-bifurcation failed: …"),
    ],
)

add(
    "/api/tenant-change-requests",
    source="backend/routes/tenant_approvals.py:191",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "request": {**CHANGE_REQ, "status": "approved", "applied": 1}},
    variables="success:int, request:object — X-Api-Code may be 201",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Super admins apply tenant changes directly; this queue is for admins"),
        (403, "The manage_operations permission is required"),
        (400, "Request body must be valid JSON / No draft exists…"),
        (409, "tenant already exists / pending request already exists / mobile_number already registered"),
        (422, "Invalid vertical / mobile_number required / profile invalid"),
        (404, "tenant not found"),
    ],
)

add(
    "/api/tenant-change-requests/mine",
    source="backend/routes/tenant_approvals.py:574",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "requests": [CHANGE_REQ]},
    variables="success:int, requests:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Super admins apply… / manage_operations required"),
    ],
)

add(
    "/api/admin/tenant-change-requests",
    source="backend/routes/tenant_approvals.py:629",
    verification="PARTIAL — request row SELECT *; enriched with tenant_* fields",
    http_transport=200,
    success={"success": 1, "requests": [CHANGE_REQ]},
    variables="success:int, requests:array",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Super admin access is required"),
    ],
)

add(
    "/api/admin/tenant-change-requests/{id}/decision",
    source="backend/routes/tenant_approvals.py:863",
    verification="PARTIAL — request object same shape as create/list",
    http_transport=200,
    success={
        "success": 1,
        "request": CHANGE_REQ,
        "message": "Approved and applied — tenant 'c' is live on version N.|Request rejected. The requester can submit a corrected one.",
    },
    variables="success:int, request:object, message:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "Super admin access is required"),
        (404, "Request not found / tenant not found"),
        (409, "Request #N is already … / Request was already reviewed / tenant already exists"),
        (422, "Invalid vertical / profile validation failed"),
    ],
)

add(
    "/api/auth/admins",
    source="backend/routes/auth.py:1187",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "admins": [
            {
                "id": 1783,
                "user_id": 1783,
                "username": "Leeway",
                "email": None,
                "role": "admin",
                "permissions": PERMS,
                "created_at": None,
                "tenant_id": "c",
            }
        ],
    },
    variables="success:int, admins:array[{id,user_id,username,email,role,permissions,created_at,tenant_id}]",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "You do not have permission to perform this action (manage_admins)"),
    ],
)

add(
    "/api/auth/create",
    source="backend/routes/auth.py:991",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "id": 2001,
        "user_id": 2001,
        "username": "newadmin",
        "session_id": "…",
        "role": "admin",
        "permissions": PERMS,
        "email": None,
        "tenant_id": "c",
        "created_by": "Customercare",
    },
    variables="success:int, status:str, id:int, user_id:int, username:str, session_id:str, role:str, permissions:object, email:str|null, tenant_id:str|null, created_by:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "You do not have permission to manage admins / role creation rules"),
        (400, "Invalid username / ValueError"),
        (409, "Username already taken"),
        (422, "Request validation failed"),
    ],
)

add(
    "/api/auth/admins/{username}/update",
    source="backend/routes/auth.py:1316",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "status": "ok",
        "username": "newadmin",
        "role": "admin",
        "permissions": PERMS,
    },
    variables="success:int, status:str, username:str, role:str, permissions:object",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "manage admins / cannot change own role / roles fixed / view-only super admin"),
        (404, "Admin not found"),
    ],
)

add(
    "/api/auth/admins/{username}/reset-password",
    source="NOT FOUND in backend/routes (route absent)",
    verification="ROUTE_MISSING — not implemented in current backend; would return logical 404",
    http_transport=200,
    success={
        "UNVERIFIED": True,
        "note": "No @router handler for /api/auth/admins/{username}/reset-password in current source. Closest live sibling: POST /api/auth/admins/{username}/regenerate-session → {status, username, session_id}.",
    },
    variables="UNVERIFIED — route missing",
    errors=[
        (404, "Not Found (no matching route) — envelope success:0 code:404"),
        (401, "Not authenticated / Invalid credentials (if a catch-all auth middleware runs first)"),
    ],
)

add(
    "/api/auth/admins/{username}/delete",
    source="backend/routes/auth.py:1367",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={"success": 1, "status": "ok", "username": "newadmin"},
    variables="success:int, status:str, username:str",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "manage admins / Super admin accounts cannot be deleted / view-only"),
        (400, "You cannot delete your own account"),
        (404, "Admin not found"),
    ],
)

add(
    "/api/admin/audit-history",
    source="backend/routes/audit.py:258",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "success": 1,
        "events": [
            {
                "id": 1,
                "created_at": "…",
                "actor_id": None,
                "actor_username": "…",
                "actor_role": "admin",
                "action": "login",
                "outcome": "success",
                "resource_type": "…",
                "resource_id": "…",
                "target_username": None,
                "tenant_id": None,
                "tenant_name": None,
                "tenant_slug": None,
                "actor_kind": "admin",
                "actor_label": None,
                "details": {},
                "ip_address": None,
                "user_agent": None,
                "tenant_label": "Platform",
            }
        ],
        "total": 0,
        "limit": 50,
        "offset": 0,
    },
    variables="success:int, events:array, total:int, limit:int, offset:int",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "tenant scope / Super admin access is required"),
        (422, "start_date after end_date / invalid outcome/sort"),
    ],
)

add(
    "/api/admin/audit-statistics",
    source="backend/routes/audit.py:384",
    verification="SOURCE_VERIFIED — by_* map keys are dynamic",
    http_transport=200,
    success={
        "success": 1,
        "total_events": 0,
        "by_outcome": {"success": 0, "failure": 0},
        "by_action": {},
        "by_date": {},
        "by_category": {},
        "by_actor": {},
    },
    variables="success:int, total_events:int, by_outcome:object, by_action:object, by_date:object, by_category:object, by_actor:object",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "tenant scope / Super admin access is required"),
    ],
)

add(
    "/api/admin/audit-export",
    source="backend/routes/audit.py:701",
    verification="SOURCE_VERIFIED",
    http_transport=200,
    success={
        "_non_json": True,
        "content_type": "text/csv | application/json | application/pdf",
        "body": "File download (Content-Disposition: attachment) — NO success envelope",
        "formats": ["csv", "json", "pdf"],
    },
    variables="BINARY/file download — not JSON envelope",
    errors=[
        (401, "Not authenticated / Invalid credentials"),
        (403, "audit scope"),
        (422, "Format must be csv, json or pdf"),
    ],
)


def lookup(api: str) -> dict | None:
    key = normalize_api(api)
    if key in CATALOG:
        return CATALOG[key]
    # try without trailing slash
    return CATALOG.get(key.rstrip("/"))


def main():
    with SRC.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    # Preserve existing columns; append new metadata columns
    extra = [
        "HTTP Status (transport)",
        "Logical success note",
        "Backend source",
        "Verification",
    ]
    for col in extra:
        if col not in fieldnames:
            fieldnames.append(col)

    missing = []
    for row in rows:
        api = row.get("API") or ""
        method = (row.get("Method") or "POST").upper()
        entry = lookup(api)
        if not entry:
            missing.append(api)
            row["Response Body (example)"] = (
                "UNVERIFIED — no catalog entry for this path in enrichment script"
            )
            row["Error Responses"] = fail_examples(
                [(401, "Invalid credentials"), (404, "Not Found")]
            )
            row["Response Variables"] = "UNVERIFIED"
            row["HTTP Status (transport)"] = "200 (JSON envelope) — UNVERIFIED handler"
            row["Logical success note"] = "UNVERIFIED"
            row["Backend source"] = "UNVERIFIED"
            row["Verification"] = "UNVERIFIED"
            continue

        success = entry["success"]
        if success.get("_non_json"):
            body_txt = dumps(success)
        else:
            body_txt = dumps(success)

        row["Response Body (example)"] = body_txt
        row["Response Variables"] = entry.get("variables") or ""
        row["Error Responses"] = fail_examples(entry["errors"])
        row["HTTP Status (transport)"] = str(entry.get("http_transport", 200))
        if success.get("_non_json"):
            row["Logical success note"] = (
                "Non-JSON response — envelope middleware skipped; "
                "transport status from handler (often 200)"
            )
        else:
            row["Logical success note"] = (
                "Transport HTTP 200 + body.success=1; "
                "X-Api-Code may be 200/201/202 from original handler"
            )
        row["Backend source"] = entry.get("source") or ""
        row["Verification"] = entry.get("verification") or "SOURCE_VERIFIED"

        # Keep Full Curl / URLs as-is (already 10.100.100.43:9000)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    for dest in (OUT, OUT_DESKTOP):
        with dest.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_MINIMAL)
            writer.writeheader()
            writer.writerows(rows)

    print(f"Wrote {len(rows)} rows → {OUT}")
    print(f"Also → {OUT_DESKTOP}")
    print(f"Catalog size: {len(CATALOG)}")
    if missing:
        print("MISSING:", sorted(set(missing)))
    else:
        print("All APIs matched catalog")


if __name__ == "__main__":
    main()
