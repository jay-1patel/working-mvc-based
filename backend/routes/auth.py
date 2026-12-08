import json
import logging
import re
import secrets
import hmac
import base64
import hashlib
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, field_validator
from core.send2_auth import (
    admin_username_candidates,
    decode_stored_username,
    encode_send2_username,
    normalize_login_username,
)

from database import (
    count_admins,
    create_admin as db_create_admin,
    delete_admin,
    get_admin_by_id,
    get_admin_by_username,
    get_db_context,
    record_admin_audit_event,
    list_admin_records,
    count_admins_by_role,
    update_admin as db_update_admin,
    update_admin_email,
    update_admin_record,
)
from db.core import use_mongodb

logger = logging.getLogger("chiki_webhook")

# SECURITY FIX: Rate limiting for auth endpoints
try:
    from slowapi import Limiter
    from slowapi.util import get_remote_address
    from slowapi.errors import RateLimitExceeded
    import os as _os
    import sys as _sys
    _IS_TESTING = (
        "pytest" in _sys.modules
        or "unittest" in _sys.modules
        or any("pytest" in str(arg) or "unittest" in str(arg) for arg in _sys.argv)
        or _os.environ.get("TESTING", "").lower() in ("true", "1", "yes")
        or "PYTEST_CURRENT_TEST" in _os.environ
    )
    RATE_LIMIT_ENABLED = not _IS_TESTING
except ImportError:
    RATE_LIMIT_ENABLED = False
    logger.warning("slowapi not installed - rate limiting disabled. Install with: pip install slowapi")

# Configure limiter if available
limiter = Limiter(key_func=get_remote_address, enabled=RATE_LIMIT_ENABLED) if RATE_LIMIT_ENABLED else None

# SECURITY FIX: Password complexity requirements
MIN_PASSWORD_LENGTH = 12
MIN_PASSWORD_SCORE = 3  # 0-4 scale (zxcvbn)
# Rate limit exception handler. Registered on the FastAPI app in main.py --
# APIRouter has no exception_handler method.
async def rate_limit_exceeded_handler(request: Request, exc):
    try:
        from core.api_response import json_fail
    except ImportError:
        from backend.core.api_response import json_fail

    request.state.api_code = 429
    request.state.api_success = 0
    return json_fail(
        f"Too many requests. Try again in {exc.detail} seconds.",
        429,
        headers={"X-Api-Code": "429"},
    )

router = APIRouter(prefix="/api/auth")
security = HTTPBasic(auto_error=False)

ALL_PERMISSIONS = {
    "manage_admins": "Manage admins (add/edit/delete)",
    "upload_faq": "Upload FAQ files",
    "upload_kb": "Upload KB files",
    "view_files": "View uploaded files",
    "delete_files": "Delete uploaded files",
    "view_products": "View products",
    "edit_delete_products": "Edit/delete products",
    "add_product": "Add products/services to the catalogue",
    "edit_product": "Edit catalogue entries",
    "delete_product": "Remove catalogue entries",
    "manage_services": "Add/edit/delete services",
    "manage_projects": "Edit the projects page",
    "manage_technologies": "Edit the technologies page",
    "manage_careers": "Edit the careers page",
    "manage_benefits": "Edit the benefits page",
    "manage_operations": "Manage operations (products, menus, prices, schemes, campaigns)",
    "chat": "Use admin chat",
    "chat_history": "View chat history",
    "catalogue_new_arrival": "Manage brochure and new releases",
    "view_orders": "View orders",
    "manage_orders": "Edit/delete orders",
    "view_complaints": "View complaints",
    "manage_complaints": "Handle complaints (reply/resolve)",
    "view_customers": "View customers",
    "view_analytics": "View analytics",
    "view_inbox": "Live inbox",
    "view_campaigns": "Campaigns",
    "manage_campaigns": "Create/edit/delete campaigns",
    "view_distributors": "Distributors",
    "manage_distributors": "Add/edit/delete distributors",
}

SUPER_ADMIN_PERMISSIONS = {k: True for k in ALL_PERMISSIONS}

# Customer-care super admin may list tenant users and open their live sessions
# (login-as) without regenerating the target's session id.
CUSTOMER_CARE_USERNAME = "customer_care"
CUSTOMER_CARE_ADMIN_ID = 3042

# ---------- permission helpers ----------

def _parse_permissions(raw, default_all: bool = False) -> dict:
    perms = {k: default_all for k in ALL_PERMISSIONS}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = None
    if isinstance(raw, dict):
        for key in ALL_PERMISSIONS:
            if key in raw:
                perms[key] = bool(raw[key])
    return perms

def _effective_permissions(role: str, raw) -> dict:
    """Super admins always get everything; admins and sub admins get exactly
    what is stored. An admin is created with every permission on, and a super
    admin can then edit the switches down — the stored set is the truth."""
    if role == "super_admin":
        return dict(SUPER_ADMIN_PERMISSIONS)
    if role == "admin":
        # Rows that predate the permissions column (seeded with its '{}'
        # default) never chose a set — keep them fully enabled rather than
        # locking the tenant's admin out.
        empty = raw is None or raw == {} or (
            isinstance(raw, str) and raw.strip() in ("", "{}", "null")
        )
        if empty:
            return dict(SUPER_ADMIN_PERMISSIONS)
        return _parse_permissions(raw)
    return _parse_permissions(raw)

def has_permission(admin: dict, perm: str) -> bool:
    if not admin:
        return False
    if admin.get("role") == "super_admin":
        return True
    return bool(admin.get("permissions", {}).get(perm))

def require_permission(perm: str):
    def dependency(request: Request = None, current_admin: dict = Depends(get_current_admin)):
        if not has_permission(current_admin, perm):
            raise HTTPException(status_code=403, detail="You do not have permission to perform this action")
        if request is not None:
            ensure_super_admin_view_only(current_admin, request.method, request.url.path)
        return current_admin
    return dependency

def require_tenant_admin_permission(perm: str):
    """Tenant-scoped guard. A super admin sees every tenant; anyone else must
    be assigned to this exact tenant and hold `perm`."""
    def dependency(tenant_id: str, request: Request = None, current_admin: dict = Depends(get_current_admin)) -> dict:
        if not current_admin:
            raise HTTPException(status_code=403, detail="You do not have access to this tenant")
        if current_admin.get("role") == "super_admin":
            if request is not None:
                ensure_super_admin_view_only(current_admin, request.method, request.url.path)
            return current_admin
        if current_admin.get("tenant_id") != tenant_id:
            raise HTTPException(status_code=403, detail="You do not have access to this tenant")
        if not has_permission(current_admin, perm):
            raise HTTPException(status_code=403, detail="You do not have permission to perform this action")
        return current_admin
    return dependency

def require_super_admin_permission(perm: str):
    """Platform-wide guard for the legacy global endpoints: super admins only."""
    def dependency(current_admin: dict = Depends(get_current_admin)) -> dict:
        if not current_admin or not has_permission(current_admin, perm) or current_admin.get("role") != "super_admin":
            raise HTTPException(status_code=403, detail="Super admin access required")
        return current_admin
    return dependency

# ── Super-admin view-only guard (role-panels design, Phase 6 core) ─────────
# Decided rule: a super admin has system powers only — tenants, people,
# approvals, audit — and is VIEW-ONLY inside a tenant. They must never write
# a tenant's own data: no uploads, content edits, publishes, campaign sends,
# inbox replies, token mint/revoke or version rollbacks. Hiding the buttons
# in the console is not enforcement, so the check lives here, in the central
# permission helpers, plus a middleware twin in core/middleware.py for the
# routers that do not pass through these helpers.
#
# A super admin KEEPS (allowlist below): auth/people management, tenant
# creation and permanent tenant deletion, the active-test-tenant switch,
# approval decisions (tenant change requests + API access requests), and
# platform maintenance (log clearing, index rebuild). Everything else that
# writes tenant data is refused with 403 for a super-admin principal.
# Tenant-scoped API tokens are NOT admin principals and are unaffected:
# a tenant's own token keeps its publish/read capability for its tenant.

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

READ_ONLY_POST_PATHS = frozenset({
    "/api/admin/dashboard/overview",
    "/api/admin/errors",
    "/api/admin/dropdown",
    "/api/admin/page-data",
    "/api/admin/tenants/list",
    "/api/admin/tenants/dropdown",
    "/api/admin/tenants/conversations",
    "/api/admin/tenants/conversations/detail",
    "/api/admin/tenants/chat/thread",
    "/api/admin/tenants/chat-history",
    "/api/admin/tenants/inbox",
    "/api/admin/tenants/agents",
    "/api/admin/tenants/complaints",
    "/api/admin/tenants/customers",
    "/api/admin/tenants/customers/export",
    "/api/admin/tenants/resolved",
    "/api/admin/tenants/crawl-runs",
    "/api/admin/tenants/crawl-runs/staged",
    "/api/admin/tenants/crawl-runs/export",
    "/api/admin/tenants/files",
    "/api/admin/tenants/files/preview",
    "/api/admin/tenants/files/download",
    "/api/admin/tenants/knowledge-gaps",
    "/api/admin/tenants/send2-credentials/status",
    "/api/admin/tenants/active-test-tenant/current",
    "/api/admin/onboarding-kits/list",
    "/api/admin/tenant-change-requests",
    "/api/admin/integration-requests",
    "/api/admin/audit-history",
    "/api/admin/audit-statistics",
    "/api/admin/audit-export",
    "/api/tenant-change-requests/mine",
    "/api/integration-requests/mine",
    "/api/auth/status",
    "/api/auth/me",
    "/api/auth/admins",
})

BODY_TENANT_POST_PATHS = frozenset({
    "/api/admin/tenants/conversations",
    "/api/admin/tenants/conversations/detail",
    "/api/admin/tenants/chat/thread",
    "/api/admin/tenants/chat-history",
    "/api/admin/tenants/inbox",
    "/api/admin/tenants/inbox/handover",
    "/api/admin/tenants/inbox/assign",
    "/api/admin/tenants/inbox/resolve",
    "/api/admin/tenants/inbox/reply",
    "/api/admin/tenants/inbox/attach",
    "/api/admin/tenants/agents",
    "/api/admin/tenants/complaints",
    "/api/admin/tenants/complaints/update",
    "/api/admin/tenants/complaints/reply",
    "/api/admin/tenants/complaints/delete",
    "/api/admin/tenants/customers",
    "/api/admin/tenants/customers/export",
    "/api/admin/tenants/resolved",
    "/api/admin/tenants/crawl",
    "/api/admin/tenants/crawl-runs",
    "/api/admin/tenants/crawl-runs/staged",
    "/api/admin/tenants/crawl-runs/export",
    "/api/admin/tenants/crawl-runs/approve",
    "/api/admin/tenants/crawl-runs/reject",
    "/api/admin/tenants/files",
    "/api/admin/tenants/files/upload",
    "/api/admin/tenants/files/bifurcate-existing",
    "/api/admin/tenants/files/preview",
    "/api/admin/tenants/files/download",
    "/api/admin/tenants/files/delete",
    "/api/admin/tenants/knowledge-gaps",
    "/api/admin/tenants/knowledge-gaps/resolve",
    "/api/admin/tenants/knowledge-gaps/create-faq",
    "/api/admin/tenants/send2-credentials/status",
})

# Path-param read POSTs that are not flat panel routes but must stay
# view-only for super admins (profile page load).
READ_ONLY_POST_PATH_PATTERNS = (
    re.compile(r"^/api/admin/tenants/[^/]+/detail$"),
    re.compile(r"^/api/admin/tenants/[^/]+/offerings/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/record-schema$"),
    re.compile(r"^/api/admin/tenants/[^/]+/orders$"),
    re.compile(r"^/api/admin/tenants/[^/]+/distributors/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/campaigns/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/campaigns/templates/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/campaigns/segments/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/campaigns/recipients$"),
    re.compile(r"^/api/admin/tenants/[^/]+/versions$"),
    re.compile(r"^/api/admin/tenants/[^/]+/versions/\d+$"),
    re.compile(r"^/api/admin/tenants/[^/]+/tokens/list$"),
    re.compile(r"^/api/admin/tenants/[^/]+/smoke$"),
    re.compile(r"^/api/tenants/[^/]+/callbacks/list$"),
    re.compile(r"^/api/tenants/[^/]+/integrations$"),
    re.compile(r"^/api/admin/onboarding-kits/[^/]+/[^/]+$"),
    re.compile(r"^/api/admin/tenant-change-requests/\d+/events$"),
    re.compile(r"^/api/admin/integration-requests/\d+/events$"),
    re.compile(r"^/api/admin/audit-history/\d+$"),
    re.compile(r"^/api/admin/menus$"),
    re.compile(r"^/api/admin/menus/[^/]+$"),
    re.compile(r"^/api/admin/menus/[^/]+/settings$"),
)

def is_read_only_post(method: str, path: str) -> bool:
    if (method or "").upper() != "POST":
        return False
    if (path or "") in READ_ONLY_POST_PATHS:
        return True
    return any(pattern.match(path or "") for pattern in READ_ONLY_POST_PATH_PATTERNS)

SUPER_ADMIN_ALLOWED_WRITE_PATTERNS = (
    re.compile(r"^/api/auth(?:/.*)?$"),  # people management, own password, OTP
    re.compile(r"^/api/admin/tenants$"),  # POST: create a tenant
    re.compile(r"^/api/admin/tenants/active-test-tenant$"),
    re.compile(r"^/api/admin/tenants/[^/]+/send2-credentials/resync$"),
    re.compile(r"^/api/admin/tenants/[^/]+$"),  # DELETE only (checked below)
    re.compile(r"^/api/admin/tenants/[^/]+/delete$"),  # POST twin of DELETE tenant
    re.compile(r"^/api/admin/tenant-change-requests/[^/]+/decision$"),
    re.compile(r"^/api/admin/integration-requests/[^/]+/decision$"),
    re.compile(r"^/api/admin/logs$"),  # platform maintenance
    re.compile(r"^/api/admin/rebuild-index$"),
    re.compile(r"^/faq/admin/rebuild$"),
)

# Path prefixes whose writes mutate a tenant's own data (tenant-scoped paths
# plus the legacy global single-tenant surfaces for the same data).
TENANT_DATA_WRITE_PREFIXES = (
    "/api/admin/tenants/",
    "/api/tenants/",
    "/api/admin/files",
    "/api/admin/products",
    "/api/admin/menus",
    "/api/admin/brochures",
    "/api/admin/upload",
    "/api/admin/analytics",
    "/api/admin/dynamic",
    "/api/admin/onboarding",
    "/api/admin/chat",
    "/api/complaints",
    "/api/inbox",
    "/api/orders",
    "/api/leads",
    "/catalog",
    # /api/test-simulator is capture-only diagnostics (no tenant publish /
    # approval surface) — super admins may use WhatsApp Tester.
    "/faq/admin",
)

def is_super_admin_allowed_write(method: str, path: str) -> bool:
    """System-power writes a super admin keeps, per the decided design."""
    method = (method or "").upper()
    if method not in WRITE_METHODS:
        return True
    for pattern in SUPER_ADMIN_ALLOWED_WRITE_PATTERNS:
        if pattern.match(path or ""):
            # The bare /api/admin/tenants/{id} pattern is the DELETE-tenant
            # system power only; a POST/PUT there is not a defined route.
            if pattern.pattern == r"^/api/admin/tenants/[^/]+$" and method != "DELETE":
                continue
            return True
    return False

def is_tenant_data_write(method: str, path: str) -> bool:
    """True when this request writes tenant data (vs a system power)."""
    method = (method or "").upper()
    if method not in WRITE_METHODS:
        return False
    if is_read_only_post(method, path):
        return False
    if is_super_admin_allowed_write(method, path):
        return False
    return any((path or "").startswith(prefix) for prefix in TENANT_DATA_WRITE_PREFIXES)

# Super may act on these five chat APIs only after a company admin is
# selected (user_id). Without user_id the view-only refusal stays as today.
SUPER_PANEL_INBOX_WRITE_PATHS = frozenset({
    "/api/admin/tenants/inbox/handover",
    "/api/admin/tenants/inbox/resolve",
    "/api/admin/tenants/inbox/reply",
    "/api/admin/tenants/inbox/attach",
    "/api/admin/tenants/inbox/menu",
})


def inbox_write_selects_company(path: str, body: bytes | None, content_type: str | None) -> bool:
    """True when a super-admin chat action carries a selected company user_id."""
    if (path or "") not in SUPER_PANEL_INBOX_WRITE_PATHS:
        return False
    raw = body or b""
    if not raw:
        return False
    ctype = (content_type or "").lower()
    if "application/json" in ctype or not ctype:
        try:
            payload = json.loads(raw)
        except Exception:
            payload = None
        if isinstance(payload, dict) and payload.get("user_id") not in (None, ""):
            return True
        if "application/json" in ctype:
            return False
    text = raw.decode("utf-8", errors="ignore")
    match = re.search(
        r'name="user_id"(?:[^>\r\n]*)\r?\n\r?\n\s*([^\r\n]+)',
        text,
    )
    return bool(match and match.group(1).strip())


def ensure_super_admin_view_only(admin: dict | None, method: str, path: str) -> None:
    """Refuse a tenant-data write attempted by a super-admin principal."""
    if not admin or admin.get("role") != "super_admin":
        return
    if is_tenant_data_write(method, path):
        raise HTTPException(
            status_code=403,
            detail=(
                "Super admins are view-only inside tenants: this change must "
                "come from the tenant's admin (and is approved by you)."
            ),
        )

# ---------- helpers ----------

def _public_username(username: str | None) -> str:
    """Return the plain username for API display (Team list, audit, identity).

    DB rows store the Send2 Base64 form; responses always use the decoded plain
    name. Session auth uses ``username`` + ``session_id`` only.
    """
    return decode_stored_username(username)

def _resolve_admin_row(username: str) -> dict | None:
    """Find an admin: plain input → Base64 → match ``admins.username``.

    Callers must send the plain name (e.g. ``test_support_``). Base64 login
    input is rejected. Lookup uses the encoded form only.
    """
    try:
        candidates = admin_username_candidates(username)
    except ValueError:
        return None
    for candidate in candidates:
        row = get_admin_by_username(candidate)
        if row:
            return row
    return None

def _stored_username(row: dict | None, fallback: str = "") -> str:
    """Exact ``admins.username`` key for DB writes (may be Base64)."""
    if row and row.get("username") is not None:
        return str(row["username"])
    return str(fallback or "")

def _principal_from_row(
    row: dict,
    *,
    request: Request | None = None,
    username_fallback: str = "",
) -> dict:
    """Build the request principal from an admins row (session already verified)."""
    result = dict(row)
    result.pop("session_id", None)
    # DB stores Send2 Base64; session identity is always the plain name.
    result["username"] = _public_username(result.get("username") or username_fallback)
    result["role"] = result.get("role") or "sub_admin"
    result["permissions"] = _effective_permissions(result.get("role"), result.get("permissions"))
    if request is not None:
        request.state.current_admin = result
        request.state.error_tenant_id = result.get("tenant_id")
        from core.context import error_context_var
        trace_context = error_context_var.get()
        if trace_context is not None:
            trace_context["tenant_id"] = result.get("tenant_id")
    return result

def _admin_account_enabled(row: dict | None) -> bool:
    """True when the admin row is allowed to use the panel (``flag`` soft-disable)."""
    if not row:
        return False
    return _admin_row_flag_on(row)


def _tenant_access_allowed(row: dict | None) -> bool:
    """Tenant-bound accounts are blocked when the tenant itself is disabled."""
    if not row:
        return False
    tid = str(row.get("tenant_id") or "").strip()
    if not tid:
        return True
    try:
        from shared.tenancy import store as tenancy_store
        tenant = tenancy_store.get_tenant(tid) or {}
    except Exception:
        return True
    status_v = str(tenant.get("status") or "active").strip().lower()
    return status_v in ("", "active")


def _reject_if_disabled(row: dict | None) -> None:
    """Raise 403 when the admin or their tenant is soft-disabled (data kept)."""
    if not row:
        return
    if not _admin_account_enabled(row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account disabled — contact support to restore access",
        )
    if not _tenant_access_allowed(row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Company account disabled — data is retained but access is blocked",
        )


def _admin_from_username(username: str, session_id: str, request: Request | None = None) -> dict:
    """Authenticate with plain username + live session_id (only panel auth)."""
    supplied_username = str(username or "").strip()
    supplied_session = str(session_id or "").strip()
    row = _resolve_admin_row(supplied_username) if supplied_username else None
    stored = str((row or {}).get("session_id") or "")
    if not row or not stored or not supplied_session or not hmac.compare_digest(stored, supplied_session):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    _reject_if_disabled(row)
    return _principal_from_row(row, request=request, username_fallback=supplied_username)

def authenticate_basic_header(request: Request) -> dict:
    """Authenticate with username + session_id only (no Authorization required).

    Accepted sources (headers or JSON/form body via middleware):
      ``username`` + ``session_id``

    ``username`` is the plain login name (e.g. ``customer_care``).
    """
    cached = getattr(request.state, "current_admin", None)
    if cached:
        return cached

    session_id = (
        str(request.headers.get("session_id") or "").strip()
        or str(getattr(request.state, "auth_session_id", "") or "").strip()
    )
    username = (
        str(request.headers.get("username") or "").strip()
        or str(getattr(request.state, "auth_username", "") or "").strip()
    )
    if username and session_id:
        return _admin_from_username(username, session_id, request)

    raise HTTPException(
        status_code=401,
        detail="Not authenticated — send username and session_id (header or JSON body)",
    )

def _admin_count() -> int:
    return count_admins()

def scoped_tenant_id(admin: dict) -> str | None:
    """Tenant a non-super caller is pinned to.

    ``None`` means the caller is a super admin and may read across tenants.
    A tenant admin or sub admin with no tenant assignment is refused.
    """
    if not admin:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if admin.get("role") == "super_admin":
        return None
    own = str(admin.get("tenant_id") or "").strip()
    if not own:
        raise HTTPException(status_code=403, detail="No tenant assigned")
    return own

def session_tenant_id(admin: dict | None = None, request: Request | None = None) -> str:
    """Tenant bound to the authenticated username/session_id — never from the body.

    Flat panel APIs resolve the working tenant only from the admin row matched
    by username + session_id. Callers must not send tenant_id in the JSON body.
    """
    if admin is None:
        if request is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        cached = getattr(request.state, "current_admin", None)
        admin = cached or get_current_admin(request, None)
    tid = str((admin or {}).get("tenant_id") or "").strip()
    if not tid:
        raise HTTPException(
            status_code=403,
            detail="No tenant assigned to this session — use a username/session_id bound to a tenant",
        )
    if request is not None:
        request.state.error_tenant_id = tid
    return tid

def _resolve_panel_target_admin(user_id) -> dict:
    """Load the company admin a super admin selected (dropdown / page-data).

    Mirrors the page-data target rules: the target must be a company admin —
    never a platform account — and must be bound to a tenant.
    """
    from database import get_admin_by_id

    if user_id is None:
        raise HTTPException(status_code=400, detail="user_id is required")
    try:
        uid = int(user_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="user_id must be an integer") from exc
    target = get_admin_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail=f"Admin user_id={uid} not found")
    role = str(target.get("role") or "").strip()
    if role == "super_admin" or _is_customer_care(target):
        raise HTTPException(
            status_code=400,
            detail="Select a company admin, not a platform account",
        )
    tid = str(target.get("tenant_id") or "").strip()
    if not tid:
        raise HTTPException(
            status_code=400, detail=f"Admin user_id={uid} has no tenant_id"
        )
    return {
        "user_id": uid,
        "username": _public_username(target.get("username")),
        "role": role,
        "tenant_id": tid,
    }


def resolve_panel_tenant(
    request: Request,
    user_id=None,
) -> tuple[str, dict | None]:
    """Resolve the working tenant for the flat panel APIs (menu / crawl / files).

    - Super admin + ``user_id`` in the body -> that admin's tenant; the second
      return value describes the selected admin (for the audit log) and is
      also stashed on ``request.state.panel_target``.
    - Anyone else -> the caller's own session tenant, exactly as
      ``session_tenant_id`` resolves it; the second value is None. A
      non-super-admin's ``user_id`` is ignored — never honoured.
    - Super admin without ``user_id`` -> ``session_tenant_id``'s 403, unchanged.
    """
    admin = get_current_admin(request, None)
    if user_id is not None and str(admin.get("role") or "") == "super_admin":
        target = _resolve_panel_target_admin(user_id)
        request.state.panel_target = target
        return target["tenant_id"], target
    return session_tenant_id(admin=admin, request=request), None


def get_current_admin(
    request: Request,
    credentials: HTTPBasicCredentials = Depends(security),
) -> dict:
    cached = getattr(request.state, "current_admin", None)
    if cached:
        return cached
    if not credentials:
        return authenticate_basic_header(request)
    # Basic token must be username:session_id.
    return _admin_from_username(credentials.username, credentials.password, request)

def require_super_admin(current_admin: dict = Depends(get_current_admin)) -> dict:
    """Platform operator only. Tenant admins are not a substitute."""
    if not current_admin or current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin access required")
    return current_admin

def _is_customer_care(admin: dict | None) -> bool:
    """True for the dedicated customer-care operator (username or fixed id)."""
    if not admin:
        return False
    name = _public_username(admin.get("username")).strip().lower().replace("_", "")
    # Accept customer_care / Customercare / customer-care variants.
    if name == CUSTOMER_CARE_USERNAME.replace("_", ""):
        return True
    try:
        return int(admin.get("id") or 0) == CUSTOMER_CARE_ADMIN_ID
    except (TypeError, ValueError):
        return False

def require_customer_care(current_admin: dict = Depends(get_current_admin)) -> dict:
    """Only the customer_care super admin may impersonate tenant accounts."""
    if not current_admin or current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin access required")
    if not _is_customer_care(current_admin):
        raise HTTPException(
            status_code=403,
            detail="Only the customer_care account may open onboarding users",
        )
    return current_admin

# ── Tenant-scoped tokens (Phase 0.5) ──────────────────────────────────────
# A tenant token is an opaque secret stored only as a SHA-256 hash. It carries
# exactly one capability: publish/read that tenant's profile. Cross-tenant
# access is refused even when the token is valid.

def hash_tenant_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

def _raw_bearer(request: Request, credentials=None) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value if scheme.lower() == "bearer" and value else None

def get_tenant_principal(
    request: Request,
    credentials: HTTPBasicCredentials = Depends(security),
) -> dict | None:
    """Resolve the caller as a tenant principal, or None if not one.

    Returns {"type": "tenant", "tenant_id": ...} for a valid tenant token.
    Returns None (rather than raising) for anything else so the caller can fall
    back to the admin path.
    """
    raw = _raw_bearer(request, credentials)
    if not raw:
        return None
    from shared.tenancy import store as tenancy_store

    record = tenancy_store.get_tenant_token(hash_tenant_token(raw))
    if not record:
        return None
    return {
        "type": "tenant",
        "tenant_id": record["tenant_id"],
        "token_id": record["id"],
        "label": record.get("label", ""),
    }
def require_tenant_access():
    """Dependency: the caller must be an admin or THIS tenant's token.

    Enforces ``token.tenant_id == target`` (Phase 0.5). A super admin passes for
    any tenant; a sub admin needs manage_operations for tenant-data WRITES
    (reads only need the tenant binding plus the route's own view switch);
    a tenant token is bound to its own tenant and nothing else.

    ``tenant_id`` below is a path parameter: FastAPI fills it from the route
    (``/tenants/{tenant_id}/...``), so the check is always against the tenant
    actually addressed, never a value supplied in a request body.
    """
    def dependency(
        request: Request,
        tenant_id: str,
        credentials: HTTPBasicCredentials = Depends(security),
    ) -> dict:
        target = str(tenant_id or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="tenant_id is required")

        raw = _raw_bearer(request, credentials)
        # username + session_id may arrive as headers or JSON body (middleware).
        if not raw and not credentials and not getattr(request.state, "current_admin", None):
            header_session = str(request.headers.get("session_id") or "").strip()
            header_username = str(request.headers.get("username") or "").strip()
            if header_username and header_session:
                request.state.current_admin = _admin_from_username(
                    header_username, header_session, request
                )
            else:
                raise HTTPException(
                    status_code=401,
                    detail="Not authenticated — send username and session_id (header or JSON body)",
                )

        principal = get_tenant_principal(request, credentials) if raw else None
        if principal is not None:
            try:
                from backend.services.audit_context import set_audit_actor
                set_audit_actor(principal)
            except Exception:
                # deliberate: audit attribution is best-effort — the request
                # itself must not fail because the actor could not be stamped.
                logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
            if principal["tenant_id"] != target:
                logger.warning(
                    "Tenant token scope violation: token for %s tried to touch %s",
                    principal["tenant_id"], target,
                )
                raise HTTPException(
                    status_code=403,
                    detail=f"Token is scoped to tenant '{principal['tenant_id']}'",
                )
            return {
                "type": "tenant", "tenant_id": target,
                "token_id": principal.get("token_id"),
                "label": principal.get("label", ""),
            }

        admin = get_current_admin(request, credentials)
        # Super admins are view-only inside tenants (decided rule): refuse
        # tenant-data writes here, at the choke point every tenant-scoped
        # route passes through. Reads pass; system powers are allowlisted.
        # Exception: resolve_panel_tenant has already validated a company-
        # admin selection for this request (panel_target) — that is the
        # sanctioned super-admin edit path, and its changes are audited.
        if getattr(request.state, "panel_target", None) is None:
            ensure_super_admin_view_only(admin, request.method, request.url.path)
        try:
            from backend.services.audit_context import set_audit_actor
            set_audit_actor(admin)
        except Exception:
            # deliberate: audit attribution is best-effort — the request
            # itself must not fail because the actor could not be stamped.
            logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
        # manage_operations gates tenant-data WRITES only. Requiring it for
        # reads locked every sub-admin preset out of its own tenant's data:
        # none of the four presets (Support / Content / Operations / Growth)
        # grants manage_operations, yet their screens are read views of this
        # tenant (QA 2026-11-13). A bound sub admin may therefore READ; the
        # per-route view switches (view_files, view_products, chat_history,
        # ...) still apply on top of this gate. Writes keep the exact gate.
        if is_tenant_data_write(request.method, request.url.path) and not has_permission(admin, "manage_operations"):
            raise HTTPException(
                status_code=403, detail="You do not have permission to manage tenant profiles"
            )
        # Enforce tenant scoping for non-super-admins
        role = admin.get("role")
        if role != "super_admin":
            admin_tenant = str(admin.get("tenant_id") or "").strip()
            if admin_tenant and admin_tenant != target:
                raise HTTPException(
                    status_code=403, detail=f"Admin is scoped to tenant '{admin_tenant}'"
                )
            # If admin has no tenant_id set yet, they may still access (backcompat) but better to scope
        return {
            "type": "admin",
            "id": admin.get("id"),
            "username": admin.get("username", ""),
            "role": admin.get("role", ""),
            "tenant_id": admin.get("tenant_id"),
            "permissions": admin.get("permissions", {}),
        }

    return dependency

def authorize_tenant_access(
    request: Request,
    tenant_id: str,
    credentials: HTTPBasicCredentials = None,
) -> dict:
    """Authorize a tenant selected in a JSON body instead of a path param."""
    target = str(tenant_id or "").strip()
    request.state.error_tenant_id = target or None
    try:
        from core.context import error_context_var
        context = error_context_var.get()
        if context is not None:
            context["tenant_id"] = target or None
    except Exception:
        pass
    return require_tenant_access()(request, tenant_id, credentials)

# ---------- request schemas ----------

class LoginRequest(BaseModel):
    # Plain username + live session_id (same credentials as every other API).
    username: str
    session_id: str

class SignupRequest(BaseModel):
    """Store Send2 panel credentials into ``admins`` (signup).

    ``id`` is the chatbot ``admins.id`` primary key (e.g. 3042), not krt_unique_id.
    ``tenant_id`` optional — omit to auto-create; pass an existing id to link
    another admin to the same tenant.

    Do not pass ``tenant_type`` / vertical here — that is chosen later in
    Set up chatbot (``POST /api/auth/first-login/complete``) from the
    selected vertical.
    """
    username: str
    id: str
    password: str
    tenant_id: Optional[str] = None

class CreateAdminRequest(BaseModel):
    username: str
    # Omitted → forced by creator role (super_admin→admin, admin→sub_admin).
    role: Optional[str] = None
    permissions: Optional[dict] = None
    email: Optional[str] = None
    tenant_id: Optional[str] = None

class UpdateAdminRequest(BaseModel):
    role: Optional[str] = None
    permissions: Optional[dict] = None
    email: Optional[str] = None
    tenant_id: Optional[str] = None

class FirstLoginUploadFile(BaseModel):
    """One predefined kit / brochure file (base64 content)."""
    model_config = ConfigDict(extra="ignore")
    filename: str
    content: str  # base64

def _looks_like_meta_phone_id(digits: str) -> bool:
    """True when digits are a Meta phone-number id, not a dialable mobile.

    Meta phone-number ids are long numeric ids (typically 15+ digits) that are
    not a country-code + 10-digit subscriber number.
    """
    d = re.sub(r"\D", "", str(digits or ""))
    if len(d) >= 15:
        return True
    # 10–14 digit values that fail mobile rules are treated as Meta ids only
    # when they clearly are not a valid dialable mobile.
    try:
        from shared.tenancy.schemas import is_valid_phone_input
        if is_valid_phone_input(d, wanted=10) or is_valid_phone_input(f"+{d}", wanted=10):
            return False
    except Exception:
        pass
    return len(d) > 12


def _validate_setup_mobile(raw: str, *, field: str = "mobile_number") -> str:
    """Mobile validation for Set up chatbot (India + international E.164).

    Accepts:
    - Indian: ``9876543210``, ``0…``, ``91…``, ``+91…``
    - International: ``+15558072955``, ``15558072955`` (US etc.)

    Returns digits-only (country code + subscriber) for storage.
    """
    value = str(raw or "").strip()
    if not value:
        raise ValueError(f"{field} is required")
    if value.upper().startswith("UNSET-"):
        raise ValueError(f"{field} placeholder is not a real number")

    from shared.tenancy.schemas import is_valid_phone_input
    from shared.tenancy import store as tenancy_store

    try:
        from services.shared_validators import validate_mobile
    except ImportError:
        from backend.services.shared_validators import validate_mobile

    digits = re.sub(r"\D", "", value)

    # Prefer Indian E.164 normalization when the number is clearly Indian —
    # stores ``9198…`` instead of a bare 10-digit local number.
    vm = validate_mobile(value)
    if vm.get("valid"):
        value = str(vm.get("normalized") or value)
    elif is_valid_phone_input(value, wanted=10):
        pass
    elif digits and is_valid_phone_input(f"+{digits}", wanted=10):
        # JSON number / digits-only international (e.g. 15558072955 → +1…)
        value = f"+{digits}"
    elif 11 <= len(digits) <= 15:
        # Broad E.164 digit string for setup (Meta sandbox / non-IN numbers)
        value = digits
    else:
        raise ValueError(
            f"Invalid {field}. Enter a mobile like +15558072955, "
            "9876543210, or +91 followed by 10 digits."
        )

    try:
        return tenancy_store.normalize_mobile_number(value)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


def _validate_setup_email(raw: str, *, field: str = "support_email") -> str:
    """Require a real email for Set up chatbot brand contact."""
    value = str(raw or "").strip()
    if not value:
        raise ValueError(f"{field} is required")
    from shared.tenancy.schemas import is_valid_email
    if not is_valid_email(value):
        raise ValueError(f"Invalid {field}. Enter a valid email address.")
    return value


class FirstLoginCompleteRequest(BaseModel):
    """Set up chatbot / edit brand: configure a signup tenant (admin or super_admin).

    Company ``admin``: ``tenant_id`` is taken from the authenticated session
    (body ``tenant_id`` is ignored). Re-call this same endpoint to edit after
    the first publish.

    ``super_admin``: pass ``tenant_id`` in the body to configure / update that
    company tenant (including after initial setup).

    Body fields (auth via headers):
      - waba_phone_id / mobile_number — WhatsApp phone
      - snapshot — company/brand fields (display_name, vertical, brand, …)
      - tenant_id — required for super_admin

    Upload kit/brochure files via ``POST /api/auth/first-login/upload`` after
    this call succeeds. Legacy ``files`` / ``lane`` / ``upload_draft`` on this
    body still work but are deprecated.
    """
    model_config = ConfigDict(extra="ignore")
    tenant_id: Optional[str] = None
    waba_phone_id: str = ""
    mobile_number: str = ""
    snapshot: Optional[dict] = None
    # Deprecated: prefer POST /api/auth/first-login/upload
    files: Optional[list[FirstLoginUploadFile]] = None
    lane: str = "kit"
    upload_draft: Optional[dict] = None

    @field_validator("mobile_number")
    @classmethod
    def _check_mobile_number(cls, value: str) -> str:
        v = (value or "").strip()
        if not v:
            return ""
        return _validate_setup_mobile(v, field="mobile_number")

    @field_validator("waba_phone_id")
    @classmethod
    def _check_waba_phone_id(cls, value: str) -> str:
        v = (value or "").strip()
        if not v:
            return ""
        # Accept Meta phone-number id OR the WhatsApp mobile itself.
        digits = re.sub(r"\D", "", v)
        if 10 <= len(digits) <= 16 and _looks_like_meta_phone_id(digits):
            return digits
        return _validate_setup_mobile(v, field="waba_phone_id")

class FirstLoginUploadRequest(BaseModel):
    """Upload onboarding kit / brochure data (admin or super_admin).

    Call after ``POST /api/auth/first-login/complete``. Company ``admin`` uses
    the session tenant; ``super_admin`` must pass ``tenant_id`` to upload /
    replace kit PDFs for that company.

    Provide either ``files`` (base64) and/or an already-staged ``upload_draft``.
    """
    model_config = ConfigDict(extra="ignore")
    tenant_id: Optional[str] = None
    files: Optional[list[FirstLoginUploadFile]] = None
    lane: str = "kit"
    upload_draft: Optional[dict] = None

# ---------- routes ----------

def _auth_status_payload() -> dict:
    """Public: returns whether any admin accounts exist."""
    return {"has_admins": _admin_count() > 0}

@router.post("/status")
def auth_status_post():
    """Public: whether any admin accounts exist (POST twin)."""
    return _auth_status_payload()

@router.post("/signup")
@limiter.limit("5/minute") if RATE_LIMIT_ENABLED else lambda f: f
async def signup(request: Request, body: SignupRequest):
    """Signup: accept username + id + password and create ``admins`` (create-only).

    Rejects with 400 if the username or ``admins.id`` already exists — signup
    must not overwrite passwords or act as password reset.

    ``id`` is stored as ``admins.id`` (chatbot admin PK, e.g. 3042).
    Optional ``tenant_id`` links this admin to an existing tenant; omit it to
    auto-create a new short tenant_id. Public (for Send2Digital). Password is
    AES-GCM encrypted with CREDENTIAL_MASTER_KEY (admins + vault); plain password is never returned.
    """
    try:
        from services.send2_admin_register import (
            Send2RegisterError,
            register_send2_admin,
        )
    except ImportError:
        from backend.services.send2_admin_register import (
            Send2RegisterError,
            register_send2_admin,
        )

    try:
        result = register_send2_admin(
            username=body.username,
            customer_id=body.id,
            password=body.password,
            tenant_id=body.tenant_id,
        )
    except Send2RegisterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("SIGNUP_FAILED")
        raise HTTPException(status_code=502, detail="Signup failed") from exc

    audit_kwargs = dict(
        action="admin_signup",
        actor={"username": result.get("username"), "role": result.get("role")},
        resource_type="admin",
        resource_id=result.get("user_id"),
        target_username=result.get("username"),
        tenant_id=result.get("tenant_id"),
        details={
            "action": result.get("action"),
            "admins_id": result.get("id"),
            "tenant_id": result.get("tenant_id"),
        },
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)
    return result

@router.post("/login")
# SECURITY FIX: Rate limiting - 5 requests per minute for login attempts
@limiter.limit("5/minute") if RATE_LIMIT_ENABLED else lambda f: f
async def admin_login(request: Request, body: LoginRequest):
    """Authenticate with username + live session_id.

    Response includes numeric ``user_id`` for display; subsequent API calls
    continue to use ``username`` + ``session_id``.
    """
    supplied_username = str(body.username or "").strip()
    supplied_session = str(body.session_id or "").strip()
    admin = _resolve_admin_row(supplied_username) if supplied_username else None

    stored = str((admin or {}).get("session_id") or "")
    session_matches = bool(stored and supplied_session and hmac.compare_digest(stored, supplied_session))

    public_name = _public_username((admin or {}).get("username")) if admin else ""
    admin_id = admin.get("id") if admin else None
    if not admin or not session_matches:
        failure_audit = dict(
            action="login",
            actor={"username": (public_name or supplied_username)[:100], "role": admin.get("role") if admin else None},
            outcome="failure",
            resource_type="admin_session",
            target_username=(public_name or supplied_username)[:100],
            tenant_id=admin.get("tenant_id") if admin else None,
            details={"reason": "invalid_credentials"},
        )
        if use_mongodb():
            record_admin_audit_event(None, **failure_audit)
        else:
            with get_db_context() as conn:
                record_admin_audit_event(conn, **failure_audit)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not _admin_account_enabled(admin) or not _tenant_access_allowed(admin):
        failure_audit = dict(
            action="login",
            actor={"username": (public_name or supplied_username)[:100], "role": admin.get("role")},
            outcome="failure",
            resource_type="admin_session",
            target_username=(public_name or supplied_username)[:100],
            tenant_id=admin.get("tenant_id"),
            details={"reason": "account_disabled"},
        )
        if use_mongodb():
            record_admin_audit_event(None, **failure_audit)
        else:
            with get_db_context() as conn:
                record_admin_audit_event(conn, **failure_audit)
        raise HTTPException(
            status_code=403,
            detail="Account disabled — contact support to restore access",
        )

    admin_dict = dict(admin)
    admin_dict.pop("session_id", None)
    admin_dict["username"] = public_name
    # Send2-synced rows sometimes omit role; default safely so login never 500s.
    role = admin_dict.get("role") or "sub_admin"
    admin_dict["role"] = role
    permissions = _effective_permissions(role, admin_dict.get("permissions"))
    admin_dict["permissions"] = permissions
    success_audit = dict(
        action="login",
        actor={**admin_dict, "username": admin_dict["username"][:100]},
        resource_type="admin_session",
        target_username=admin_dict["username"][:100],
        tenant_id=admin_dict.get("tenant_id"),
        details={"user_id": admin_id},
    )
    if use_mongodb():
        record_admin_audit_event(None, **success_audit)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **success_audit)
    logger.info(f"Admin logged in: id={admin_id} username={admin_dict['username']}")
    return {
        "status": "ok",
        "token": base64.b64encode(
            f"{admin_id}:{stored}".encode("utf-8")
        ).decode("ascii"),
        "id": admin_id,
        "user_id": admin_id,
        "username": admin_dict["username"],
        "session_id": stored,
        "role": role,
        "permissions": permissions,
        "tenant_id": admin_dict.get("tenant_id"),
    }

@router.post("/create")
def create_admin(body: CreateAdminRequest, current_admin: dict = Depends(get_current_admin)):
    """Create a new admin. Requires the manage_admins permission."""
    if not has_permission(current_admin, "manage_admins"):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to manage admins",
        )
    if _admin_count() == 0:
        raise HTTPException(
            status_code=403,
            detail="No admins exist yet. Use /api/auth/first-admin first.",
        )

    # Normalize an explicit role; omitted role is filled from the creator hierarchy.
    role = (body.role or "").strip()
    if role in ("subadmin", "sub-admin"):
        role = "sub_admin"
    elif role in ("superadmin", "super-admin"):
        role = "super_admin"

    current_role = current_admin.get("role")
    # Hierarchy: superadmin creates company admins only; company admins create
    # sub-admins only. Multiple company admins may share the same tenant_id.
    if current_role == "super_admin":
        if role == "sub_admin":
            raise HTTPException(
                status_code=403,
                detail="A super admin can create company admins only",
            )
        if role == "super_admin":
            raise HTTPException(status_code=403, detail="There can be only one super admin")
        role = "admin"
    elif current_role == "admin":
        if role in ("admin", "super_admin"):
            raise HTTPException(
                status_code=403,
                detail="A company admin can create sub-admins only",
            )
        role = "sub_admin"
    else:
        raise HTTPException(
            status_code=403,
            detail="Only a super admin or company admin can create accounts",
        )

    # A new admin starts with every permission on (default_all=True); the
    # super admin can then edit the switches. Sub admins start with none.
    permissions = (
        dict(SUPER_ADMIN_PERMISSIONS)
        if role == "super_admin"
        else _parse_permissions(body.permissions, default_all=(role == "admin"))
    )

    email = (body.email or "").strip() or None

    # Determine tenant scope
    tenant_id = body.tenant_id
    if tenant_id is not None and isinstance(tenant_id, str):
        tenant_id = tenant_id.strip() or None
    if current_role != "super_admin":
        # Only a super admin chooses the tenant; every other creator is
        # strictly scoped to their own tenant.
        tenant_id = current_admin.get("tenant_id")

    try:
        plain_username = normalize_login_username(body.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Invalid username") from exc

    try:
        session_id = secrets.token_urlsafe(32)
        # Store the Send2 Base64 form so login (plain → encode → lookup) matches.
        stored_username = encode_send2_username(plain_username)
        admin_id = db_create_admin(
            stored_username,
            role=role,
            permissions=permissions,
            tenant_id=tenant_id,
            session_id=session_id,
            email=email,
        )
        audit_kwargs = dict(
            action="admin_created",
            actor=current_admin,
            resource_type="admin",
            resource_id=admin_id,
            target_username=plain_username,
            tenant_id=tenant_id,
            details={
                "role": role,
                "created_admin": {
                    "username": plain_username,
                    "role": role,
                    "permissions": permissions,
                    "email": email,
                    "tenant_id": tenant_id,
                },
            },
        )
        if use_mongodb():
            record_admin_audit_event(None, **audit_kwargs)
        else:
            with get_db_context() as conn:
                record_admin_audit_event(conn, **audit_kwargs)
    except Exception:
        raise HTTPException(status_code=409, detail="Username already taken")

    logger.info(f"Admin created by {current_admin['username']}: {plain_username} ({role}) id={admin_id}")
    return {
        "status": "ok",
        "id": admin_id,
        "user_id": admin_id,
        "username": plain_username,
        "session_id": session_id,
        "role": role,
        "permissions": permissions,
        "email": email,
        "tenant_id": tenant_id,
        "created_by": current_admin["username"],
    }

def _admin_target(username: str, current_admin: dict) -> dict | None:
    """Resolve an admin target without exposing other tenants' accounts.

    Path/body usernames arrive in plain form (same as login); match encoded or
    plain ``admins.username`` rows, then enforce tenant scope.
    """
    row = _resolve_admin_row(username)
    if not row:
        return None
    if current_admin.get("role") == "super_admin":
        return row
    tenant_id = str(current_admin.get("tenant_id") or "").strip()
    if not tenant_id:
        return None
    if str(row.get("tenant_id") or "").strip() != tenant_id:
        return None
    return row

def _admin_write_scope(current_admin: dict) -> tuple[str, list]:
    """SQL predicate and params that keep non-super-admin writes tenant-bound."""
    if current_admin.get("role") == "super_admin":
        return "", []
    tenant_id = str(current_admin.get("tenant_id") or "").strip()
    if not tenant_id:
        raise HTTPException(status_code=403, detail="Your admin account is not assigned to a tenant")
    return " AND tenant_id = ?", [tenant_id]

def _ensure_super_not_touching_tenant_account(current_admin: dict, target: dict) -> None:
    """Super admins are view-only inside tenants (decided rule) — that also
    covers account administration. The central view-only guard allowlists
    /api/auth/* (login, OTP, self-service), which let a super admin reset a
    TENANT user's password and take over the account (QA D-05, 2026-11-13).
    Account-admin endpoints (update / delete / password reset) may therefore
    be used by a super admin only on platform-level accounts (super_admin
    role or no tenant binding); a tenant-bound account is administered by
    that tenant's own admin."""
    if current_admin.get("role") != "super_admin":
        return
    if str(target.get("tenant_id") or "").strip():
        raise HTTPException(
            status_code=403,
            detail="Super admins are view-only inside tenants and cannot modify tenant accounts",
        )

def _list_admins_payload(current_admin: dict) -> dict:
    """Build the minimal admin roster for auth-page selectors.

    Returns only identity fields (no permissions / email / timestamps).
    Super admins see tenant ``admin`` / ``sub_admin`` accounts only — never
    other super admins (including customer_care). Tenant admins see the same
    roles scoped to their own tenant.
    """
    if current_admin.get("role") == "super_admin":
        records = list_admin_records()
    else:
        tenant_id = str(current_admin.get("tenant_id") or "").strip()
        records = list_admin_records(tenant_id=tenant_id, include_all=False)
    result = []
    for a in records:
        role = str(a.get("role") or "").strip()
        if role not in ("admin", "sub_admin"):
            continue
        if _is_customer_care(a):
            continue
        try:
            uid = int(a.get("id")) if a.get("id") is not None else None
        except (TypeError, ValueError):
            uid = a.get("id")
        enabled = _admin_row_flag_on(a)
        tenant_status = _tenant_status_for_admin(a)
        if tenant_status and tenant_status != "active":
            enabled = False
        result.append({
            "id": uid,
            "user_id": uid,
            "username": _public_username(a.get("username")),
            "role": role,
            "tenant_id": a.get("tenant_id"),
            "enabled": enabled,
            "tenant_status": tenant_status,
        })
    return {"admins": result}

@router.post('/admins')
def list_admins(current_admin: dict = Depends(require_permission("manage_admins"))):
    """List admins for the auth-page dropdown (id / username / role / tenant).

    Super admins see every tenant ``admin`` and ``sub_admin``. Other
    ``super_admin`` rows (including customer_care) are omitted. Tenant admins
    see only ``admin`` / ``sub_admin`` in their tenant.

    Panel clients use ``POST /api/auth/admins`` with plain
    ``username`` + ``session_id`` (same as login).
    """
    return _list_admins_payload(current_admin)

def _update_admin_payload(
    username: str,
    body: UpdateAdminRequest,
    current_admin: dict,
) -> dict:
    """Update an admin's permissions, email or tenant scope.

    A role is fixed at account creation and can NEVER be changed through
    this endpoint (decided rule, 2026-11-10): to give someone a different
    role, delete the account and create a new one with the correct role.
    A ``role`` value that differs from the account's current role is
    refused with 403; the same value is treated as a no-op.
    Requires the manage_admins permission.
    """
    if not has_permission(current_admin, "manage_admins"):
        raise HTTPException(status_code=403, detail="You do not have permission to manage admins")

    target = _admin_target(username, current_admin)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")
    _ensure_super_not_touching_tenant_account(current_admin, target)

    stored_username = _stored_username(target, username)
    public_username = _public_username(stored_username)
    is_self = public_username == _public_username(current_admin.get("username"))

    if is_self and (body.role is not None or body.permissions is not None):
        raise HTTPException(
            status_code=403,
            detail="You cannot change your own role or permissions. Ask another admin with manage admins permission.",
        )

    if body.role is not None:
        requested_role = body.role
        if requested_role in ("superadmin", "super-admin"):
            requested_role = "super_admin"
        elif requested_role in ("subadmin", "sub-admin"):
            requested_role = "sub_admin"
        if requested_role != target["role"]:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Roles are fixed at account creation and cannot be changed. "
                    "Delete this account and create a new one with the correct role."
                ),
            )
    new_role = target["role"]

    if body.permissions is not None:
        permissions = _parse_permissions(body.permissions, default_all=False)
    else:
        permissions = _parse_permissions(target["permissions"])

    if new_role == "super_admin":
        permissions = dict(SUPER_ADMIN_PERMISSIONS)

    # Only a super admin may re-scope an admin to another tenant; for everyone
    # else tenant_id is left untouched (None means "no change" here).
    tenant_id = body.tenant_id if current_admin.get("role") == "super_admin" else None

    before = {
        "role": target.get("role"),
        "permissions": target.get("permissions") or {},
        "tenant_id": target.get("tenant_id"),
        "email": target.get("email"),
    }
    email = body.email.strip() or None if body.email is not None else before["email"]
    after_tenant = tenant_id if tenant_id is not None else before["tenant_id"]
    update_admin_record(stored_username, role=new_role, permissions=permissions, tenant_id=tenant_id)
    if body.email is not None:
        update_admin_email(stored_username, email)
    changed_permissions = sorted(
        key for key in set(before["permissions"]) | set(permissions)
        if bool(before["permissions"].get(key)) != bool(permissions.get(key))
    )
    audit_kwargs = dict(
        action="admin_updated",
        actor=current_admin,
        resource_type="admin",
        resource_id=target.get("id"),
        target_username=public_username,
        tenant_id=after_tenant,
        details={
            "changed_fields": [
                field for field, old, new in (
                    ("role", before["role"], new_role),
                    ("permissions", before["permissions"], permissions),
                    ("tenant_id", before["tenant_id"], after_tenant),
                    ("email", before["email"], email),
                ) if old != new and (field != "email" or body.email is not None)
            ],
            "role_before": before["role"],
            "role_after": new_role,
            "tenant_id_before": before["tenant_id"],
            "tenant_id_after": after_tenant,
            "permission_keys_changed": changed_permissions,
            "permissions_before": before["permissions"],
            "permissions_after": permissions,
        },
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)

    logger.info(f"Admin updated by {current_admin['username']}: {public_username} ({new_role})")
    return {"status": "ok", "username": public_username, "role": new_role, "permissions": permissions}

@router.post("/admins/{username}/update")
def update_admin_post(username: str, body: UpdateAdminRequest, current_admin: dict = Depends(get_current_admin)):
    """Update an admin's permissions, email or tenant scope (POST twin)."""
    return _update_admin_payload(username, body, current_admin)

def _delete_admin_payload(username: str, current_admin: dict) -> dict:
    """Delete an admin account. Requires the manage_admins permission."""
    if not has_permission(current_admin, "manage_admins"):
        raise HTTPException(status_code=403, detail="You do not have permission to manage admins")

    if _public_username(username) == _public_username(current_admin.get("username")):
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    target = _admin_target(username, current_admin)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")
    _ensure_super_not_touching_tenant_account(current_admin, target)

    if target["role"] == "super_admin":
        raise HTTPException(status_code=403, detail="Super admin accounts cannot be deleted")

    stored_username = _stored_username(target, username)
    public_username = _public_username(stored_username)
    delete_admin(stored_username)
    deleted_admin = dict(target)
    deleted_admin["username"] = public_username
    audit_kwargs = dict(
        action="admin_deleted",
        actor=current_admin,
        resource_type="admin",
        resource_id=target.get("id"),
        target_username=public_username,
        tenant_id=target.get("tenant_id"),
        details={"role": target.get("role"), "deleted_admin": deleted_admin},
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)
    logger.info(f"Admin deleted by {current_admin['username']}: {public_username}")
    return {"status": "ok", "username": public_username}

@router.post("/admins/{username}/delete")
def delete_admin_post(username: str, current_admin: dict = Depends(get_current_admin)):
    """Delete an admin account (POST twin)."""
    return _delete_admin_payload(username, current_admin)


class AdminDisableRequest(BaseModel):
    """Optional body for disable/enable — ``user_id`` preferred when known."""

    model_config = ConfigDict(extra="ignore")
    user_id: Optional[int] = None
    id: Optional[int] = None
    username: Optional[str] = None
    # When true (default for company admin), also soft-disable the tenant so
    # WhatsApp inbound and other tenant users lose access. Data is kept.
    disable_tenant: Optional[bool] = None


def _resolve_disable_target(
    username: str | None,
    body: AdminDisableRequest | None,
    current_admin: dict,
) -> dict:
    """Resolve target by user_id (preferred) or username path/body."""
    req = body or AdminDisableRequest()
    uid = req.user_id if req.user_id is not None else req.id
    target = None
    if uid is not None:
        try:
            target = get_admin_by_id(int(uid))
        except (TypeError, ValueError):
            target = None
        if not target:
            raise HTTPException(status_code=404, detail="Admin not found")
        # Tenant scope for non-super callers
        if current_admin.get("role") != "super_admin":
            scoped = _admin_target(_public_username(target.get("username")), current_admin)
            if not scoped:
                raise HTTPException(status_code=404, detail="Admin not found")
            target = scoped
    else:
        name = str(username or req.username or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="username or user_id is required")
        target = _admin_target(name, current_admin)
        if not target:
            raise HTTPException(status_code=404, detail="Admin not found")
    return target


def _set_admin_enabled_payload(
    *,
    enabled: bool,
    username: str | None,
    body: AdminDisableRequest | None,
    current_admin: dict,
) -> dict:
    """Soft-disable / re-enable an admin without deleting any data.

    Intended for the Onboarded users screen: pass only ``{\"user_id\": …}``.

    Disable: ``admins.flag=0``, clear ``session_id`` (kills live panel access).
    Company ``admin`` rows also set ``tenants.status=disabled`` (WA inbound off)
    unless ``disable_tenant=false``. Enable reverses both.
    """
    # Same gate as onboarding-users list (Customercare / customer_care).
    if not _is_customer_care(current_admin) and current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Customer care access required")
    if not has_permission(current_admin, "manage_admins") and current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="You do not have permission to manage admins")

    target = _resolve_disable_target(username, body, current_admin)
    public_username = _public_username(target.get("username"))
    actor_public = _public_username(current_admin.get("username"))

    if public_username == actor_public:
        raise HTTPException(status_code=400, detail="You cannot disable your own account")

    if str(target.get("role") or "").strip() == "super_admin":
        raise HTTPException(status_code=403, detail="Super admin accounts cannot be disabled")

    # Soft disable/enable is allowed for super admins on tenant company accounts
    # (Customercare). Hard update/delete still uses the view-only tenant guard.

    stored_username = _stored_username(target, public_username)
    tenant_id = str(target.get("tenant_id") or "").strip() or None
    role = str(target.get("role") or "").strip()
    touch_tenant = bool(tenant_id) and role == "admin"
    req = body or AdminDisableRequest()
    if req.disable_tenant is not None:
        touch_tenant = bool(req.disable_tenant) and bool(tenant_id)

    flag_val = 1 if enabled else 0
    new_session: str | None = None
    updates: dict[str, Any] = {"flag": flag_val, "admin_id": target.get("id")}
    if enabled:
        # Issue a fresh session so the restored account can log in again.
        new_session = secrets.token_urlsafe(32)
        updates["session_id"] = new_session
    else:
        updates["session_id"] = ""  # kill live panel access; data kept
    if not db_update_admin(stored_username, **updates):
        raise HTTPException(status_code=404, detail="Admin not found")

    tenant_status = None
    if touch_tenant:
        from shared.tenancy import store as tenancy_store
        tenant_status = "active" if enabled else "disabled"
        tenancy_store.set_tenant_status(tenant_id, tenant_status)

    action = "admin_enabled" if enabled else "admin_disabled"
    audit_kwargs = dict(
        action=action,
        actor=current_admin,
        resource_type="admin",
        resource_id=target.get("id"),
        target_username=public_username,
        tenant_id=tenant_id,
        details={
            "enabled": enabled,
            "flag": flag_val,
            "tenant_id": tenant_id,
            "tenant_status": tenant_status,
            "session_cleared": not enabled,
            "session_rotated": bool(enabled and new_session),
        },
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)

    logger.info(
        "Admin %s by %s: %s (user_id=%s tenant=%s status=%s)",
        "enabled" if enabled else "disabled",
        actor_public,
        public_username,
        target.get("id"),
        tenant_id,
        tenant_status,
    )
    out = {
        "status": "ok",
        "enabled": enabled,
        "user_id": target.get("id"),
        "id": target.get("id"),
        "username": public_username,
        "role": role,
        "tenant_id": tenant_id,
        "tenant_status": tenant_status,
        "flag": flag_val,
        "data_deleted": False,
    }
    if new_session:
        out["session_id"] = new_session
    return out


@router.post("/admins/disable")
def disable_admin_by_body(
    body: AdminDisableRequest,
    current_admin: dict = Depends(require_customer_care),
):
    """Onboarded screen Disable button — body needs only ``user_id``.

    Example: ``{\"user_id\":12234}``
    Soft-disables the account + company tenant access; **data is not deleted**.
    """
    uid = body.user_id if body.user_id is not None else body.id
    if uid is None and not str(body.username or "").strip():
        raise HTTPException(status_code=422, detail="user_id is required")
    return _set_admin_enabled_payload(
        enabled=False, username=None, body=body, current_admin=current_admin
    )


@router.post("/admins/enable")
def enable_admin_by_body(
    body: AdminDisableRequest,
    current_admin: dict = Depends(require_customer_care),
):
    """Onboarded screen Enable button — body needs only ``user_id``."""
    uid = body.user_id if body.user_id is not None else body.id
    if uid is None and not str(body.username or "").strip():
        raise HTTPException(status_code=422, detail="user_id is required")
    return _set_admin_enabled_payload(
        enabled=True, username=None, body=body, current_admin=current_admin
    )


@router.post("/admins/{username}/disable")
def disable_admin_post(
    username: str,
    body: Optional[AdminDisableRequest] = None,
    current_admin: dict = Depends(require_customer_care),
):
    """Soft-disable admin by path username (data kept; session cleared)."""
    return _set_admin_enabled_payload(
        enabled=False, username=username, body=body, current_admin=current_admin
    )


@router.post("/admins/{username}/enable")
def enable_admin_post(
    username: str,
    body: Optional[AdminDisableRequest] = None,
    current_admin: dict = Depends(require_customer_care),
):
    """Re-enable admin by path username."""
    return _set_admin_enabled_payload(
        enabled=True, username=username, body=body, current_admin=current_admin
    )


@router.post("/admins/{username}/regenerate-session")
def regenerate_admin_session(username: str, current_admin: dict = Depends(get_current_admin)):
    """Replace a session id. Super admins may target anyone; others only self."""
    public_request = _public_username(username)
    if (
        current_admin.get("role") != "super_admin"
        and public_request != _public_username(current_admin.get("username"))
    ):
        raise HTTPException(status_code=403, detail="You may only regenerate your own session ID")
    target = _resolve_admin_row(username)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")
    stored_username = _stored_username(target, username)
    public_username = _public_username(stored_username)
    session_id = secrets.token_urlsafe(32)
    if not db_update_admin(
        stored_username,
        session_id=session_id,
        admin_id=target.get("id"),
    ):
        raise HTTPException(status_code=404, detail="Admin not found")
    audit_kwargs = dict(
        action="admin_session_regenerated",
        actor=current_admin,
        resource_type="admin",
        resource_id=target.get("id"),
        target_username=public_username,
        tenant_id=target.get("tenant_id"),
        details={"changed_fields": ["session_id"]},
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)
    logger.info("Admin session ID regenerated for %s by %s", public_username, current_admin["username"])
    return {"status": "ok", "username": public_username, "session_id": session_id}

def _onboarding_approved(admin: dict) -> bool:
    """Whether this company admin has cleared first-time onboarding.

    Only the company ``admin`` role is gated. Signup already assigns a
    ``tenant_id``; setup is cleared only after Set up chatbot publishes a
    profile (tenant current_version >= 1). Super admins and sub admins
    are never gated.
    """
    if admin.get("role") != "admin":
        return True
    tid = str(admin.get("tenant_id") or "").strip()
    if not tid:
        return False
    from shared.tenancy import store as tenancy_store

    return int(tenancy_store.current_version(tid) or 0) >= 1

def _require_setup_chatbot_privilege(admin: dict) -> None:
    """Block Set up chatbot unless this caller has the ``setup_chatbot`` grant.

    New company admins receive that one grant at signup. Callers with no
    grant — including sub admins and admins created another way — stay blocked.
    Super admins always pass (platform identity).
    """
    from db.privileges import effective_menu_privileges, is_superadmin_identity

    username = _public_username(admin.get("username"))
    role = admin.get("role")
    admin_id = admin.get("id")
    if is_superadmin_identity(username=username, role=role, admin_id=admin_id):
        return
    grants = effective_menu_privileges(
        username=username,
        role=role,
        admin_id=admin_id,
    )
    if not grants.get("setup_chatbot"):
        raise HTTPException(
            status_code=403,
            detail=(
                "Set up chatbot is blocked until a super admin grants the "
                "setup_chatbot menu privilege"
            ),
        )

def _require_first_login_actor(admin: dict) -> str:
    """Allow company admin or super_admin; return normalized role."""
    role = str(admin.get("role") or "").strip()
    if role in ("admin", "super_admin"):
        return role
    raise HTTPException(
        status_code=403,
        detail="Only a company admin or super admin can use first-login setup",
    )

def _resolve_first_login_tenant_id(
    current_admin: dict,
    *,
    requested_tenant_id: str | None,
) -> str:
    """Resolve the tenant for first-login complete / upload.

    Company admin → always their session ``tenant_id``.
    Super admin → body ``tenant_id`` (required).
    """
    role = _require_first_login_actor(current_admin)
    if role == "super_admin":
        tid = str(requested_tenant_id or "").strip()
        if not tid:
            raise HTTPException(
                status_code=400,
                detail="tenant_id is required when a super admin runs first-login setup",
            )
        return tid

    tid = str(current_admin.get("tenant_id") or "").strip()
    if not tid:
        raise HTTPException(
            status_code=400,
            detail="No tenant assigned — signup must create tenant_id before Set up chatbot",
        )
    return tid


def _first_login_changed_fields(before: dict | None, after: dict, prefix: str = "") -> dict:
    """Return old/new values for fields present in the new setup snapshot."""
    before = before if isinstance(before, dict) else {}
    changes: dict = {}
    for key, new_value in after.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        old_value = before.get(key)
        if isinstance(new_value, dict):
            changes.update(_first_login_changed_fields(old_value, new_value, path))
        elif old_value != new_value:
            changes[path] = {"old": old_value, "new": new_value}
    return changes

def _admin_me_payload(current_admin: dict) -> dict:
    """Return the currently authenticated admin."""
    from db.privileges import all_menu_privileges, effective_menu_privileges, is_superadmin_identity

    username = _public_username(current_admin.get("username"))
    role = current_admin.get("role")
    admin_id = current_admin.get("id")
    # Superadmin: full menus by role — never read menu_set_privilege.
    if is_superadmin_identity(username=username, role=role, admin_id=admin_id):
        menu_privileges = all_menu_privileges(True)
    else:
        menu_privileges = effective_menu_privileges(
            username=username,
            role=role,
            admin_id=admin_id,
        )
    return {
        "id": current_admin.get("id"),
        "username": username,
        "role": current_admin["role"],
        "permissions": current_admin["permissions"],
        "tenant_id": current_admin.get("tenant_id"),
        "onboarding_approved": _onboarding_approved(current_admin),
        "is_customer_care": _is_customer_care(current_admin),
        "menu_privileges": menu_privileges,
    }

@router.post("/me")
def admin_me_post(current_admin: dict = Depends(get_current_admin)):
    """Return the currently authenticated admin (POST twin)."""
    return _admin_me_payload(current_admin)

def _assigned_admin_tenant_ids() -> set[str]:
    """Tenant ids that already have at least one admin/sub_admin bound."""
    assigned: set[str] = set()
    for row in list_admin_records():
        role = str(row.get("role") or "").strip()
        if role not in ("admin", "sub_admin"):
            continue
        tid = str(row.get("tenant_id") or "").strip()
        if tid:
            assigned.add(tid)
    return assigned

class OnboardingTenantsRequest(BaseModel):
    """Optional body for listing the setup tenant.

    Company admin ignores body ``tenant_id`` (uses session). Super admin may
    pass ``tenant_id`` to inspect that company before / after setup.
    """
    model_config = ConfigDict(extra="ignore")
    tenant_id: Optional[str] = None

@router.post("/onboarding-tenants")
def list_onboarding_tenants(
    body: OnboardingTenantsRequest = OnboardingTenantsRequest(),
    current_admin: dict = Depends(get_current_admin),
):
    """Return the signup-assigned tenant for Set up chatbot (read-only).

    Auth: username + session_id headers. Company admin or super admin.
    Company admin configures their signup tenant; super admin may pass
    ``tenant_id`` to inspect any company tenant.
    """
    role = _require_first_login_actor(current_admin)
    _require_setup_chatbot_privilege(current_admin)

    from shared.tenancy import store as tenancy_store

    tid = _resolve_first_login_tenant_id(
        current_admin, requested_tenant_id=body.tenant_id
    )
    # Prefill for first setup and later edits (same first-login/complete body).

    row = tenancy_store.get_tenant(tid) or {}
    if not row and role == "super_admin":
        raise HTTPException(status_code=404, detail=f"Tenant '{tid}' not found")
    tenants = [{
        "id": tid,
        "slug": row.get("slug") or tid,
        "display_name": row.get("display_name") or row.get("company_name") or tid,
        "vertical": row.get("vertical") or "generic",
        "waba_phone_id": row.get("waba_phone_id"),
        "current_version": int(tenancy_store.current_version(tid) or 0),
    }]
    return {"tenants": tenants, "count": 1}

@router.post("/first-login/complete")
def first_login_complete(
    body: FirstLoginCompleteRequest,
    current_admin: dict = Depends(get_current_admin),
):
    """Set up chatbot: WhatsApp + company/brand on a signup tenant.

    Company ``admin`` configures their own signup ``tenant_id`` and may
    re-call this same endpoint to edit published brand/phone details.
    ``super_admin`` may pass ``tenant_id`` to complete or update that
    company's details (and can re-run after publish).
    """
    role = _require_first_login_actor(current_admin)
    _require_setup_chatbot_privilege(current_admin)

    from shared.tenancy import cache as tenancy_cache
    from shared.tenancy import loader as tenancy_loader
    from shared.tenancy import schemas as tenancy_schemas
    from shared.tenancy import store as tenancy_store
    from shared.tenancy.schemas import require_known_vertical

    tid = _resolve_first_login_tenant_id(
        current_admin, requested_tenant_id=body.tenant_id
    )
    already_published = int(tenancy_store.current_version(tid) or 0) >= 1
    previous_payload = tenancy_store.get_current_payload(tid) if already_published else None

    existing = tenancy_store.get_tenant(tid)
    if not existing:
        raise HTTPException(
            status_code=404,
            detail=f"Tenant '{tid}' not found — signup tenant is missing from the registry",
        )

    snapshot = dict(body.snapshot or {})
    display_name = str(
        snapshot.get("display_name")
        or (snapshot.get("brand") or {}).get("name")
        or existing.get("display_name")
        or existing.get("company_name")
        or tid
    ).strip()
    try:
        vertical = require_known_vertical(
            snapshot.get("vertical") or existing.get("vertical") or "generic"
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid vertical: {exc}") from exc
    snapshot["vertical"] = vertical
    snapshot["display_name"] = display_name

    # Merge brand defaults onto existing draft if present.
    brand_in = snapshot.get("brand") if isinstance(snapshot.get("brand"), dict) else {}
    brand_name = str(brand_in.get("name") or display_name).strip() or display_name
    if len(brand_name) < 2:
        raise HTTPException(
            status_code=422,
            detail="brand.name / display_name must be at least 2 characters",
        )

    support_email_raw = str(brand_in.get("support_email") or "").strip()
    try:
        support_email = _validate_setup_email(support_email_raw, field="brand.support_email")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    support_phone_raw = str(brand_in.get("support_phone") or "").strip()
    support_phone = ""
    if support_phone_raw:
        try:
            support_phone = _validate_setup_mobile(
                support_phone_raw, field="brand.support_phone",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    snapshot["brand"] = {
        "name": brand_name,
        "bot_name": str(brand_in.get("bot_name") or "").strip(),
        "tagline": str(brand_in.get("tagline") or "").strip(),
        "support_email": support_email,
        "support_phone": support_phone_raw,  # display form; synced below after mobile resolve
        "website": str(brand_in.get("website") or "").strip(),
    }

    # Pydantic already ran strict mobile checks when fields were non-empty;
    # re-normalize here for fallbacks (waba / support_phone → mobile_number).
    waba_raw = str(body.waba_phone_id or "").strip()
    mobile_raw = str(body.mobile_number or "").strip()
    waba_phone_id = ""
    mobile_number = ""
    if waba_raw:
        digits = re.sub(r"\D", "", waba_raw)
        if _looks_like_meta_phone_id(digits):
            try:
                waba_phone_id = tenancy_store.normalize_waba_phone_id(waba_raw)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        else:
            try:
                waba_phone_id = _validate_setup_mobile(waba_raw, field="waba_phone_id")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
    if mobile_raw:
        try:
            mobile_number = _validate_setup_mobile(mobile_raw, field="mobile_number")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif waba_phone_id and not _looks_like_meta_phone_id(waba_phone_id):
        try:
            mobile_number = _validate_setup_mobile(waba_phone_id, field="waba_phone_id")
        except ValueError:
            mobile_number = ""
    if not mobile_number and support_phone:
        mobile_number = support_phone
    if not mobile_number:
        raise HTTPException(
            status_code=422,
            detail=(
                "A valid WhatsApp / business mobile number is required. "
                "Enter a 10-digit number (or +91 followed by 10 digits)."
            ),
        )
    # Keep brand.support_phone in sync with the validated business mobile.
    if not support_phone:
        support_phone = mobile_number
        snapshot["brand"]["support_phone"] = (
            f"+{mobile_number}" if not str(mobile_number).startswith("+") else mobile_number
        )
    else:
        snapshot["brand"]["support_phone"] = (
            f"+{support_phone}" if not str(support_phone_raw).startswith("+")
            else support_phone_raw
        )

    changed_fields = {}
    if already_published:
        changed_fields = _first_login_changed_fields(previous_payload, snapshot)
        previous_waba = str(existing.get("waba_phone_id") or "")
        previous_mobile = str(existing.get("mobile_number") or "")
        if previous_waba != waba_phone_id:
            changed_fields["waba_phone_id"] = {"old": previous_waba, "new": waba_phone_id}
        if previous_mobile != mobile_number:
            changed_fields["mobile_number"] = {"old": previous_mobile, "new": mobile_number}

    clash = tenancy_store.find_tenant_by_mobile(mobile_number)
    if clash and clash != tid:
        raise HTTPException(
            status_code=409,
            detail=f"mobile_number already registered to tenant '{clash}'",
        )
    if waba_phone_id:
        phone_clash = tenancy_store.find_tenant_by_phone_id(waba_phone_id)
        if phone_clash and phone_clash != tid:
            raise HTTPException(
                status_code=409,
                detail=f"phone id already bound to tenant '{phone_clash}'",
            )

    by = _public_username(current_admin.get("username"))
    try:
        db_username = encode_send2_username(by)
    except ValueError:
        db_username = str(current_admin.get("username") or by)

    # Update phone + business type on the existing tenant row (no new create).
    # tenant_type comes from the vertical selected in Set up chatbot — not signup.
    tenancy_store.ensure_tenant(
        tid,
        slug=str(existing.get("slug") or tid),
        vertical=vertical,
        tenant_type=vertical,
        waba_phone_id=waba_phone_id or str(existing.get("waba_phone_id") or ""),
        mobile_number=mobile_number,
        display_name=display_name,
        status=str(existing.get("status") or "active"),
    )
    if waba_phone_id:
        if not tenancy_store.set_waba_phone_id(tid, waba_phone_id):
            raise HTTPException(
                status_code=409,
                detail="phone id already bound to another tenant",
            )

    try:
        profile = tenancy_loader.validate_merged_profile(tid, snapshot)
    except tenancy_loader.ProfileValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Profile failed validation, nothing published: {exc}",
        ) from exc

    missing = tenancy_schemas.missing_contact_fields(profile.brand)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"Missing required profile fields: {', '.join(missing)}",
        )

    tenancy_loader.clamp_profile_features(snapshot, profile.vertical)
    tenancy_store.save_draft(tid, snapshot, updated_by=by)
    version = tenancy_store.publish_version(tid, snapshot, published_by=by)
    tenancy_cache.purge(tid)

    # Bind the company admin to the tenant. Never re-scope a super admin
    # platform account onto a company tenant_id.
    if role == "admin":
        if not update_admin_record(db_username, tenant_id=tid):
            update_admin_record(by, tenant_id=tid)
        scoped = get_admin_by_username(db_username) or get_admin_by_username(by)
        if not scoped or str(scoped.get("tenant_id") or "").strip() != tid:
            raise HTTPException(
                status_code=500,
                detail="Tenant was updated but the admin could not be scoped to it",
            )

    # Legacy inline upload (prefer POST /api/auth/first-login/upload).
    upload_summary, upload_error = _run_first_login_upload(
        tid=tid,
        by=by,
        role=role,
        files=body.files,
        lane=body.lane,
        upload_draft=body.upload_draft,
    )

    audit_kwargs = dict(
        action="admin_first_login_complete",
        actor=current_admin,
        resource_type="tenant",
        resource_id=tid,
        tenant_id=tid,
        details={
            "vertical": vertical,
            "version": version,
            "display_name": display_name,
            "mode": "configure_signup_tenant",
            "actor_role": role,
            "updated_existing": already_published,
            "upload": bool(upload_summary),
            "upload_error": upload_error,
        },
    )
    if already_published:
        audit_kwargs["details"].update({
            "edited": True,
            "changed_fields": changed_fields,
        })
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)

    logger.info(
        "FIRST_LOGIN_COMPLETE | admin=%s | role=%s | tenant=%s | vertical=%s | version=%s | mode=configure_signup_tenant | upload=%s",
        by, role, tid, vertical, version, bool(upload_summary),
    )
    result = {
        "ok": True,
        "tenant_id": tid,
        "version": version,
        "vertical": vertical,
        "username": by,
        "onboarding_approved": True,
        "updated_existing": already_published,
        "tenant": tenancy_store.get_tenant(tid),
    }
    if already_published:
        result.update({
            "edited": True,
            "changed_fields": changed_fields,
        })
    if upload_summary is not None:
        result["upload"] = {"status": "published", "summary": upload_summary}
    if upload_error:
        result["upload"] = {"status": "failed", "detail": upload_error}
    return result

def _run_first_login_upload(
    *,
    tid: str,
    by: str,
    files: Optional[list[FirstLoginUploadFile]],
    lane: str | None,
    upload_draft: Optional[dict],
    role: str = "admin",
) -> tuple[Optional[dict], Optional[str]]:
    """Stage + publish kit/brochure files for a first-login tenant.

    Returns ``(upload_summary, upload_error)``. Both are None when there is
    nothing to upload.
    """
    files_in = [
        f
        for f in (files or [])
        if f and str(f.filename or "").strip() and str(f.content or "").strip()
    ]
    draft_in = upload_draft if isinstance(upload_draft, dict) else None
    if not files_in and not draft_in:
        return None, None

    try:
        try:
            from services.auto_bifurcator import AutoBifurcator, _sanitize_business_hours
        except ImportError:
            from backend.services.auto_bifurcator import AutoBifurcator, _sanitize_business_hours
        from pathlib import Path

        actor = {
            "username": by,
            "role": role if role in ("admin", "super_admin") else "admin",
            "tenant_id": tid,
        }
        bifurcator = AutoBifurcator(tenant_id=tid, actor=actor)
        resolved_lane = str(lane or "kit").strip().lower() or "kit"
        if resolved_lane not in ("kit", "any"):
            resolved_lane = "kit"

        if files_in:
            files_payload = [
                {"filename": str(f.filename).strip(), "content": str(f.content).strip()}
                for f in files_in
            ]
            try:
                staged = bifurcator.stage_files(files_payload, lane=resolved_lane)
            except ValueError as exc:
                # Placeholder / bad base64 (e.g. curl docs "BASE64_PDF"). If a
                # reviewed upload_draft is present, publish that instead.
                if draft_in:
                    logger.warning(
                        "FIRST_LOGIN_FILES_SKIPPED | tenant=%s | error=%s | using upload_draft",
                        tid, exc,
                    )
                    staged = dict(draft_in)
                else:
                    return None, str(exc)
        elif draft_in:
            staged = dict(draft_in)
        else:
            return None, None

        staged["tenant_id"] = tid
        staged["lane"] = staged.get("lane") or resolved_lane
        if isinstance(staged.get("business_hours"), dict):
            staged["business_hours"] = _sanitize_business_hours(staged["business_hours"])

        source_files = staged.get("source_files")
        source_file = None
        if isinstance(source_files, list) and source_files:
            source_file = Path(str(source_files[0])).name.strip() or None

        upload_summary = bifurcator.apply_bifurcation(
            bifurcation=staged,
            raw_files=[],
            auto_publish=True,
            careful_brand_merge=False,
            source_file=source_file,
        )
        if isinstance(upload_summary, dict):
            upload_summary["tenant_id"] = tid
        return upload_summary if isinstance(upload_summary, dict) else {"result": upload_summary}, None
    except Exception as exc:
        logger.exception(
            "FIRST_LOGIN_UPLOAD_FAILED | admin=%s | tenant=%s",
            by, tid,
        )
        return None, str(exc)

@router.post("/first-login/upload")
def first_login_upload(
    body: FirstLoginUploadRequest,
    current_admin: dict = Depends(get_current_admin),
):
    """Upload kit/brochure data after Set up chatbot (first-login/complete).

    Auth: username + session_id headers. Company ``admin`` or ``super_admin``.
    Company admin uses the session tenant; super admin must pass ``tenant_id``
    to upload / replace kit PDFs for that company.

    Body: ``files`` (base64) and/or ``upload_draft``, plus optional ``lane``
    (``kit`` | ``any``).
    """
    role = _require_first_login_actor(current_admin)
    _require_setup_chatbot_privilege(current_admin)

    from shared.tenancy import store as tenancy_store

    tid = _resolve_first_login_tenant_id(
        current_admin, requested_tenant_id=body.tenant_id
    )
    if int(tenancy_store.current_version(tid) or 0) < 1:
        raise HTTPException(
            status_code=409,
            detail="Complete first-login setup before uploading — call /api/auth/first-login/complete first",
        )
    if not tenancy_store.get_tenant(tid):
        raise HTTPException(
            status_code=404,
            detail=f"Tenant '{tid}' not found — signup tenant is missing from the registry",
        )

    files_in = [
        f
        for f in (body.files or [])
        if f and str(f.filename or "").strip() and str(f.content or "").strip()
    ]
    draft_in = body.upload_draft if isinstance(body.upload_draft, dict) else None
    if not files_in and not draft_in:
        raise HTTPException(
            status_code=422,
            detail="Provide files and/or upload_draft",
        )

    by = _public_username(current_admin.get("username"))
    upload_summary, upload_error = _run_first_login_upload(
        tid=tid,
        by=by,
        role=role,
        files=body.files,
        lane=body.lane,
        upload_draft=body.upload_draft,
    )

    audit_kwargs = dict(
        action="admin_first_login_upload",
        actor=current_admin,
        resource_type="tenant",
        resource_id=tid,
        tenant_id=tid,
        details={
            "upload": bool(upload_summary),
            "upload_error": upload_error,
            "lane": str(body.lane or "kit"),
            "file_count": len(files_in),
            "has_draft": bool(draft_in),
            "actor_role": role,
        },
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)

    logger.info(
        "FIRST_LOGIN_UPLOAD | admin=%s | role=%s | tenant=%s | ok=%s",
        by, role, tid, bool(upload_summary) and not upload_error,
    )

    if upload_error:
        raise HTTPException(
            status_code=500,
            detail=f"Upload failed: {upload_error}",
        )

    return {
        "ok": True,
        "tenant_id": tid,
        "username": by,
        "upload": {"status": "published", "summary": upload_summary},
    }

def _decode_maybe_base64_contact(value: Any) -> str:
    """Return a printable contact string; decode Send2-style Base64 when needed."""
    import base64

    text = str(value or "").strip()
    if not text:
        return ""
    try:
        decoded = base64.b64decode(text, validate=True).decode("utf-8").strip()
        if decoded and all(32 <= ord(ch) < 127 for ch in decoded):
            return decoded
    except Exception:
        pass
    return text

def _tenant_company_details(tenant_id: str) -> dict:
    """Company fields for the onboarded-users roster (tenant + published profile)."""
    from shared.tenancy import store as tenancy_store

    tid = str(tenant_id or "").strip()
    empty = {
        "company_name": "",
        "website": "",
        "email": "",
        "contact_number": "",
        "mobile_number": "",
        "waba_phone_id": "",
        "vertical": "",
    }
    if not tid:
        return empty

    tenant = tenancy_store.get_tenant(tid) or {}
    payload = tenancy_store.get_current_payload(tid) or {}
    brand = payload.get("brand") if isinstance(payload.get("brand"), dict) else {}

    company_name = str(
        payload.get("display_name")
        or brand.get("name")
        or tenant.get("display_name")
        or tenant.get("company_name")
        or tid
    ).strip()
    website = str(
        brand.get("website")
        or tenant.get("website")
        or tenant.get("domain")
        or ""
    ).strip()
    email = str(brand.get("support_email") or "").strip()
    contact_number = str(
        brand.get("support_phone")
        or tenant.get("mobile_number")
        or tenant.get("waba_phone_id")
        or ""
    ).strip()

    return {
        "company_name": company_name,
        "website": website,
        "email": email,
        "contact_number": contact_number,
        "mobile_number": str(tenant.get("mobile_number") or "").strip(),
        "waba_phone_id": str(tenant.get("waba_phone_id") or "").strip(),
        "vertical": str(
            payload.get("vertical") or tenant.get("vertical") or ""
        ).strip(),
    }

@router.post("/onboarding-users")
def list_onboarding_users(current_admin: dict = Depends(require_customer_care)):
    """Tenant admins/sub-admins for customer_care Onboarded screen.

    Each row includes ``user_id`` + ``enabled`` so the UI can show a Disable /
    Enable button that calls ``POST /api/auth/admins/disable`` with only
    ``{\"user_id\": …}`` (data is kept; access is blocked).
    """
    from shared.tenancy import store as tenancy_store

    records = list_admin_records()
    tenant_cache: dict[str, dict] = {}
    tenant_status_cache: dict[str, str] = {}
    users = []
    for a in records:
        role = str(a.get("role") or "").strip()
        if role not in ("admin", "sub_admin"):
            continue
        tid = str(a.get("tenant_id") or "").strip() or None
        if tid and tid not in tenant_cache:
            tenant_cache[tid] = _tenant_company_details(tid)
            try:
                trow = tenancy_store.get_tenant(tid) or {}
                tenant_status_cache[tid] = str(trow.get("status") or "active").strip().lower() or "active"
            except Exception:
                tenant_status_cache[tid] = "active"
        company = tenant_cache.get(tid or "", {})

        admin_email = str(a.get("email") or "").strip()
        admin_mobile = _decode_maybe_base64_contact(a.get("mobile"))
        email = admin_email or str(company.get("email") or "").strip() or None
        contact_number = (
            str(company.get("contact_number") or "").strip()
            or admin_mobile
            or None
        )

        try:
            uid = int(a.get("id")) if a.get("id") is not None else None
        except (TypeError, ValueError):
            uid = a.get("id")

        flag_on = _admin_row_flag_on(a)
        tenant_status = tenant_status_cache.get(tid or "", "active") if tid else None
        enabled = bool(flag_on) and (tenant_status in (None, "", "active"))

        users.append({
            "id": uid,
            "user_id": uid,
            "username": _public_username(a.get("username")),
            "email": email,
            "role": role,
            "tenant_id": tid,
            "created_at": a.get("created_at"),
            "enabled": enabled,
            "tenant_status": tenant_status,
            "onboarding_approved": _onboarding_approved({
                **a,
                "username": _public_username(a.get("username")),
            }),
            "company_name": company.get("company_name") or None,
            "website": company.get("website") or None,
            "contact_number": contact_number,
            "mobile_number": company.get("mobile_number") or None,
            "waba_phone_id": company.get("waba_phone_id") or None,
            "vertical": company.get("vertical") or None,
        })
    users.sort(key=lambda u: (str(u.get("tenant_id") or ""), str(u.get("username") or "")))
    return {"users": users, "count": len(users)}

def _impersonate_target(current_admin: dict, target: dict, *, via: str) -> dict:
    """Mint/reuse a live session for a tenant admin and return login payload."""
    role = str(target.get("role") or "").strip()
    if role not in ("admin", "sub_admin"):
        raise HTTPException(
            status_code=403,
            detail="Only tenant admin and sub-admin accounts can be opened",
        )
    if not _admin_account_enabled(target) or not _tenant_access_allowed(target):
        raise HTTPException(
            status_code=403,
            detail="Account is disabled — enable it from Onboarded users first",
        )

    public_username = _public_username(target.get("username"))
    stored_username = _stored_username(target, public_username)
    admin_id = target.get("id")
    session_id = str(target.get("session_id") or "").strip()
    session_minted = False
    # Existing accounts may never have logged in (empty session_id). Mint one
    # so customer_care can still open their console without a prior login.
    if not session_id:
        session_id = secrets.token_urlsafe(32)
        session_minted = True
        ok = db_update_admin(
            stored_username,
            session_id=session_id,
            admin_id=admin_id,
        )
        if not ok:
            raise HTTPException(
                status_code=500,
                detail=f"Could not create a session_id for admin '{public_username}'",
            )
        # Re-read so we never hand the client a session that is not in the DB.
        refreshed = get_admin_by_username(stored_username) or (
            get_admin_by_id(int(admin_id)) if admin_id is not None else None
        )
        stored = str((refreshed or {}).get("session_id") or "").strip()
        if stored != session_id:
            raise HTTPException(
                status_code=500,
                detail=f"Admin '{public_username}' still has no session_id after mint",
            )

    # Support access: elevate the stored permission set so API checks allow
    # Team, audit, and tenant writes while customer_care is reviewing.
    permissions = dict(SUPER_ADMIN_PERMISSIONS)
    update_admin_record(stored_username, permissions=permissions)
    audit_kwargs = dict(
        action="admin_impersonated",
        actor=current_admin,
        resource_type="admin",
        resource_id=target.get("id"),
        target_username=public_username,
        tenant_id=target.get("tenant_id"),
        details={
            "role": role,
            "via": via,
            "impersonator": _public_username(current_admin.get("username")),
            "session_minted": session_minted,
            "elevated_permissions": True,
        },
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)

    logger.info(
        "IMPERSONATE | by=%s target=%s tenant=%s minted=%s via=%s",
        _public_username(current_admin.get("username")),
        public_username,
        target.get("tenant_id"),
        session_minted,
        via,
    )
    token_user = str(admin_id) if admin_id is not None else public_username
    return {
        "status": "ok",
        "id": admin_id,
        "user_id": admin_id,
        "username": public_username,
        "session_id": session_id,
        "token": base64.b64encode(f"{token_user}:{session_id}".encode("utf-8")).decode("ascii"),
        "role": role,
        "permissions": permissions,
        "tenant_id": target.get("tenant_id"),
        "onboarding_approved": True,
        "session_minted": session_minted,
        "support_access": True,
    }

@router.post("/impersonate/{username}")
def impersonate_admin(
    username: str,
    current_admin: dict = Depends(require_customer_care),
):
    """Return a target tenant admin's live session so customer_care can open it.

    Reuses an existing session_id when present (so an active user is not
    kicked). If the account never logged in, mints a session_id first.

    Target username is a path param on purpose: the panel client injects the
    caller's own ``username`` into every JSON body for auth, which would
    overwrite a body field named ``username``.
    """
    try:
        username = normalize_login_username(username)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid username")

    target = _resolve_admin_row(username)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")
    return _impersonate_target(current_admin, target, via="username")

@router.post("/impersonate-tenant/{tenant_id}")
def impersonate_tenant(
    tenant_id: str,
    current_admin: dict = Depends(require_customer_care),
):
    """Open a tenant as its primary company admin (full support access)."""
    tid = str(tenant_id or "").strip()
    if not tid:
        raise HTTPException(status_code=400, detail="tenant_id is required")

    records = list_admin_records(tenant_id=tid, include_all=False)
    admins = [a for a in records if str(a.get("role") or "").strip() == "admin"]
    subs = [a for a in records if str(a.get("role") or "").strip() == "sub_admin"]
    target = (admins or subs or [None])[0]
    if not target:
        raise HTTPException(
            status_code=404,
            detail="No admin or sub-admin account is assigned to this tenant",
        )
    return _impersonate_target(current_admin, target, via="tenant")

# ── menu_privilege + menu_set_privilege ───────────────────────────────────────
# Auth: username + session_id (headers, or a matching JSON body)
#   POST /api/auth/menu-privileges/users  → dropdown (id + username)
#   POST /api/auth/menu-privileges/menus → catalog (flag=1) + caller active
#   POST /api/auth/menu-privileges/get    → body: id
#   POST /api/auth/menu-privileges/save   → body: id + privileges (or select_all)
#   get/save response: identity fields + items[{key, active, ...}] only
# users/get/save: superadmin only. menus: any logged-in user.
# Superadmin itself is never grant-edited (full access by role).

class MenuPrivilegeGetRequest(BaseModel):
    """Selected dropdown user — get active/inactive menus. Body needs ``id`` only."""
    model_config = ConfigDict(extra="ignore")
    id: Optional[int | str] = None
    user_id: Optional[int | str] = None  # alias of id

class MenuPrivilegeSaveRequest(BaseModel):
    """Selected dropdown user + active/inactive map to save.

    Body: ``id`` + one of:
      - ``select_all`` true/false (Select All / Clear All button)
      - ``privileges`` map ``{ "graphic": true, ... }``
    """
    model_config = ConfigDict(extra="ignore")
    id: Optional[int | str] = None
    user_id: Optional[int | str] = None  # alias of id
    # { "graphic": true, "chats": false, ... } — true = active
    privileges: Optional[dict] = None
    # Frontend "Select all" / "Clear all" — when set, overrides privileges.
    select_all: Optional[bool] = None

def _menu_privilege_catalog() -> list[dict]:
    from db.privileges import ensure_menu_privilege_catalog, menu_privilege_catalog

    ensure_menu_privilege_catalog()
    return menu_privilege_catalog()

def _resolve_target_admin(*, user_id=None) -> dict:
    """Resolve selected dropdown admin by numeric id."""
    if user_id is None or str(user_id).strip() == "":
        raise HTTPException(status_code=400, detail="id is required")
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="id must be an integer")
    target = get_admin_by_id(uid)
    if not target:
        raise HTTPException(status_code=404, detail="Admin not found")
    return target

def _resolve_assign_menu_ids(body: MenuPrivilegeSaveRequest) -> list[str]:
    """Active menu keys from save body.

    Priority: ``select_all`` → ``privileges`` map.
    """
    from db.privileges import all_menu_ids, normalize_menu_ids

    if body.select_all is not None:
        return all_menu_ids() if bool(body.select_all) else []
    if body.privileges is not None:
        return normalize_menu_ids(body.privileges)
    return []

def _items_with_active(active_keys: list[str] | set[str], *, all_active: bool = False) -> list[dict]:
    """Catalog rows with active true/false for checkbox UI."""
    enabled = set(active_keys) if not all_active else None
    items = []
    for row in _menu_privilege_catalog():
        key = str(row.get("key") or row.get("permission") or "")
        items.append({
            "id": row.get("id"),
            "key": key,
            "menu_name": row.get("menu_name") or key,
            "permission": row.get("permission") or key,
            "label": row.get("label") or key,
            "description": row.get("description") or "",
            "active": True if all_active else (key in (enabled or ())),
        })
    return items

def _admin_row_flag_on(row: dict) -> bool:
    """``admins.flag`` soft-disable: 0 / "0" / False means disabled.

    Rows without a flag (created before the column existed) stay enabled;
    schema default is 1 for new rows. List APIs still return disabled rows
    with ``enabled: false``; operational data APIs must reject them.
    """
    if "flag" not in row or row.get("flag") is None:
        return True
    try:
        return int(row.get("flag")) == 1
    except (TypeError, ValueError):
        return bool(row.get("flag"))


def _tenant_status_for_admin(row: dict | None) -> str | None:
    """Return tenant status for a bound admin, defaulting to ``active``."""
    if not row:
        return None
    tid = str(row.get("tenant_id") or "").strip()
    if not tid:
        return None
    try:
        from shared.tenancy import store as tenancy_store
        tenant = tenancy_store.get_tenant(tid) or {}
    except Exception:
        return "active"
    return str(tenant.get("status") or "active").strip().lower() or "active"


def _menu_privileges_users() -> dict:
    """Dropdown: admin + sub_admin (includes disabled with ``enabled: false``)."""
    records = list_admin_records()
    users = []
    for a in records:
        role = str(a.get("role") or "").strip()
        if role not in ("admin", "sub_admin"):
            continue
        if _is_customer_care(a):
            continue
        try:
            uid = int(a.get("id"))
        except (TypeError, ValueError):
            continue
        enabled = _admin_row_flag_on(a)
        tenant_status = _tenant_status_for_admin(a)
        if tenant_status and tenant_status != "active":
            enabled = False
        users.append({
            "id": uid,
            "user_id": uid,
            "username": _public_username(a.get("username")),
            "role": role,
            "enabled": enabled,
            "tenant_status": tenant_status,
        })
    users.sort(key=lambda u: (str(u.get("username") or "").lower(), u.get("id") or 0))
    return {
        "ok": True,
        "users": users,
        "count": len(users),
    }

def _menu_privileges_get(body: MenuPrivilegeGetRequest) -> dict:
    """After dropdown select: show that user's menus as active/inactive."""
    from db.privileges import (
        is_superadmin_identity,
        menu_ids_for_user,
    )

    target_id = body.id if body.id is not None else body.user_id
    target = _resolve_target_admin(user_id=target_id)
    _reject_if_disabled(target)
    plain = _public_username(target.get("username"))
    role = target.get("role")
    admin_id = target.get("id")

    if is_superadmin_identity(username=plain, role=role, admin_id=admin_id):
        items = _items_with_active([], all_active=True)
        return {
            "ok": True,
            "id": admin_id,
            "user_id": admin_id,
            "username": plain,
            "role": role,
            "skip_grant_check": True,
            "editable": False,
            "items": items,
        }

    try:
        uid = int(admin_id)
        stored_ids = menu_ids_for_user(uid)
    except (TypeError, ValueError):
        stored_ids = []
    items = _items_with_active(stored_ids, all_active=False)
    return {
        "ok": True,
        "id": admin_id,
        "user_id": admin_id,
        "username": plain,
        "role": role,
        "skip_grant_check": False,
        "editable": True,
        "items": items,
    }

def _menu_privileges_save(body: MenuPrivilegeSaveRequest, current_admin: dict) -> dict:
    """Save active/inactive menus for selected admin."""
    from db.privileges import (
        is_superadmin_identity,
        normalize_menu_ids,
        set_user_menu_privileges,
    )

    target_id = body.id if body.id is not None else body.user_id
    target = _resolve_target_admin(user_id=target_id)
    _reject_if_disabled(target)
    plain = _public_username(target.get("username"))
    try:
        admin_id = int(target.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Admin has no numeric id")

    if is_superadmin_identity(username=plain, role=target.get("role"), admin_id=admin_id):
        raise HTTPException(
            status_code=400,
            detail="Superadmin always has all menus — cannot save privileges for this account",
        )
    if str(target.get("role") or "").strip() not in ("admin", "sub_admin"):
        raise HTTPException(
            status_code=400,
            detail="Menu privileges can only be saved for admin or sub_admin accounts",
        )

    menu_ids = _resolve_assign_menu_ids(body)
    grants = set_user_menu_privileges(admin_id, menu_ids)
    resolved = normalize_menu_ids([g.get("privileges_name") for g in grants])
    items = _items_with_active(resolved, all_active=False)
    role = target.get("role")
    audit_kwargs = dict(
        action="save_menu_privileges",
        actor=current_admin,
        outcome="success",
        resource_type="menu_set_privilege",
        resource_id=str(admin_id),
        target_username=plain,
        tenant_id=None,
        details={"user_id": admin_id, "menu_ids": resolved},
    )
    if use_mongodb():
        record_admin_audit_event(None, **audit_kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **audit_kwargs)
    return {
        "ok": True,
        "id": admin_id,
        "user_id": admin_id,
        "username": plain,
        "role": role,
        "skip_grant_check": False,
        "editable": True,
        "items": items,
    }

@router.post("/menu-privileges/users")
def menu_privileges_users_api(
    current_admin: dict = Depends(require_super_admin),
):
    """Dropdown of admin/sub_admin users (id + username). Auth via headers only."""
    return _menu_privileges_users()

@router.post('/menu-privileges/menus')
def menu_privileges_menus_api(
    current_admin: dict = Depends(get_current_admin),
):
    """Privileges menu catalog (menu_privilege rows with flag=1) + the caller's
    own active/inactive state. Any logged-in admin; read-only."""
    from db.privileges import effective_menu_privileges

    mine = effective_menu_privileges(
        username=current_admin.get("username"),
        role=current_admin.get("role"),
        admin_id=current_admin.get("id"),
    )
    items = []
    for row in _menu_privilege_catalog():
        flag = row.get("flag")
        try:
            visible = True if flag is None else int(flag) == 1
        except (TypeError, ValueError):
            visible = bool(flag)
        if not visible:
            continue
        items.append({**row, "active": bool(mine.get(row.get("key")))})
    return {"ok": True, "items": items, "count": len(items)}

@router.post("/menu-privileges/get")
def menu_privileges_get_api(
    body: MenuPrivilegeGetRequest,
    current_admin: dict = Depends(require_super_admin),
):
    """Selected user's menus with active true/false. Body: ``id`` only."""
    return _menu_privileges_get(body)

@router.post("/menu-privileges/save")
def menu_privileges_save_api(
    body: MenuPrivilegeSaveRequest,
    current_admin: dict = Depends(require_super_admin),
):
    """Save active/inactive for selected user. Body: ``id`` + privileges."""
    return _menu_privileges_save(body, current_admin)

# ── Unified Privileges API (POST /api/auth/privileges) ────────────────────────

_TENANT_WRITE_PERMISSIONS = frozenset({
    "upload_faq",
    "upload_kb",
    "delete_files",
    "edit_delete_products",
    "add_product",
    "edit_product",
    "delete_product",
    "manage_services",
    "manage_projects",
    "manage_technologies",
    "manage_careers",
    "manage_benefits",
    "manage_operations",
    "chat",
    "catalogue_new_arrival",
    "manage_orders",
    "manage_complaints",
    "manage_campaigns",
    "manage_distributors",
})

def _fetch_tenant_features(tenant_id: str | None) -> dict:
    """Safely fetch feature flags for a tenant. Never raises."""
    if not tenant_id:
        return {}
    try:
        import os
        import sys

        backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        project_root = os.path.dirname(backend_dir)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        from shared.tenancy.loader import get_tenant_profile

        profile = get_tenant_profile(tenant_id)
        if profile and hasattr(profile, "features"):
            feat = profile.features
            if isinstance(feat, dict):
                return feat
            if hasattr(feat, "model_dump"):
                return feat.model_dump()
            if hasattr(feat, "dict"):
                return feat.dict()
            if hasattr(feat, "__dict__"):
                return {k: v for k, v in feat.__dict__.items() if not k.startswith("_")}
    except Exception as exc:
        logger.warning("Failed to load tenant features for %s: %s", tenant_id, exc)
    return {}

def _build_page_privileges(role: str, permissions: dict, features: dict) -> dict:
    """Build unified page-level, action-level, and feature-flag permissions."""
    is_super = role == "super_admin"

    def can(perm: str) -> bool:
        if is_super:
            return True
        return bool(permissions.get(perm, False))

    def can_write(perm: str) -> bool:
        if is_super and perm in _TENANT_WRITE_PERMISSIONS:
            return False
        return can(perm)

    # 1. Chats
    chats_can_read = can("view_inbox") or can("chat_history")
    chats_can_write = can_write("chat")
    chats_accessible = chats_can_read or can("chat")
    chats_actions = {
        "view_inbox": can("view_inbox"),
        "chat_history": can("chat_history"),
        "reply": chats_can_write,
        "handover": chats_can_write,
        "assign": chats_can_write,
        "resolve": chats_can_write,
        "send_attachment": chats_can_write,
    }
    chats_flags = {
        "human_handover": bool(features.get("human_handover", False)),
    }

    # 2. Dashboard
    dash_actions = {
        "view_overview": True,
        "view_analytics": can("view_analytics"),
        "view_errors": is_super,
    }

    # 3. Profile
    profile_can_read = True
    profile_can_write = can_write("manage_operations")
    profile_actions = {
        "view_profile": True,
        "edit_profile": profile_can_write,
        "publish_profile": profile_can_write,
    }

    # 4. Upload
    upload_can_read = can("view_files")
    upload_write_actions = {
        "upload_kb": can_write("upload_kb"),
        "upload_faq": can_write("upload_faq"),
        "delete_files": can_write("delete_files"),
        "catalogue_new_arrival": can_write("catalogue_new_arrival"),
    }
    upload_can_write = any(upload_write_actions.values())
    upload_accessible = upload_can_read or any(
        can(p) for p in ["upload_kb", "upload_faq", "catalogue_new_arrival", "delete_files"]
    )
    upload_actions = {
        "view_files": upload_can_read,
        **upload_write_actions,
    }
    upload_flags = {
        "kb": bool(features.get("kb", False)),
        "faq": bool(features.get("faq", False)),
        "brochure_pdf": bool(features.get("brochure_pdf", False)),
    }

    # 5. Menu
    menu_can_read = can("manage_operations") or can("view_products")
    menu_write_perm = can_write("manage_operations") or can_write("edit_delete_products")
    menu_actions = {
        "view_menu": menu_can_read,
        "edit_menu": menu_write_perm,
        "publish_menu": can_write("manage_operations"),
        "view_products": can("view_products") or can("manage_operations"),
        "add_product": can_write("add_product") or menu_write_perm,
        "edit_product": can_write("edit_product") or menu_write_perm,
        "delete_product": can_write("delete_product") or can_write("edit_delete_products"),
    }
    menu_can_write = any([
        menu_actions["edit_menu"],
        menu_actions["publish_menu"],
        menu_actions["add_product"],
        menu_actions["edit_product"],
        menu_actions["delete_product"],
    ])
    menu_accessible = menu_can_read or menu_can_write or can("view_products")
    menu_flags = {
        "offerings": bool(features.get("offerings", False)),
        "products": bool(features.get("products", False)),
        "services": bool(features.get("services", False)),
    }

    return {
        "chats": {
            "accessible": chats_accessible,
            "can_read": chats_can_read,
            "can_write": chats_can_write,
            "actions": chats_actions,
            "feature_flags": chats_flags,
        },
        "dashboard": {
            "accessible": True,
            "can_read": True,
            "can_write": False,
            "actions": dash_actions,
            "feature_flags": {},
        },
        "profile": {
            "accessible": True,
            "can_read": profile_can_read,
            "can_write": profile_can_write,
            "actions": profile_actions,
            "feature_flags": {},
        },
        "upload": {
            "accessible": upload_accessible,
            "can_read": upload_can_read,
            "can_write": upload_can_write,
            "actions": upload_actions,
            "feature_flags": upload_flags,
        },
        "menu": {
            "accessible": menu_accessible,
            "can_read": menu_can_read,
            "can_write": menu_can_write,
            "actions": menu_actions,
            "feature_flags": menu_flags,
        },
    }

class PrivilegesAuthRequest(BaseModel):
    username: Optional[str] = None
    session_id: Optional[str] = None

@router.post("/privileges")
async def admin_privileges(
    request: Request,
    body: Optional[PrivilegesAuthRequest] = None,
):
    """Unified Privileges API (POST /api/auth/privileges).

    Returns page access, read/write permissions, action-level controls,
    and feature flags across Chats, Dashboard, Profile, Upload, and Menu.
    Supports super_admin, admin, and sub_admin roles. Respects super admin's
    tenant view-only restrictions.

    Auth: username + session_id only (headers or JSON body).
    """
    current_admin = getattr(request.state, "current_admin", None)
    if not current_admin:
        username = str(request.headers.get("username") or "").strip()
        session_id = str(request.headers.get("session_id") or "").strip()

        if body is not None:
            if not username and body.username:
                username = str(body.username).strip()
            if not session_id and body.session_id:
                session_id = str(body.session_id).strip()

        if not username:
            username = str(getattr(request.state, "auth_username", "") or "").strip()
        if not session_id:
            session_id = str(getattr(request.state, "auth_session_id", "") or "").strip()

        if not (username and session_id):
            try:
                raw_bytes = await request.body()
                if raw_bytes:
                    payload = json.loads(raw_bytes)
                    if isinstance(payload, dict):
                        username = username or str(payload.get("username") or "").strip()
                        session_id = session_id or str(payload.get("session_id") or "").strip()
            except Exception:
                pass

        if not (username and session_id):
            raise HTTPException(
                status_code=401,
                detail="Not authenticated — send username and session_id (header or JSON body)",
            )
        current_admin = _admin_from_username(username, session_id, request)

    role = current_admin.get("role", "")
    tenant_id = current_admin.get("tenant_id")
    is_super = role == "super_admin"
    permissions = current_admin.get("permissions") or {}
    username = _public_username(current_admin.get("username"))

    features = _fetch_tenant_features(tenant_id)
    pages = _build_page_privileges(role, permissions, features)

    from db.privileges import effective_menu_privileges, menu_privilege_catalog

    menu_privileges = effective_menu_privileges(
        username=username,
        tenant_id=tenant_id,
        role=role,
        admin_id=current_admin.get("id"),
    )

    return {
        "username": username,
        "role": role,
        "tenant_id": tenant_id,
        "is_tenant_view_only": is_super,
        "onboarding_approved": _onboarding_approved(current_admin),
        "features": features,
        "pages": pages,
        "permissions": permissions,
        "menu_privileges": menu_privileges,
        "menu_privilege_catalog": menu_privilege_catalog(),
    }
