"""Build CSV of sample responses for every curl in the project ``apis`` notes file."""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apis-responses.csv"
BASE = "http://192.168.0.122:9000"

FIELDS = [
    "flow_order",
    "ui_screen",
    "api_name",
    "http_method",
    "url",
    "auth_headers",
    "request_body_json",
    "response_json",
    "curl",
]


def row(**kwargs):
    out = {k: "" for k in FIELDS}
    out["http_method"] = "POST"
    for k, v in kwargs.items():
        if k in FIELDS:
            out[k] = v
    return out


def curl(path: str, body: str, *, user: str = "Customercare", session: str = "YOUR_SESSION") -> str:
    return (
        f"curl --location '{BASE}{path}' "
        f"--header 'Content-Type: application/json' "
        f"--header 'username: {user}' "
        f"--header 'session_id: {session}' "
        f"--data '{body}'"
    )


ROWS: list[dict] = []
n = 0


def add(**kwargs):
    global n
    n += 1
    kwargs.setdefault("flow_order", n)
    ROWS.append(row(**kwargs))


# ── Signup ────────────────────────────────────────────────────────────────
add(
    ui_screen="Signup",
    api_name="Signup",
    url=f"{BASE}/api/auth/signup",
    auth_headers="(public — no auth)",
    request_body_json='{"username":"japan","id":"12234","password":"Secret1!","tenant_type":"automotive"}',
    response_json=(
        '{"success":1,"status":"ok","action":"created","user_id":12234,"id":12234,'
        '"username":"japan","tenant_id":"a1b2c3d4e5f6","tenant_type":"automotive",'
        '"session_id":"<token>","role":"admin","send2_validated":false}'
    ),
    curl=(
        f"curl --location '{BASE}/api/auth/signup' "
        "--header 'Content-Type: application/json' "
        "--data '{\"username\":\"japan\",\"id\":\"12234\",\"password\":\"Secret1!\","
        "\"tenant_type\":\"automotive\"}'"
    ),
)

# ── Unified dropdown (one call per page) ──────────────────────────────────
DROPDOWN_PAGES = [
    ("customer", "tenants"),
    ("chats", "tenants"),
    ("menu", "tenants"),
    ("crawler", "tenants"),
    ("audit", "tenants"),
    ("errors", "tenants"),
    ("privileges", "admins"),
]
TENANT_OPTION = (
    '{"id":"c","slug":"c","display_name":"Automobile","tenant_type":"automotive",'
    '"vertical":"automotive","user_id":12234,"username":"japan","role":"admin"}'
)
ADMIN_OPTION = (
    '{"id":12234,"user_id":12234,"username":"japan","role":"admin","tenant_id":"c"}'
)

for page, kind in DROPDOWN_PAGES:
    opt = ADMIN_OPTION if kind == "admins" else TENANT_OPTION
    add(
        ui_screen=f"Superadmin — {page} page dropdown",
        api_name=f"Dropdown ({page})",
        url=f"{BASE}/api/admin/dropdown",
        auth_headers="username: Customercare | session_id: YOUR_SESSION",
        request_body_json=f'{{"page":"{page}"}}',
        response_json=(
            f'{{"success":1,"page":"{page}","kind":"{kind}",'
            f'"options":[{opt}],"count":1}}'
        ),
        curl=curl("/api/admin/dropdown", f'{{"page":"{page}"}}'),
    )

# ── Unified page-data (after select) ──────────────────────────────────────
PAGE_DATA = [
    (
        "customer",
        '{"customers":[{"wa_id":"919512777899","name":"Ravi","phone":"919512777899",'
        '"email":"","city":"","message_count":3,"first_seen":"...","last_seen":"..."}],'
        '"count":1}',
    ),
    (
        "chats",
        '{"queue":[{"wa_id":"919512777899","name":"Ravi","last_message":"Hi",'
        '"last_message_at":"...","turns":2,"bot_state":null,"handover_mode":"bot",'
        '"assigned_agent_id":null,"resolved":false}],"count":1,"handoff_count":0}',
    ),
    (
        "menu",
        '{"ok":true,"tenant_id":"c","has_draft":false,"current_version":1,'
        '"menu":{"buttons":[{"id":"our_packages","title":"Our Packages","enabled":true}]},'
        '"count":1,"live_menu":null}',
    ),
    (
        "crawler",
        '{"ok":true,"tenant_id":"c","latest":{"id":1,"status":"done","url":"https://example.com"},'
        '"history":[{"id":1,"status":"done"}],"schedule":null}',
    ),
    (
        "audit",
        '{"events":[{"id":101,"action":"login","actor_username":"japan","tenant_id":"c",'
        '"created_at":"...","outcome":"success"}],"total":1,"limit":50,"offset":0}',
    ),
    (
        "errors",
        '{"count":1,"total":1,"offset":0,"has_more":false,'
        '"errors":[{"id":55,"api":"POST /api/admin/tenants/files/delete","http_status":403,'
        '"tenant_id":"c","message":"...","created_at":"..."}]}',
    ),
    (
        "privileges",
        '{"ok":true,"id":12234,"user_id":12234,"username":"japan","role":"admin",'
        '"editable":true,"items":[{"key":"graphic","active":true},{"key":"chats","active":true},'
        '{"key":"customer","active":false}]}',
    ),
    (
        "uploads",
        '{"files":[{"name":"note.pdf","module":"kb","size":12345,"tenant_id":"11"}],"count":1}',
    ),
    (
        "orders",
        '{"orders":[{"id":1,"order_number":"ORD-1","status":"placed","wa_id":"9195...",'
        '"customer_name":"Ravi"}],"count":1}',
    ),
    (
        "complaints",
        '{"complaints":[{"ticket_id":"T1","status":"open","wa_id":"9195...","subject":"..."}],'
        '"count":1,"open_count":1}',
    ),
    (
        "profile",
        '{"tenant_id":"c","vertical":"automotive","tenant_type":"automotive","version":1,'
        '"brand":{"name":"Automobile"},"features":{},"menu":{}}',
    ),
]

SELECTION = (
    '{"user_id":12234,"username":"japan","role":"admin","tenant_id":"c"}'
)

for page, data in PAGE_DATA:
    add(
        ui_screen=f"Superadmin — {page} page data after select",
        api_name=f"Page data ({page})",
        url=f"{BASE}/api/admin/page-data",
        auth_headers="username: Customercare | session_id: YOUR_SESSION",
        request_body_json=f'{{"page":"{page}","user_id":12234}}',
        response_json=(
            f'{{"success":1,"page":"{page}","selection":{SELECTION},"data":{data}}}'
        ),
        curl=curl("/api/admin/page-data", f'{{"page":"{page}","user_id":12234}}'),
    )

# ── Privileges save / onboarded / setup ───────────────────────────────────
add(
    ui_screen="Privileges — Save",
    api_name="Menu privileges save",
    url=f"{BASE}/api/auth/menu-privileges/save",
    auth_headers="username: Customercare | session_id: YOUR_SESSION",
    request_body_json=(
        '{"id":3518,"privileges":{"graphic":true,"chats":true,"profile":false,'
        '"customer":false,"website_crawler":false,"setup_chatbot":false,"menu":false}}'
    ),
    response_json=(
        '{"success":1,"ok":true,"id":3518,"user_id":3518,"username":"spiritual",'
        '"role":"admin","editable":true,"items":[{"key":"graphic","active":true},'
        '{"key":"chats","active":true}]}'
    ),
    curl=curl(
        "/api/auth/menu-privileges/save",
        '{"id":3518,"privileges":{"graphic":true,"chats":true,"profile":false,'
        '"customer":false,"website_crawler":false,"setup_chatbot":false,"menu":false}}',
    ),
)

add(
    ui_screen="Onboarded users",
    api_name="Onboarding users list",
    url=f"{BASE}/api/auth/onboarding-users",
    auth_headers="username: Customercare | session_id: YOUR_SESSION",
    request_body_json="{}",
    response_json=(
        '{"success":1,"count":1,"users":[{"id":12234,"username":"japan","email":null,'
        '"role":"admin","tenant_id":"c","created_at":"...","onboarding_approved":true,'
        '"company_name":"Automobile","website":null,"contact_number":null,"vertical":"automotive"}]}'
    ),
    curl=curl("/api/auth/onboarding-users", "{}"),
)

add(
    ui_screen="Set up chatbot",
    api_name="First-login complete",
    url=f"{BASE}/api/auth/first-login/complete",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json=(
        '{"waba_phone_id":"+919876543210","mobile_number":"+919876543210",'
        '"snapshot":{"vertical":"automotive","display_name":"Automobile",'
        '"brand":{"name":"Automobile","bot_name":"Asha","website":"https://example.com",'
        '"support_email":"a@example.com","support_phone":"+919876543210"}}}'
    ),
    response_json=(
        '{"success":1,"ok":true,"tenant_id":"c","version":1,"vertical":"automotive",'
        '"username":"japan","onboarding_approved":true}'
    ),
    curl=curl(
        "/api/auth/first-login/complete",
        '{"waba_phone_id":"+919876543210","mobile_number":"+919876543210",'
        '"snapshot":{"vertical":"automotive","display_name":"Automobile",'
        '"brand":{"name":"Automobile","bot_name":"Asha","website":"https://example.com",'
        '"support_email":"a@example.com","support_phone":"+919876543210"}}}',
        user="japan",
    ),
)

# ── Menu CRUD ─────────────────────────────────────────────────────────────
add(
    ui_screen="Menu — list",
    api_name="Menu list",
    url=f"{BASE}/api/admin/tenants/menu/list",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json="{}",
    response_json=(
        '{"success":1,"ok":true,"tenant_id":"c","has_draft":false,"current_version":1,'
        '"menu":{"buttons":[{"id":"our_packages","title":"Our Packages","enabled":true}]},'
        '"count":1,"live_menu":null}'
    ),
    curl=curl("/api/admin/tenants/menu/list", "{}", user="japan"),
)
add(
    ui_screen="Menu — add",
    api_name="Menu add",
    url=f"{BASE}/api/admin/tenants/menu/add",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"title":"Our Packages","description":"Browse trips","section":"General","publish":true}',
    response_json='{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":1,"publish":{"status":"published","version":2}}',
    curl=curl(
        "/api/admin/tenants/menu/add",
        '{"title":"Our Packages","description":"Browse trips","section":"General","publish":true}',
        user="japan",
    ),
)
add(
    ui_screen="Menu — update",
    api_name="Menu update",
    url=f"{BASE}/api/admin/tenants/menu/update",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"id":"our_packages","title":"Packages","description":"Updated","publish":true}',
    response_json='{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":1,"publish":{"status":"published","version":3}}',
    curl=curl(
        "/api/admin/tenants/menu/update",
        '{"id":"our_packages","title":"Packages","description":"Updated","publish":true}',
        user="japan",
    ),
)
add(
    ui_screen="Menu — delete",
    api_name="Menu delete",
    url=f"{BASE}/api/admin/tenants/menu/delete",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"id":"our_packages","publish":true}',
    response_json='{"success":1,"ok":true,"tenant_id":"c","menu":{...},"count":0,"publish":{"status":"published","version":4}}',
    curl=curl(
        "/api/admin/tenants/menu/delete",
        '{"id":"our_packages","publish":true}',
        user="japan",
    ),
)

# ── Chats ─────────────────────────────────────────────────────────────────
add(
    ui_screen="Chats — load inbox",
    api_name="Inbox queue",
    url=f"{BASE}/api/admin/tenants/inbox",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json="{}",
    response_json=(
        '{"success":1,"queue":[{"wa_id":"919512777899","name":"Customer","last_message":"",'
        '"last_message_at":null,"turns":0,"bot_state":null,"handover_mode":"bot",'
        '"assigned_agent_id":null,"resolved":false}],"count":1,"handoff_count":0}'
    ),
    curl=curl("/api/admin/tenants/inbox", "{}", user="japan"),
)
add(
    ui_screen="Chats — open thread",
    api_name="Chat thread",
    url=f"{BASE}/api/admin/tenants/chat/thread",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"wa_id":"919512777899","limit":300}',
    response_json=(
        '{"success":1,"wa_id":"919512777899","messages":[{"id":1,"wa_id":"919512777899",'
        '"message":"Hi","response":"Hello","created_at":"...","tenant_id":"c"}]}'
    ),
    curl=curl(
        "/api/admin/tenants/chat/thread",
        '{"wa_id":"919512777899","limit":300}',
        user="japan",
    ),
)
add(
    ui_screen="Chats — handover",
    api_name="Inbox handover",
    url=f"{BASE}/api/admin/tenants/inbox/handover",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"wa_id":"919512777899","mode":"human"}',
    response_json='{"success":1,"status":"ok","wa_id":"919512777899","mode":"human"}',
    curl=curl(
        "/api/admin/tenants/inbox/handover",
        '{"wa_id":"919512777899","mode":"human"}',
        user="japan",
    ),
)
add(
    ui_screen="Chats — resolve",
    api_name="Inbox resolve",
    url=f"{BASE}/api/admin/tenants/inbox/resolve",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"wa_id":"919512777899","reply":true}',
    response_json='{"success":1,"status":"ok","wa_id":"919512777899","resolved":true}',
    curl=curl(
        "/api/admin/tenants/inbox/resolve",
        '{"wa_id":"919512777899","reply":true}',
        user="japan",
    ),
)
add(
    ui_screen="Chats — reply",
    api_name="Inbox reply",
    url=f"{BASE}/api/admin/tenants/inbox/reply",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"wa_id":"919512777899","message":"Hello from admin"}',
    response_json='{"success":1,"status":"ok","wa_id":"919512777899","sent":true}',
    curl=curl(
        "/api/admin/tenants/inbox/reply",
        '{"wa_id":"919512777899","message":"Hello from admin"}',
        user="japan",
    ),
)
add(
    ui_screen="Chats — attach",
    api_name="Inbox attach",
    url=f"{BASE}/api/admin/tenants/inbox/attach",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json="(multipart file=...)",
    response_json='{"success":1,"status":"ok","wa_id":"919512777899","filename":"file.pdf","url":"..."}',
    curl=(
        f"curl --location '{BASE}/api/admin/tenants/inbox/attach' "
        "--header 'username: japan' --header 'session_id: YOUR_SESSION' "
        "--form 'file=@C:\\path\\to\\file.pdf'"
    ),
)
add(
    ui_screen="Chats — send menu",
    api_name="Inbox menu",
    url=f"{BASE}/api/admin/tenants/inbox/menu",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"wa_id":"919512777899"}',
    response_json='{"success":1,"status":"ok","wa_id":"919512777899","sent":true}',
    curl=curl("/api/admin/tenants/inbox/menu", '{"wa_id":"919512777899"}', user="japan"),
)

# ── Crawler / files ───────────────────────────────────────────────────────
add(
    ui_screen="Crawler — list runs",
    api_name="Crawl runs list",
    url=f"{BASE}/api/admin/tenants/crawl-runs",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"limit":20}',
    response_json=(
        '{"success":1,"ok":true,"tenant_id":"c","latest":{"id":1,"status":"done"},'
        '"history":[{"id":1,"status":"done"}],"schedule":null}'
    ),
    curl=curl("/api/admin/tenants/crawl-runs", '{"limit":20}', user="japan"),
)
add(
    ui_screen="Crawler — start",
    api_name="Start crawl",
    url=f"{BASE}/api/admin/tenants/crawl",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"url":"https://example.com","max_pages":20,"max_depth":3}',
    response_json='{"success":1,"ok":true,"run_id":1,"run":{"id":1,"status":"running","url":"https://example.com"}}',
    curl=curl(
        "/api/admin/tenants/crawl",
        '{"url":"https://example.com","max_pages":20,"max_depth":3}',
        user="japan",
    ),
)
add(
    ui_screen="Crawler — staged",
    api_name="Crawl staged",
    url=f"{BASE}/api/admin/tenants/crawl-runs/staged",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"run_id":1}',
    response_json='{"success":1,"ok":true,"run_id":1,"status":"staged","pages":[...],"offerings":[...]}',
    curl=curl("/api/admin/tenants/crawl-runs/staged", '{"run_id":1}', user="japan"),
)
add(
    ui_screen="Crawler — export",
    api_name="Crawl export",
    url=f"{BASE}/api/admin/tenants/crawl-runs/export",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"run_id":1,"format":"json"}',
    response_json='{"success":1,"ok":true,"run_id":1,"format":"json","payload":{...}}',
    curl=curl(
        "/api/admin/tenants/crawl-runs/export",
        '{"run_id":1,"format":"json"}',
        user="japan",
    ),
)
add(
    ui_screen="Files — list",
    api_name="Files list",
    url=f"{BASE}/api/admin/tenants/files",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json="{}",
    response_json='{"success":1,"files":[{"name":"note.pdf","module":"kb","size":12345,"status":"ready"}]}',
    curl=curl("/api/admin/tenants/files", "{}", user="japan"),
)
add(
    ui_screen="Files — upload",
    api_name="Files upload",
    url=f"{BASE}/api/admin/tenants/files/upload",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"filename":"note.pdf","content":"<REAL_BASE64>","module":"kb","media_type":"application/pdf"}',
    response_json='{"success":1,"status":"ok","filename":"note.pdf","module":"kb","chunks":N}',
    curl=curl(
        "/api/admin/tenants/files/upload",
        '{"filename":"note.pdf","content":"<REAL_BASE64>","module":"kb","media_type":"application/pdf"}',
        user="japan",
    ),
)
add(
    ui_screen="Files — delete",
    api_name="Files delete",
    url=f"{BASE}/api/admin/tenants/files/delete",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"filename":"note.pdf"}',
    response_json='{"success":1,"status":"ok","filename":"note.pdf","deleted_faq":true,"deleted_kb":true}',
    curl=curl("/api/admin/tenants/files/delete", '{"filename":"note.pdf"}', user="japan"),
)
add(
    ui_screen="Files — preview",
    api_name="Files preview",
    url=f"{BASE}/api/admin/tenants/files/preview",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"filename":"note.pdf"}',
    response_json="(binary FileResponse — application/pdf inline)",
    curl=curl("/api/admin/tenants/files/preview", '{"filename":"note.pdf"}', user="japan"),
)
add(
    ui_screen="Files — download",
    api_name="Files download",
    url=f"{BASE}/api/admin/tenants/files/download",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"filename":"note.pdf"}',
    response_json="(binary FileResponse — attachment)",
    curl=curl("/api/admin/tenants/files/download", '{"filename":"note.pdf"}', user="japan"),
)
add(
    ui_screen="Files — bifurcate existing",
    api_name="Bifurcate existing",
    url=f"{BASE}/api/admin/tenants/files/bifurcate-existing",
    auth_headers="username: japan | session_id: YOUR_SESSION",
    request_body_json='{"filenames":["note.pdf"],"auto_publish":false}',
    response_json='{"success":1,"ok":true,"tenant_id":"c","stats":{"products":0,"faqs":N,"kb":N}}',
    curl=curl(
        "/api/admin/tenants/files/bifurcate-existing",
        '{"filenames":["note.pdf"],"auto_publish":false}',
        user="japan",
    ),
)

# ── Legacy admins list + audit ────────────────────────────────────────────
add(
    ui_screen="Legacy admins dropdown",
    api_name="Auth admins list",
    url=f"{BASE}/api/auth/admins",
    auth_headers="username: Customercare | session_id: YOUR_SESSION",
    request_body_json="{}",
    response_json=(
        '{"success":1,"admins":[{"id":12234,"user_id":12234,"username":"japan",'
        '"role":"admin","tenant_id":"c"}]}'
    ),
    curl=curl("/api/auth/admins", "{}"),
)
add(
    ui_screen="Audit history",
    api_name="Audit history",
    url=f"{BASE}/api/admin/audit-history",
    auth_headers="username: Customercare | session_id: YOUR_SESSION",
    request_body_json='{"actor_id":1801,"limit":50,"offset":0,"sort_by":"created_at","sort_order":"desc"}',
    response_json=(
        '{"success":1,"events":[{"id":101,"action":"login","actor_username":"Test!ing",'
        '"tenant_id":"c","created_at":"...","outcome":"success"}],"total":1,"limit":50,"offset":0}'
    ),
    curl=curl(
        "/api/admin/audit-history",
        '{"actor_id":1801,"limit":50,"offset":0,"sort_by":"created_at","sort_order":"desc"}',
    ),
)


def main():
    with OUT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(ROWS)
    print(f"Wrote {len(ROWS)} rows → {OUT}")


if __name__ == "__main__":
    main()
