"""Build frontend-bind CSVs from the notes file ``apis`` (same columns as auth CSV)."""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
SA_H = "username: Customercare | session_id: <live session>"


def row(**kwargs):
    out = {k: "" for k in FIELDS}
    # Alias: callers may still pass success_response_json
    if "response_json" not in kwargs and "success_response_json" in kwargs:
        kwargs["response_json"] = kwargs.pop("success_response_json")
    for k, v in kwargs.items():
        if k in FIELDS:
            out[k] = v
    out["http_method"] = out.get("http_method") or "POST"
    out["auth_required"] = out.get("auth_required") or "Yes"
    return out


def curl_json(path: str, body: str, *, username: str = "japan", session: str = "YOUR_SESSION") -> str:
    return (
        f"curl --location '{BASE}{path}' "
        f"--header 'Content-Type: application/json' "
        f"--header 'username: {username}' "
        f"--header 'session_id: {session}' "
        f"--data '{body}'"
    )


# ── Auth / signup / privileges / onboarding (from apis notes) ───────────────
AUTH_ROWS = [
    row(
        flow_order=1,
        ui_screen="Send2 / External signup (no panel login)",
        api_name="Signup",
        what_it_does=(
            "Creates/updates company admin from Send2: stores plain username, "
            "admins.id from request id, hashed + vault password, auto-creates "
            "unique short tenant_id (or reuses existing for same admins.id; "
            "optional tenant_id links second admin to same company). Returns session_id. "
            "Public endpoint — no auth headers."
        ),
        url=f"{BASE}/api/auth/signup",
        auth_required="No (public)",
        auth_headers="",
        who_can_call="Send2Digital / public integrator",
        request_body_json='{"username":"japan","id":"12234","password":"dshjksjhsbhjsli"}',
        optional_body_fields=(
            "tenant_id (string) — pass existing tenant_id to attach second admin "
            "to same company; omit to auto-create new tenant_id"
        ),
        request_field_details=(
            "username (string, plain, required) | "
            "id (string/number, required) = chatbot admins.id PK e.g. 12234 | "
            "password (string, required) | tenant_id (string, optional)"
        ),
        success_response_json=(
            '{"success":1,"status":"ok","action":"created|updated","user_id":12234,"id":12234,'
            '"username":"japan","tenant_id":"a1b2c3d4e5f6","session_id":"<token>",'
            '"role":"admin","send2_validated":false}'
        ),
        error_codes="400 invalid input / duplicate username | 502 signup failed",
        frontend_bind_notes=(
            "Not called from admin panel UI normally. After signup store returned "
            "id + session_id + tenant_id. Admin later authenticates with "
            "username + session_id headers. onboarding_approved stays false until "
            "first-login/complete publishes profile v1."
        ),
        curl=(
            f"curl --location '{BASE}/api/auth/signup' "
            "--header 'Content-Type: application/json' "
            "--data '{\"username\":\"japan\",\"id\":\"12234\",\"password\":\"dshjksjhsbhjsli\"}'"
        ),
    ),
    row(
        flow_order=2,
        ui_screen="Privileges panel — user dropdown",
        api_name="Menu privileges users (dropdown)",
        what_it_does=(
            "Lists all admin + sub_admin accounts for the privileges dropdown "
            "(id + username + role + tenant_id). Superadmin only."
        ),
        url=f"{BASE}/api/auth/menu-privileges/users",
        auth_headers=SA_H,
        who_can_call="super_admin (e.g. Customercare / id 3042)",
        request_body_json="{}",
        request_field_details="No body fields required. Auth only via headers username + session_id.",
        success_response_json=(
            '{"success":1,"ok":true,"count":N,"users":[{"id":3518,"user_id":3518,'
            '"username":"spiritual","role":"admin","tenant_id":"spiritual","email":null}]}'
        ),
        error_codes="401 invalid credentials | 403 not super_admin",
        frontend_bind_notes=(
            "Bind dropdown options to users[]. Display label: username (id). "
            "On select, store selected id and call menu-privileges/get. "
            "Helper: menuPrivilegesApi.users()"
        ),
        curl=curl_json(
            "/api/auth/menu-privileges/users",
            "{}",
            username="Customercare",
            session="3042_1794914340_c8f3a72d9e6b",
        ),
    ),
    row(
        flow_order=3,
        ui_screen="Privileges panel — load checkboxes after dropdown select",
        api_name="Menu privileges get",
        what_it_does=(
            "Returns selected user's menu privileges as active/inactive map + "
            "items[] for checkbox UI. Superadmin target is read-only "
            "(all active, editable=false)."
        ),
        url=f"{BASE}/api/auth/menu-privileges/get",
        auth_headers=SA_H,
        who_can_call="super_admin",
        request_body_json='{"id":3518}',
        optional_body_fields="user_id — alias of id",
        request_field_details=(
            "id (int, required) = admins.id of selected dropdown user | "
            "user_id (int, optional alias)"
        ),
        success_response_json=(
            '{"success":1,"ok":true,"id":3518,"user_id":3518,"username":"spiritual","role":"admin",'
            '"skip_grant_check":false,"editable":true,'
            '"menu_ids":["graphic","chats"],'
            '"privileges":{"graphic":true,"chats":true,"profile":false,"customer":false,'
            '"website_crawler":false,"setup_chatbot":false,"menu":false},'
            '"items":[{"key":"graphic","active":true},{"key":"chats","active":true},'
            '{"key":"profile","active":false}]}'
        ),
        error_codes="400 id required/invalid | 401 | 403 | 404 admin not found",
        frontend_bind_notes=(
            "Privilege keys: graphic, chats, profile, customer, website_crawler, "
            "setup_chatbot, menu. Prefer privileges{} or items[].active for checkboxes. "
            "If editable===false do not allow Save. Helper: menuPrivilegesApi.get({id})"
        ),
        curl=curl_json(
            "/api/auth/menu-privileges/get",
            '{"id":3518}',
            username="Customercare",
            session="3042_1794914340_c8f3a72d9e6b",
        ),
    ),
    row(
        flow_order=4,
        ui_screen="Privileges panel — Save button",
        api_name="Menu privileges save",
        what_it_does=(
            "Saves active/inactive menu grants for selected admin/sub_admin. "
            "Cannot save for superadmin (always full menus)."
        ),
        url=f"{BASE}/api/auth/menu-privileges/save",
        auth_headers=SA_H,
        who_can_call="super_admin",
        request_body_json=(
            '{"id":3518,"privileges":{"graphic":true,"chats":true,"profile":false,'
            '"customer":false,"website_crawler":false,"setup_chatbot":false,"menu":false}}'
        ),
        optional_body_fields=(
            "user_id (alias of id) | menu_ids (string[]) | privileges_ids (int[])"
        ),
        request_field_details=(
            "id (int, required) | privileges (object): keys "
            "graphic|chats|profile|customer|website_crawler|setup_chatbot|menu "
            "with boolean true=active"
        ),
        success_response_json=(
            '{"success":1,"ok":true,"id":3518,"user_id":3518,"username":"spiritual",'
            '"menu_ids":["graphic","chats"],'
            '"privileges":{"graphic":true,"chats":true,"profile":false,"customer":false,'
            '"website_crawler":false,"setup_chatbot":false,"menu":false},'
            '"items":[...],"grants":[...]}'
        ),
        error_codes="400 cannot save for superadmin / invalid target | 401 | 403 | 404",
        frontend_bind_notes=(
            "Send checkbox state as privileges{}. Helper: menuPrivilegesApi.save({id, privileges})"
        ),
        curl=curl_json(
            "/api/auth/menu-privileges/save",
            '{"id":3518,"privileges":{"graphic":true,"chats":true,"profile":false,'
            '"customer":false,"website_crawler":false,"setup_chatbot":false,"menu":false}}',
            username="Customercare",
            session="3042_1794914340_c8f3a72d9e6b",
        ),
    ),
    row(
        flow_order=5,
        ui_screen="Superadmin — Onboarded users page",
        api_name="Onboarding users list",
        what_it_does=(
            "Lists all company admin + sub_admin users for customer_care "
            "onboarded-users view (tenant_id + onboarding_approved)."
        ),
        url=f"{BASE}/api/auth/onboarding-users",
        auth_headers=SA_H,
        who_can_call="customer_care / Customercare (require_customer_care)",
        request_body_json="{}",
        request_field_details="Empty JSON body. Auth via headers only.",
        success_response_json=(
            '{"success":1,"count":N,"users":[{"id":12234,"username":"japan","email":null,'
            '"role":"admin","tenant_id":"a1b2c3d4e5f6","created_at":"...",'
            '"onboarding_approved":true}]}'
        ),
        error_codes="401 | 403 not customer_care",
        frontend_bind_notes="Helper: adminsApi.onboardingUsers()",
        curl=curl_json(
            "/api/auth/onboarding-users",
            "{}",
            username="Customercare",
            session="3042_1794914340_c8f3a72d9e6b",
        ),
    ),
    row(
        flow_order=6,
        ui_screen="Company admin — Set up chatbot wizard (Finish)",
        api_name="First-login complete / Set up chatbot",
        what_it_does=(
            "Finishes onboarding for logged-in company admin. tenant_id comes from "
            "session admin — do NOT send tenant_id in body. Publishes profile v1 "
            "and unlocks console (onboarding_approved=true)."
        ),
        url=f"{BASE}/api/auth/first-login/complete",
        auth_headers=AUTH_H,
        who_can_call="role=admin with signup tenant_id and unpublished profile (version 0)",
        request_body_json=(
            '{"waba_phone_id":"+919876543210","mobile_number":"+919876543210",'
            '"snapshot":{"vertical":"it_software","display_name":"Japan Soft",'
            '"brand":{"name":"Japan Soft","bot_name":"Asha","tagline":"Software that ships",'
            '"website":"https://japansoft.example","support_email":"support@japansoft.example",'
            '"support_phone":"+919876543210"}}}'
        ),
        optional_body_fields="files | lane (kit|any) | upload_draft — prefer separate first-login/upload",
        request_field_details=(
            "waba_phone_id | mobile_number | snapshot.vertical | snapshot.display_name | "
            "snapshot.brand.*. tenant_id NOT in body."
        ),
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"<from session>","version":1,'
            '"vertical":"it_software","username":"japan","onboarding_approved":true,'
            '"tenant":{...},"upload":{"status":"published|failed"} optional}'
        ),
        error_codes=(
            "400 no tenant | 401 | 403 not company admin / setup_chatbot blocked | "
            "409 already published | 422 phone/profile | 404 tenant missing"
        ),
        frontend_bind_notes=(
            "Call on Finish. Prefer upload via first-login/upload after this succeeds. "
            "Helper: adminsApi.firstLoginComplete(...)"
        ),
        curl=curl_json(
            "/api/auth/first-login/complete",
            '{"waba_phone_id":"+919876543210","mobile_number":"+919876543210",'
            '"snapshot":{"vertical":"it_software","display_name":"Japan Soft",'
            '"brand":{"name":"Japan Soft","bot_name":"Asha","tagline":"Software that ships",'
            '"website":"https://japansoft.example","support_email":"support@japansoft.example",'
            '"support_phone":"+919876543210"}}}',
        ),
    ),
    row(
        flow_order=7,
        ui_screen="Company admin — Set up chatbot wizard (Documents upload)",
        api_name="First-login upload",
        what_it_does=(
            "Uploads kit/brochure after first-login/complete. Stages + publishes "
            "document into the signup tenant. tenant_id from session — not in body. "
            "Send REAL base64 file bytes (never placeholder BASE64_PDF)."
        ),
        url=f"{BASE}/api/auth/first-login/upload",
        auth_headers=AUTH_H,
        who_can_call="role=admin after first-login/complete (profile version >= 1)",
        request_body_json=(
            '{"lane":"any","files":[{"filename":"manual.pdf","content":"<REAL_BASE64_PDF>"}]}'
        ),
        optional_body_fields="upload_draft (staged bifurcation object from kit widget) | lane kit|any",
        request_field_details=(
            "files[].filename (str) | files[].content (real base64, not BASE64_PDF) | "
            "and/or upload_draft (object). Provide at least one."
        ),
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"<session>","username":"japan",'
            '"upload":{"status":"published","summary":{...}}}'
        ),
        error_codes=(
            "401 | 403 not company admin / setup_chatbot blocked | "
            "400 no tenant | 409 complete first | 404 tenant missing | "
            "422 provide files and/or upload_draft | 500 Upload failed: …"
        ),
        frontend_bind_notes=(
            "Wizard uses upload_draft from OnboardingKitWidget when available. "
            "For curl: base64 a real PDF into content — never the literal string BASE64_PDF. "
            "Helper: adminsApi.firstLoginUpload({lane, files|upload_draft})"
        ),
        curl=(
            f"curl --location '{BASE}/api/auth/first-login/upload' "
            "--header 'Content-Type: application/json' "
            "--header 'username: japan' "
            "--header 'session_id: YOUR_SESSION' "
            "--data-binary @first_login_upload.json"
        ),
    ),
]

# ── WhatsApp Menu (from apis notes) ─────────────────────────────────────────
MENU_ROWS = [
    row(
        flow_order=1,
        ui_screen="WhatsApp Menu page — load list",
        api_name="Menu list",
        what_it_does=(
            "Returns the session tenant WhatsApp menu (document upload / AI bifurcation "
            "+ manual edits). Tenant from username+session_id — do not send tenant_id."
        ),
        url=f"{BASE}/api/admin/tenants/menu/list",
        auth_headers=AUTH_H,
        who_can_call="admin / sub_admin with tenant session (authorize_tenant_access)",
        request_body_json="{}",
        request_field_details="Empty body. Auth headers only.",
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"c","has_draft":false,"current_version":1,'
            '"menu":{"key":"kb_main","header":"","body":"","footer":"","button_text":"Show Options",'
            '"buttons":[{"id":"our_packages","title":"Our Packages","description":"Browse trips",'
            '"section":"General","icon":"","sort_order":0,"enabled":true,"requires_feature":null,'
            '"out_of_hours_only":false,"flow":null,"intent":null}]},'
            '"count":1,"live_menu":{...}|null}'
        ),
        error_codes="401 | 403 no tenant / access denied",
        frontend_bind_notes=(
            "Bind table to menu.buttons[]. Use live_menu for published copy comparison. "
            "Tenant is session-scoped."
        ),
        curl=curl_json("/api/admin/tenants/menu/list", "{}"),
    ),
    row(
        flow_order=2,
        ui_screen="WhatsApp Menu page — Add",
        api_name="Menu add",
        what_it_does=(
            "Adds one menu option. Id auto-slugged from title if omitted. "
            "publish=true publishes draft immediately."
        ),
        url=f"{BASE}/api/admin/tenants/menu/add",
        auth_headers=AUTH_H,
        who_can_call="admin with tenant write access",
        request_body_json=(
            '{"title":"Our Packages","description":"Browse trips","section":"General",'
            '"enabled":true,"publish":true}'
        ),
        optional_body_fields=(
            "id | flow | intent | sort_order | icon | requires_feature | "
            "out_of_hours_only | publish:false for draft-only"
        ),
        request_field_details="title (required, max 24) | description (max 72) | section | enabled | publish",
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":N,'
            '"publish":{"status":"published","version":N}|{"status":"no_draft"}|null}'
        ),
        error_codes=(
            "400 title required | 409 id already exists | "
            "422 id format | 401 | 403 | 422 draft validation"
        ),
        frontend_bind_notes="After add, refresh list from response.menu or call menu/list.",
        curl=curl_json(
            "/api/admin/tenants/menu/add",
            '{"title":"Our Packages","description":"Browse trips","section":"General","publish":true}',
        ),
    ),
    row(
        flow_order=3,
        ui_screen="WhatsApp Menu page — Edit",
        api_name="Menu update",
        what_it_does="Updates an existing option by id (title/description/section/enabled/flow/intent/…).",
        url=f"{BASE}/api/admin/tenants/menu/update",
        auth_headers=AUTH_H,
        who_can_call="admin with tenant write access",
        request_body_json=(
            '{"id":"our_packages","title":"Packages","description":"Updated",'
            '"enabled":true,"publish":true}'
        ),
        optional_body_fields="section | flow | intent | sort_order | icon | requires_feature | out_of_hours_only",
        request_field_details="id (required) | title required when provided path updates button",
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":N,"publish":{...}|null}'
        ),
        error_codes="400 id/title required | 404 menu id not found | 401 | 403 | 422",
        frontend_bind_notes="Omitted fields keep previous values where applicable.",
        curl=curl_json(
            "/api/admin/tenants/menu/update",
            '{"id":"our_packages","title":"Packages","description":"Updated text","publish":true}',
        ),
    ),
    row(
        flow_order=4,
        ui_screen="WhatsApp Menu page — Delete",
        api_name="Menu delete",
        what_it_does="Deletes a menu option. Uses tombstone so vertical defaults cannot bring it back.",
        url=f"{BASE}/api/admin/tenants/menu/delete",
        auth_headers=AUTH_H,
        who_can_call="admin with tenant write access",
        request_body_json='{"id":"our_packages","publish":true}',
        optional_body_fields="publish:false for draft-only delete",
        request_field_details="id (required)",
        success_response_json=(
            '{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":N,"publish":{...}|null}'
        ),
        error_codes="400 id required | 404 menu id not found | 401 | 403 | 422",
        frontend_bind_notes="Tombstone __remove__ prevents defaults from resurrecting the row.",
        curl=curl_json(
            "/api/admin/tenants/menu/delete",
            '{"id":"our_packages","publish":true}',
        ),
    ),
]

# ── Chats / Inbox (from apis notes) ─────────────────────────────────────────
CHATS_ROWS = [
    row(
        flow_order=1,
        ui_screen="Chats — Inbox list",
        api_name="Load chats / Inbox queue",
        what_it_does=(
            "Loads live inbox queue for the session tenant (handover + recent chats). "
            "Tenant from username+session_id."
        ),
        url=f"{BASE}/api/admin/tenants/inbox",
        auth_headers=AUTH_H,
        who_can_call="admin/sub_admin with view_inbox",
        request_body_json="{}",
        optional_body_fields="include_resolved (bool, default false)",
        request_field_details="include_resolved optional. Empty {} lists open/handoff queue.",
        success_response_json=(
            '{"success":1,"queue":[{"wa_id":"919512777899","name":"Customer","last_message":"",'
            '"last_message_at":null,"turns":0,"bot_state":null,"handover_mode":"bot",'
            '"assigned_agent_id":null,"resolved":false}],"count":0,"handoff_count":0}'
        ),
        error_codes="401 | 403 view_inbox / no tenant",
        frontend_bind_notes="Sort UI: human handoffs first. Helper uses tenants inbox API.",
        curl=curl_json("/api/admin/tenants/inbox", "{}"),
    ),
    row(
        flow_order=2,
        ui_screen="Chats — Open thread",
        api_name="Open chat thread",
        what_it_does="Loads message history for one WhatsApp customer (wa_id).",
        url=f"{BASE}/api/admin/tenants/chat/thread",
        auth_headers=AUTH_H,
        who_can_call="view_inbox OR chat_history",
        request_body_json='{"wa_id":"919512777899","limit":300}',
        optional_body_fields="limit (default 300, max 1000)",
        request_field_details="wa_id (required string) | limit (int)",
        success_response_json=(
            '{"success":1,"wa_id":"919512777899","messages":[{"id":1,"wa_id":"919512777899",'
            '"sender_name":"…","message":"…","response":"…","route":"…","created_at":"…",'
            '"tenant_id":"c","user_message":"…"}]}'
        ),
        error_codes="401 | 403 | 404 conversation not in tenant | 422 limit > 1000",
        frontend_bind_notes="Display user_message preferentially. Poll or SSE for live updates.",
        curl=curl_json(
            "/api/admin/tenants/chat/thread",
            '{"wa_id":"919512777899","limit":300}',
        ),
    ),
    row(
        flow_order=3,
        ui_screen="Chats — Take over / Hand back",
        api_name="Inbox handover",
        what_it_does=(
            "Switch conversation to human (mode=human) or hand back to bot (mode=bot)."
        ),
        url=f"{BASE}/api/admin/tenants/inbox/handover",
        auth_headers=AUTH_H,
        who_can_call="view_inbox",
        request_body_json='{"wa_id":"919512777899","mode":"human"}',
        optional_body_fields='mode "bot" to hand back',
        request_field_details='wa_id (required) | mode ("bot"|"human")',
        success_response_json=(
            '{"success":1,"status":"ok","wa_id":"919512777899","mode":"human"}'
        ),
        error_codes="400 mode must be bot or human | 401 | 403",
        frontend_bind_notes='Take over: mode=human. Hand back: mode=bot.',
        curl=curl_json(
            "/api/admin/tenants/inbox/handover",
            '{"wa_id":"919512777899","mode":"human"}',
        ),
    ),
    row(
        flow_order=4,
        ui_screen="Chats — Resolve",
        api_name="Inbox resolve",
        what_it_does=(
            "Ends human handover. If reply=true, sends the fixed resolved thank-you message."
        ),
        url=f"{BASE}/api/admin/tenants/inbox/resolve",
        auth_headers=AUTH_H,
        who_can_call="view_inbox",
        request_body_json='{"wa_id":"919512777899","reply":true}',
        optional_body_fields="reply (bool) — send notification message",
        request_field_details="wa_id (required) | reply (bool)",
        success_response_json=(
            '{"success":1,"status":"ok","wa_id":"919512777899","notified":true,'
            '"message":"Thank you for your patience! Your query has been resolved. '
            'The chatbot is now available if you need anything else. 🙏"}'
        ),
        error_codes="401 | 403",
        frontend_bind_notes="After resolve, refresh inbox queue.",
        curl=curl_json(
            "/api/admin/tenants/inbox/resolve",
            '{"wa_id":"919512777899","reply":true}',
        ),
    ),
    row(
        flow_order=5,
        ui_screen="Chats — Send reply",
        api_name="Inbox reply",
        what_it_does="Sends an agent text (and optional attachment URL) to the customer via WhatsApp.",
        url=f"{BASE}/api/admin/tenants/inbox/reply",
        auth_headers=AUTH_H,
        who_can_call="view_inbox",
        request_body_json='{"wa_id":"919512777899","message":"Hello from admin"}',
        optional_body_fields=(
            'attachment:{url,type,media_type,name} — after uploading via inbox/attach'
        ),
        request_field_details="wa_id (required) | message and/or attachment required",
        success_response_json=(
            '{"success":1,"status":"ok","wa_id":"919512777899","sent":true}'
        ),
        error_codes=(
            "400 message or attachment required | 404 conversation not in tenant | "
            "502 WhatsApp message could not be sent | 401 | 403"
        ),
        frontend_bind_notes="Keeps handover in human mode. Refresh thread after send.",
        curl=curl_json(
            "/api/admin/tenants/inbox/reply",
            '{"wa_id":"919512777899","message":"Hello from admin"}',
        ),
    ),
    row(
        flow_order=6,
        ui_screen="Chats — Upload attachment",
        api_name="Inbox attach",
        what_it_does=(
            "Hosts a file for WhatsApp delivery. Prefers multipart file; also accepts "
            "JSON {filename, content base64, media_type}. Returns public url for reply.attachment."
        ),
        url=f"{BASE}/api/admin/tenants/inbox/attach",
        auth_headers=AUTH_H,
        who_can_call="view_inbox",
        request_body_json=(
            '{"filename":"file.pdf","content":"<REAL_BASE64>","media_type":"application/pdf"}'
        ),
        optional_body_fields="multipart form field `file` (preferred over JSON)",
        request_field_details=(
            "JSON: filename + content (real base64) + media_type OR multipart file. "
            "Do not send placeholder BASE64_CONTENT."
        ),
        success_response_json=(
            '{"success":1,"url":"https://…/api/uploads/chat/…","local_url":"/api/uploads/chat/…",'
            '"name":"file.pdf","type":"document","size":12345,"media_type":"application/pdf"}'
        ),
        error_codes=(
            "400 multipart/JSON required / empty file | 413 too large | 401 | 403"
        ),
        frontend_bind_notes=(
            "Then call inbox/reply with attachment:{url,type,media_type,name} from this response. "
            "Prefer multipart in UI."
        ),
        curl=(
            f"curl --location '{BASE}/api/admin/tenants/inbox/attach' "
            "--header 'username: japan' "
            "--header 'session_id: YOUR_SESSION' "
            "--form 'file=@/path/to/file.pdf'"
        ),
    ),
    row(
        flow_order=7,
        ui_screen="Chats — Send interactive menu",
        api_name="Inbox send menu",
        what_it_does="Sends the tenant's published interactive WhatsApp list menu during human handover.",
        url=f"{BASE}/api/admin/tenants/inbox/menu",
        auth_headers=AUTH_H,
        who_can_call="view_inbox",
        request_body_json='{"wa_id":"919512777899"}',
        request_field_details="wa_id (required)",
        success_response_json=(
            '{"success":1,"status":"ok","wa_id":"919512777899","sent":true}'
        ),
        error_codes=(
            "400 no enabled menu options | 404 conversation not in tenant | "
            "502 menu could not be sent | 401 | 403"
        ),
        frontend_bind_notes="Requires published menu buttons. Forces human handover after send.",
        curl=curl_json(
            "/api/admin/tenants/inbox/menu",
            '{"wa_id":"919512777899"}',
        ),
    ),
]


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows -> {path}")


def main() -> None:
    # One combined CSV only (auth + menu + chats from the ``apis`` notes file)
    combined: list[dict] = []
    n = 1
    for group in (AUTH_ROWS, MENU_ROWS, CHATS_ROWS):
        for r in group:
            item = dict(r)
            item["flow_order"] = n
            n += 1
            combined.append(item)
    write_csv(ROOT / "frontend-bind-apis.csv", combined)


if __name__ == "__main__":
    main()
