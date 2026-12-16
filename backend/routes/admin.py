import os
import re
import json
import base64
import logging
import uuid
import asyncio
from typing import List, Optional
from pathlib import Path
from fastapi import APIRouter, Body, UploadFile, File, HTTPException, Depends, Query, Request, Form, BackgroundTasks
from fastapi.responses import JSONResponse, FileResponse, Response
from pydantic import BaseModel, ConfigDict
from database import (
    get_files_summary, delete_file_chunks, delete_knowledge_base_file, save_chunks, get_db, get_db_context,
    list_admin_files, list_products, get_products_by_category, save_admin_file, delete_admin_file,
    get_menu_items, upsert_menu_item, reset_menu, get_menu_settings, set_menu_settings,
    record_admin_audit_event, update_admin_file_status,
    save_product, update_product, delete_product,
    list_webhook_logs, clear_webhook_logs,
)
from db.admin_ops import (
    admin_chat_history,
    admin_list_customers,
    analytics_frequent_questions,
    analytics_overview,
    analytics_response_time,
    analytics_top_questions,
    analytics_unanswered,
    convert_unanswered_to_faq,
    dashboard_stats as load_dashboard_stats,
    delete_admin_file_row,
    get_admin_file_row,
)
from db.core import use_mongodb
from services.menu_catalog import (
    invalidate_menu_cache, get_menu_editor_items, get_effective_item,
)
from extract import process_file, results_to_chunks
from routes.auth import get_current_admin, has_permission, require_permission, require_super_admin, scoped_tenant_id
from fastapi.concurrency import run_in_threadpool

logger = logging.getLogger("chiki_webhook")
router = APIRouter(prefix="/api/admin")

from routes.admin_super_pages import (
    CANONICAL_PAGE_NAMES,
    page_kind,
    resolve_canonical_page,
)


class DropdownRequest(BaseModel):
    """Unified dropdown body: which Super Admin page needs selector options."""
    page: str | None = None
    status: str | None = None  # optional tenant status filter when kind=tenants


def _require_canonical_page(page: str | None) -> str:
    raw = str(page or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="page is required")
    canonical = resolve_canonical_page(raw)
    if not canonical:
        supported = ", ".join(sorted(CANONICAL_PAGE_NAMES))
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported page '{page}'. Supported: {supported}",
        )
    return canonical


def _dropdown_payload(current_admin: dict, page: str, status: str | None = None) -> dict:
    """Return options for one registered Super Admin page — no silent fallback."""
    canonical = _require_canonical_page(page)
    kind = page_kind(canonical)

    if kind == "tenants":
        if current_admin.get("role") != "super_admin":
            raise HTTPException(status_code=403, detail="Super admin access required")
        from routes.tenants import _tenants_dropdown_payload
        data = _tenants_dropdown_payload(current_admin, status=status)
        options = data.get("tenants") or []
        return {"page": canonical, "kind": kind, "options": options, "count": len(options)}

    if current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin access required")
    from routes.auth import _list_admins_payload
    data = _list_admins_payload(current_admin)
    options = data.get("admins") or []
    return {"page": canonical, "kind": kind, "options": options, "count": len(options)}


@router.post("/dropdown")
def admin_dropdown(
    body: DropdownRequest,
    current_admin: dict = Depends(get_current_admin),
):
    """Dropdown options for one registered Super Admin page.

    Body: ``{"page":"customer"}`` (canonical names or documented aliases).
    Supported pages (exact product ids): customer, chats, website_crawler,
    menu, profile-menu, setup_chatbot, audit-history, errors, privileges.

    - Most pages → tenant/business options (include ``user_id``)
    - ``privileges`` → company admin options (no Customercare)

    Auth: ``username`` + ``session_id`` headers (super_admin).
    """
    return _dropdown_payload(current_admin, body.page, body.status)


class PageDataRequest(BaseModel):
    """After dropdown select: load that page's data for the chosen admin."""
    # ``customer`` is the default page so callers may send only user_id.
    page: str | None = "customer"
    user_id: int | None = None  # admins.id from dropdown option
    id: int | None = None  # alias of user_id
    limit: int | None = 50
    q: str | None = None  # search (customers / chat)
    include_resolved: bool | None = True  # inbox
    wa_id: str | None = None  # optional conversation filter for chat history helpers


class PrivilegesRequest(BaseModel):
    """Selected company user whose menu privileges should be returned."""
    user_id: int


def _resolve_page_target_admin(user_id: int | None) -> dict:
    """Load the selected company admin; refuse missing / platform / disabled targets."""
    from database import get_admin_by_id
    from routes.auth import _is_customer_care, _public_username, _reject_if_disabled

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
        raise HTTPException(status_code=400, detail="Select a company admin, not a platform account")
    tid = str(target.get("tenant_id") or "").strip()
    if not tid:
        raise HTTPException(status_code=400, detail=f"Admin user_id={uid} has no tenant_id")
    # Soft-disabled admin/tenant stays visible in dropdowns, but page data is blocked.
    _reject_if_disabled(target)
    return {
        "user_id": uid,
        "username": _public_username(target.get("username")),
        "role": role,
        "tenant_id": tid,
    }


def _menu_page_data(tenant_id: str) -> dict:
    """WhatsApp ``menu`` / ``profile-menu`` payload — **live published** only."""
    from routes.tenants import _menu_live_payload, _menu_shell
    from shared.tenancy import store as tenancy_store

    shell = _menu_shell(_menu_live_payload(tenant_id))
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "source": "live",
        "has_draft": bool(tenancy_store.get_draft(tenant_id)),
        "current_version": tenancy_store.current_version(tenant_id),
        "menu": shell,
        "count": len(shell.get("buttons") or []),
        "main_count": shell.get("main_count", len(shell.get("buttons") or [])),
        "submenu_count": shell.get("submenu_count", 0),
        "hierarchy": shell.get("hierarchy") or [],
        # Same as ``menu`` — kept for older clients that read ``live_menu``.
        "live_menu": shell,
    }


def _setup_chatbot_page_data(tenant_id: str) -> dict:
    """``setup_chatbot`` onboarding/profile payload (not a generic tenant list)."""
    from shared.tenancy import loader as tenancy_loader
    from shared.tenancy import store as tenancy_store

    tenant_row = tenancy_store.get_tenant(tenant_id) or {}
    try:
        profile = tenancy_loader.get_tenant_profile(tenant_id)
        brand = profile.brand.model_dump() if hasattr(profile.brand, "model_dump") else profile.brand
        features = (
            profile.features.model_dump()
            if hasattr(profile.features, "model_dump")
            else profile.features
        )
        menu = profile.menu.model_dump() if hasattr(profile.menu, "model_dump") else profile.menu
        vertical = profile.vertical
        version = profile.version
    except Exception:
        brand, features, menu = {}, {}, {}
        vertical = tenant_row.get("vertical") or "generic"
        version = int(tenancy_store.current_version(tenant_id) or 0)
    return {
        "tenant_id": tenant_id,
        "vertical": vertical,
        "tenant_type": str(tenant_row.get("tenant_type") or vertical or "generic"),
        "version": version,
        "display_name": tenant_row.get("display_name") or "",
        "waba_phone_id": tenant_row.get("waba_phone_id") or "",
        "mobile_number": tenant_row.get("mobile_number") or "",
        "status": tenant_row.get("status") or "active",
        "brand": brand,
        "features": features,
        "menu": menu,
        "onboarding_complete": int(version or 0) >= 1,
    }


_PAGE_DATA_LIST_PAGES = frozenset({
    "customer", "chats", "website_crawler", "menu", "audit-history",
})
_PAGE_DATA_OBJECT_PAGES = frozenset({"setup_chatbot", "profile-menu"})
_PAGE_DATA_OVERALL_PAGES = _PAGE_DATA_LIST_PAGES | _PAGE_DATA_OBJECT_PAGES


def _page_limit_and_query(body: PageDataRequest) -> tuple[int, str]:
    limit = int(body.limit or 50)
    if limit < 1:
        limit = 1
    if limit > 500:
        limit = 500
    return limit, str(body.q or "").strip()


def _stamp_company(item: dict, tenant_id: str, company_name: str) -> dict:
    """Add the owning company beside the fields the row already has."""
    stamped = dict(item)
    stamped["tenant_id"] = tenant_id
    stamped["company_name"] = company_name
    return stamped


def _load_page_data(
    canonical: str,
    tenant_id: str,
    body: PageDataRequest,
    current_admin: dict,
    target_user_id: int | None,
    limit: int,
    q: str,
) -> dict:
    """One company's page payload. Shared by one-user and overall mode."""
    if canonical == "privileges":
        from routes.auth import MenuPrivilegeGetRequest, _menu_privileges_get
        data = _menu_privileges_get(MenuPrivilegeGetRequest(id=target_user_id))

    elif canonical == "customer":
        from db.tenant_operations_ops import tenant_list_customers
        data = tenant_list_customers(tenant_id=tenant_id, q=q, limit=limit)

    elif canonical == "chats":
        from db.conversations_ops import tenant_inbox_queue
        payload = tenant_inbox_queue(
            tenant_id,
            include_resolved=bool(
                body.include_resolved if body.include_resolved is not None else True
            ),
        )
        queue = [
            {
                "wa_id": c["wa_id"],
                "name": c.get("name") or c["wa_id"],
                "last_message": c.get("last_message") or "",
                "last_message_at": c.get("last_message_at"),
                "turns": c.get("unread_count") or c.get("turns") or 0,
                "bot_state": c.get("bot_state"),
                "handover_mode": c.get("handover_mode") or "bot",
                "assigned_agent_id": c.get("assigned_agent_id"),
                "resolved": bool(c.get("resolved")),
            }
            for c in payload.get("conversations", [])
        ]
        handoff = sum(1 for c in queue if c["handover_mode"] == "human")
        data = {"queue": queue, "count": len(queue), "handoff_count": handoff}

    elif canonical == "menu":
        data = _menu_page_data(tenant_id)

    elif canonical == "profile-menu":
        # Menu-setup screen: WhatsApp profile-menu / menu editor configuration.
        data = _menu_page_data(tenant_id)
        data = {
            **data,
            "config": {
                "tenant_id": tenant_id,
                "has_draft": data.get("has_draft"),
                "current_version": data.get("current_version"),
            },
        }

    elif canonical == "setup_chatbot":
        data = _setup_chatbot_page_data(tenant_id)

    elif canonical == "website_crawler":
        from database import get_crawl_schedule, get_crawl_staged, list_crawl_runs
        runs = list_crawl_runs(tenant_id, limit=limit)
        latest = runs[0] if runs else None
        staged = None
        if latest and latest.get("id") is not None:
            try:
                staged = get_crawl_staged(int(latest["id"]), tenant_id=tenant_id)
            except Exception:
                staged = None
        data = {
            "ok": True,
            "tenant_id": tenant_id,
            "latest": latest,
            "history": runs,
            "staged": staged,
            "schedule": get_crawl_schedule(tenant_id),
        }

    elif canonical == "audit-history":
        from routes.audit import _list_audit_history_payload
        data = _list_audit_history_payload(
            current_admin,
            tenant_id=tenant_id,
            search=q or None,
            limit=limit,
            offset=0,
        )

    elif canonical == "errors":
        from services.error_reporter import count_errors, list_recent_errors
        filters = dict(tenant_id=tenant_id, search=q or None)
        rows = list_recent_errors(limit=limit, offset=0, **filters)
        total = count_errors(**filters)
        data = {
            "count": len(rows),
            "total": total,
            "offset": 0,
            "has_more": len(rows) < total,
            "errors": rows,
        }

    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported page '{body.page}'",
        )

    # Edit flag (setup bot): false while the selected company is still in
    # its first onboarding; true from the second call onwards — onboarding
    # is complete, so this call is for CHANGING the existing setup, and the
    # panel should open the setup in edit mode.
    if canonical == "setup_chatbot":
        data = {**data, "edit": bool(data.get("onboarding_complete"))}
    return data


def _page_data_overall(current_admin: dict, body: PageDataRequest, canonical: str) -> dict:
    """All companies together. Fetch only — no selected admin, edit stays false."""
    from shared.tenancy import store as tenancy_store

    limit, q = _page_limit_and_query(body)
    companies = []
    for row in tenancy_store.list_tenants() or []:
        tenant_id = str(row.get("id") or "").strip()
        if not tenant_id:
            continue
        company_name = str(
            row.get("display_name") or row.get("name") or tenant_id
        ).strip() or tenant_id
        payload = _load_page_data(
            canonical, tenant_id, body, current_admin, None, limit, q,
        )
        companies.append((tenant_id, company_name, payload))

    if canonical in _PAGE_DATA_OBJECT_PAGES:
        data = [
            _stamp_company(payload, tenant_id, company_name)
            for tenant_id, company_name, payload in companies
        ]
    elif canonical == "customer":
        customers = []
        for tenant_id, company_name, payload in companies:
            for item in payload.get("customers") or []:
                customers.append(_stamp_company(item, tenant_id, company_name))
        customers.sort(key=lambda c: c.get("last_active") or "", reverse=True)
        data = {"customers": customers[:limit], "count": min(len(customers), limit)}
    elif canonical == "chats":
        queue = []
        for tenant_id, company_name, payload in companies:
            for item in payload.get("queue") or []:
                queue.append(_stamp_company(item, tenant_id, company_name))
        queue.sort(
            key=lambda item: (
                item.get("handover_mode") != "human",
                str(item.get("last_message_at") or ""),
            )
        )
        queue = queue[:limit]
        handoff = sum(1 for item in queue if item.get("handover_mode") == "human")
        data = {"queue": queue, "count": len(queue), "handoff_count": handoff}
    elif canonical == "website_crawler":
        history = []
        for tenant_id, company_name, payload in companies:
            for item in payload.get("history") or []:
                if isinstance(item, dict):
                    history.append(_stamp_company(item, tenant_id, company_name))
        data = {
            "ok": True,
            "tenant_id": None,
            "latest": None,
            "history": history[:limit],
            "staged": None,
            "schedule": None,
        }
    elif canonical == "menu":
        buttons = []
        shell = {"buttons": []}
        for tenant_id, company_name, payload in companies:
            menu = payload.get("menu") or {}
            if not shell.get("header") and isinstance(menu, dict):
                shell = {k: v for k, v in menu.items() if k != "buttons"}
            for item in (menu.get("buttons") or []) if isinstance(menu, dict) else []:
                if isinstance(item, dict):
                    buttons.append(_stamp_company(item, tenant_id, company_name))
        shell = {**shell, "buttons": buttons[:limit]}
        data = {
            "ok": True,
            "tenant_id": None,
            "has_draft": False,
            "current_version": None,
            "menu": shell,
            "count": len(shell["buttons"]),
            "live_menu": None,
        }
    elif canonical == "audit-history":
        events = []
        for tenant_id, company_name, payload in companies:
            for item in payload.get("events") or []:
                if isinstance(item, dict):
                    events.append(_stamp_company(item, tenant_id, company_name))
        events.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        events = events[:limit]
        data = {
            "events": events,
            "total": len(events),
            "limit": limit,
            "offset": 0,
        }
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported page '{body.page}'")

    return {
        "page": canonical,
        "edit": False,
        "selection": {
            "user_id": None,
            "username": None,
            "role": None,
            "tenant_id": None,
        },
        "data": data,
    }


def _page_data_payload(current_admin: dict, body: PageDataRequest) -> dict:
    """Dispatch page data for the admin selected in the dropdown.

    No ``user_id`` (super admin only) returns every company together.
    Privileges always needs one admin. With ``user_id`` the payload is
    that one company, exactly as before.
    """
    if current_admin.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="Super admin access required")

    canonical = _require_canonical_page(body.page or "customer")
    uid = body.user_id if body.user_id is not None else body.id
    if uid is None:
        if canonical == "privileges":
            raise HTTPException(status_code=400, detail="Select an admin")
        if canonical in _PAGE_DATA_OVERALL_PAGES:
            return _page_data_overall(current_admin, body, canonical)
    target = _resolve_page_target_admin(uid)
    tenant_id = target["tenant_id"]
    limit, q = _page_limit_and_query(body)
    data = _load_page_data(
        canonical, tenant_id, body, current_admin, target["user_id"], limit, q,
    )
    edit = bool(data.get("edit")) if canonical == "setup_chatbot" else False
    response = {
        "page": canonical,
        "edit": edit,
        "selection": {
            "user_id": target["user_id"],
            "username": target["username"],
            "role": target["role"],
            "tenant_id": tenant_id,
        },
        "data": data,
    }
    # Include the selected user's menu grants as true/false flags. This lets
    # the customer page determine whether the privileges page is available
    # without making a second request.
    from routes.auth import MenuPrivilegeGetRequest, _menu_privileges_get
    privilege_data = _menu_privileges_get(MenuPrivilegeGetRequest(id=target["user_id"]))
    response["privileges"] = {
        item["key"]: bool(item.get("active"))
        for item in privilege_data.get("items", [])
        if item.get("key")
    }
    return response


@router.post("/page-data")
def admin_page_data(
    body: PageDataRequest,
    current_admin: dict = Depends(get_current_admin),
):
    """After dropdown select: return that page's data for the chosen admin.

    Body: ``{"page":"customer","user_id":12234}``
    Auth: ``username`` + ``session_id`` (super admin).

    Flow:
      1) POST /api/admin/dropdown  {\"page\":\"customer\"}  → pick an option
      2) POST /api/admin/page-data {\"page\":\"customer\",\"user_id\":…} → page rows
    """
    return _page_data_payload(current_admin, body)


@router.post("/privileges")
def admin_privileges(
    body: PrivilegesRequest,
    current_admin: dict = Depends(require_super_admin),
):
    """Return every menu privilege for one company user as boolean and 0/1."""
    from routes.auth import MenuPrivilegeGetRequest, _menu_privileges_get

    payload = _menu_privileges_get(MenuPrivilegeGetRequest(id=body.user_id))
    privileges = []
    for item in payload.get("items", []):
        active = bool(item.get("active"))
        privileges.append({
            "id": item.get("id"),
            "key": item.get("key"),
            "name": item.get("menu_name") or item.get("label") or item.get("key"),
            "active": active,
            "enabled": int(active),
        })
    return {
        "ok": True,
        "user_id": payload.get("user_id"),
        "username": payload.get("username"),
        "privileges": privileges,
        "count": len(privileges),
    }


def _record_audit(**kwargs):
    if use_mongodb():
        record_admin_audit_event(None, **kwargs)
    else:
        with get_db_context() as conn:
            record_admin_audit_event(conn, **kwargs)

def _tenant_clause(admin: dict, column: str, params: list) -> str:
    """AND-fragment that pins a query to the caller's tenant. Empty for super admins."""
    scope = scoped_tenant_id(admin)
    if not scope:
        return ""
    params.append(scope)
    return f" AND {column} = ?"

# D5: single source of truth — routing.config.UPLOAD_DIR honours the
# UPLOAD_DIR env var (external storage); the repo tree is only the default.
from routing.config import UPLOAD_DIR
SUPPORTED = (".pdf", ".docx", ".doc", ".txt", ".xlsx", ".xls", ".md", ".csv")
#: Knowledge-base / FAQ uploads (the Uploads screen and the live inbox share it).
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

def _find_uploaded_file(filename: str) -> str | None:
    for root, _, files in os.walk(UPLOAD_DIR):
        if filename in files:
            return os.path.join(root, filename)
    return None

def _guess_media_type(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    return {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".csv": "text/csv",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
    }.get(ext, "application/octet-stream")

# ── Dashboard stats (available to every authenticated admin) ─────────────

def _mongo_network_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    text = str(exc).lower()
    return name in {
        "NetworkTimeout",
        "ServerSelectionTimeoutError",
        "AutoReconnect",
        "ConnectionFailure",
        "NetworkTimeoutError",
    } or "timed out" in text or "10054" in text or "forcibly closed" in text

def _reset_mongo_client() -> None:
    try:
        from db.mongo import close_client
        close_client()
    except Exception:
        logger.debug("mongo client reset skipped", exc_info=True)


class DashboardOverviewRequest(BaseModel):
    """Optional body for dashboard overview. ``user_id`` is super-admin only."""
    model_config = ConfigDict(extra="ignore")
    user_id: Optional[int] = None


@router.post("/dashboard/overview")
def dashboard_overview(
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(8, ge=1, le=100),
    inbox_limit: int = Query(20, ge=1, le=100),
    customers_limit: int = Query(50, ge=1, le=200),
    chat_limit: int = Query(100, ge=1, le=500),
    errors_limit: int = Query(50, ge=1, le=200),
    body: DashboardOverviewRequest = Body(default_factory=DashboardOverviewRequest),
    current_admin: dict = Depends(get_current_admin),
):
    """One call for the whole Dashboard page.

    Returns metrics + inbox / chats / crawl / customers / errors / tenant /
    Send2 / change-requests / tenants list / identity. Each section is
    isolated — a failure degrades to empty defaults so the page still loads.

    Super admin may pass ``user_id`` (company admin from the dropdown) to
    scope every section to that company. Without ``user_id`` the response
    stays platform-wide — exactly as before.
    """
    # Coerce Query() defaults when the function is called outside FastAPI
    # (unit tests / scripts pass only current_admin).
    def _as_int(value, default: int) -> int:
        return value if isinstance(value, int) else default

    days = _as_int(days, 7)
    limit = _as_int(limit, 8)
    inbox_limit = _as_int(inbox_limit, 20)
    customers_limit = _as_int(customers_limit, 50)
    chat_limit = _as_int(chat_limit, 100)
    errors_limit = _as_int(errors_limit, 50)
    # Body() sentinel when called outside FastAPI (unit tests).
    if not isinstance(body, DashboardOverviewRequest):
        body = DashboardOverviewRequest()

    tenant_id = scoped_tenant_id(current_admin)
    # Super one-user mode: same target rules as page-data.
    if (
        current_admin.get("role") == "super_admin"
        and body.user_id is not None
    ):
        target = _resolve_page_target_admin(body.user_id)
        tenant_id = target["tenant_id"]

    def _safe(label: str, fn, default):
        try:
            return fn()
        except Exception as exc:
            if _mongo_network_error(exc):
                _reset_mongo_client()
            logger.warning("DASHBOARD_SECTION_FAILED | section=%s | err=%s", label, exc)
            return default

    files = _safe(
        "files",
        lambda: list_admin_files(tenant_id=tenant_id) if tenant_id else list_admin_files(),
        [],
    )
    kb_count = len([f for f in files if f.get("module") == "kb"])
    faq_count = len([f for f in files if f.get("module") == "faq"])

    def _product_count() -> int:
        if tenant_id:
            if use_mongodb():
                from db.mongo import Repository
                return Repository("products").count(
                    {"tenant_id": tenant_id, "is_active": 1}
                )
            return len(list_products(limit=10000, tenant_id=tenant_id))
        if use_mongodb():
            from db.mongo import Repository
            return Repository("products").count({"is_active": 1})
        with get_db_context() as conn:
            return conn.execute(
                "SELECT COUNT(*) AS c FROM products WHERE is_active = 1"
            ).fetchone()["c"]

    product_count = _safe("products", _product_count, 0)

    empty_stats = {
        "kb_files": kb_count,
        "faq_files": faq_count,
        "products": product_count,
        "top_questions": [],
        "total_customers": 0,
        "total_orders": 0,
        "orders_solved": 0,
        "total_complaints": 0,
        "complaints_solved": 0,
    }
    stats = _safe(
        "stats",
        lambda: load_dashboard_stats(
            kb_count=kb_count,
            faq_count=faq_count,
            product_count=product_count,
            tenant_id=tenant_id,
        ),
        empty_stats,
    )
    overview = _safe(
        "overview",
        lambda: analytics_overview(days=days, tenant_id=tenant_id),
        {
            "days": days,
            "total_messages": 0,
            "unique_users": 0,
            "avg_response_ms": 0,
            "route_breakdown": [],
        },
    )
    response_time = _safe(
        "response_time",
        lambda: analytics_response_time(days=days, tenant_id=tenant_id),
        {"days": days, "data": []},
    )
    questions = _safe(
        "frequent_questions",
        lambda: analytics_frequent_questions(days=days, limit=limit, tenant_id=tenant_id),
        {"days": days, "total_unique": 0, "questions": []},
    )

    def _inbox_section() -> dict:
        if not tenant_id:
            return {"queue": [], "count": 0, "handoff_count": 0}
        from db.conversations_ops import tenant_inbox_queue

        payload = tenant_inbox_queue(tenant_id, include_resolved=False)
        queue = [
            {
                "wa_id": c["wa_id"],
                "name": c.get("name") or c["wa_id"],
                "last_message": c.get("last_message") or "",
                "last_message_at": c.get("last_message_at"),
                "turns": c.get("unread_count") or c.get("turns") or 0,
                "bot_state": c.get("bot_state"),
                "handover_mode": c.get("handover_mode") or "bot",
                "assigned_agent_id": c.get("assigned_agent_id"),
                "resolved": bool(c.get("resolved")),
            }
            for c in (payload.get("conversations") or [])[:inbox_limit]
        ]
        queue.sort(
            key=lambda q: (q["handover_mode"] != "human", str(q.get("last_message_at") or ""))
        )
        handoff = sum(1 for c in queue if c["handover_mode"] == "human")
        return {"queue": queue, "count": len(queue), "handoff_count": handoff}

    def _chat_history_section() -> dict:
        if not tenant_id:
            return {"history": []}
        from db.conversations_ops import tenant_chat_history

        return tenant_chat_history(
            tenant_id=tenant_id,
            days=1,
            search=None,
            wa_id=None,
            limit=chat_limit,
        )

    def _crawl_section() -> dict:
        if not tenant_id:
            return {"latest": None, "history": [], "schedule": None, "staged": None}
        from database import get_crawl_schedule, get_crawl_staged, list_crawl_runs

        runs = list_crawl_runs(tenant_id, limit=20)
        latest = runs[0] if runs else None
        staged = None
        if latest and latest.get("id") is not None:
            staged_row = get_crawl_staged(int(latest["id"]), tenant_id=tenant_id)
            if staged_row:
                payload = staged_row.get("payload") or {}
                bifurcation = payload.get("bifurcation") or {}
                crawl_meta = payload.get("crawl") or {}
                staged = {
                    "run_id": latest["id"],
                    "status": staged_row.get("status"),
                    "summary": {
                        "brand": (bifurcation.get("brand") or {}).get("name"),
                        "vertical": bifurcation.get("vertical"),
                        "offerings_count": len(bifurcation.get("offerings") or []),
                        "faqs_count": len(bifurcation.get("faqs") or []),
                        "pages_found": crawl_meta.get("pages_found"),
                        "pages_scraped": crawl_meta.get("pages_scraped"),
                        "kb_chunks_count": len(payload.get("page_chunks") or []),
                    },
                }
            elif latest.get("status") in ("queued", "running"):
                staged = {
                    "run_id": latest["id"],
                    "status": latest.get("status"),
                    "summary": None,
                }
        return {
            "latest": latest,
            "history": runs,
            "schedule": get_crawl_schedule(tenant_id),
            "staged": staged,
        }

    def _customers_section() -> dict:
        if not tenant_id:
            return {"customers": [], "count": 0}
        from db.customer_agg import list_tenant_customers

        return list_tenant_customers(tenant_id=tenant_id, q="", limit=customers_limit)

    def _errors_section() -> dict:
        from services.error_reporter import count_errors, list_recent_errors

        scope = tenant_id
        rows = list_recent_errors(limit=errors_limit, offset=0, tenant_id=scope or None)
        total = count_errors(tenant_id=scope or None)
        return {
            "count": len(rows),
            "total": total,
            "offset": 0,
            "has_more": len(rows) < total,
            "errors": rows,
        }

    def _tenant_detail_section() -> dict:
        if not tenant_id:
            return None
        from shared.tenancy import store as tenancy_store

        tenant = tenancy_store.get_tenant(tenant_id) or {}
        return {
            "tenant": tenant,
            "current_version": tenancy_store.current_version(tenant_id),
            "has_draft": bool(tenancy_store.get_draft(tenant_id)),
        }

    def _send2_section() -> dict:
        if not tenant_id:
            return {"configured": False, "last_synced_at": None}
        from services.credential_vault import vault_status

        status = vault_status(tenant_id)
        return {
            "configured": bool(status.get("configured")),
            "last_synced_at": status.get("last_synced_at"),
        }

    def _my_requests_section() -> dict:
        # Super admins use the approvals queue, not /mine.
        if current_admin.get("role") == "super_admin":
            return {"requests": []}
        from routes.tenant_approvals import _list_my_requests_payload

        return _list_my_requests_payload(current_admin)

    def _tenants_section() -> dict:
        from shared.tenancy import store as tenancy_store

        tenants = list(tenancy_store.list_tenants() or [])
        # When scoped (tenant admin, or super one-user), only that company.
        if tenant_id:
            tenants = [t for t in tenants if str(t.get("id") or "") == str(tenant_id)]
        for t in tenants:
            if isinstance(t, dict):
                t.pop("webhook_secret", None)
        return {"tenants": tenants, "active_test_tenant": None}

    def _identity_section() -> dict:
        from routes.auth import _admin_me_payload

        return _admin_me_payload(current_admin)

    inbox = _safe("inbox", _inbox_section, {"queue": [], "count": 0, "handoff_count": 0})
    chat_history = _safe("chat_history", _chat_history_section, {"history": []})
    crawl = _safe(
        "crawl",
        _crawl_section,
        {"latest": None, "history": [], "schedule": None, "staged": None},
    )
    customers = _safe("customers", _customers_section, {"customers": [], "count": 0})
    errors = _safe(
        "errors",
        _errors_section,
        {"count": 0, "total": 0, "offset": 0, "has_more": False, "errors": []},
    )
    tenant_detail = _safe("tenant_detail", _tenant_detail_section, None)
    send2 = _safe(
        "send2_credentials",
        _send2_section,
        {"configured": False, "last_synced_at": None},
    )
    my_requests = _safe("my_requests", _my_requests_section, {"requests": []})
    tenants = _safe("tenants", _tenants_section, {"tenants": [], "active_test_tenant": None})
    identity = _safe(
        "identity",
        _identity_section,
        {
            "id": current_admin.get("id"),
            "username": current_admin.get("username"),
            "role": current_admin.get("role"),
            "tenant_id": tenant_id,
        },
    )

    return {
        **stats,
        **overview,
        "response_time": response_time["data"],
        "frequent_questions": questions["questions"],
        "total_unique_questions": questions["total_unique"],
        # Nested dashboard cards — one round-trip for the whole page
        "tenant_id": tenant_id,
        "identity": identity,
        "tenants": tenants,
        "tenant_detail": tenant_detail,
        "inbox": inbox,
        "chat_history": chat_history,
        "crawl": crawl,
        "customers": customers,
        "errors": errors,
        "send2_credentials": send2,
        "my_requests": my_requests,
    }

# ── Customers (aggregated from orders / complaints / chat_history) ────────

@router.post('/customers')
def list_customers(
    q: str = Query("", max_length=100),
    limit: int = Query(200, le=1000),
    current_admin: dict = Depends(require_permission("view_customers")),
):
    """List customers aggregated across orders, complaints and chat history.

    Each customer is identified by their WhatsApp ID (wa_id). The endpoint
    returns their best-known name/mobile, order and complaint totals, total
    spend, and last activity timestamp.
    """
    return admin_list_customers(q=q, limit=limit)

@router.post('/logs')
def get_logs(
    direction: str = Query(None),
    limit: int = Query(100, ge=1, le=500),
    current_admin: dict = Depends(require_super_admin),
):
    return list_webhook_logs(limit=limit, direction=direction)

@router.post('/logs/delete')
def clear_logs(current_admin: dict = Depends(require_super_admin)):
    clear_webhook_logs()
    return {"status": "ok", "message": "Logs cleared"}

# ── Rebuild FAISS index + generate missing embeddings (no restart needed) ─

@router.post("/rebuild-index")
async def rebuild_index(background_tasks: bool = Query(False), payload: dict | None = Body(None), current_admin: dict = Depends(get_current_admin)):
    """
    Rebuild all FAISS indexes and generate any missing embeddings.
    Runs in background by default so the endpoint returns immediately.
    Pass ?background_tasks=false to run synchronously (slower response).

    The rebuild itself is global (a platform power). A super admin is
    view-only inside tenants, so a TENANT-SCOPED rebuild request (a body
    carrying tenant_id) from a super admin is refused (QA D-21, 2026-11-13);
    the global rebuild stays available to them.
    """
    requested_tenant = str((payload or {}).get("tenant_id") or "").strip()
    if requested_tenant and current_admin.get("role") == "super_admin":
        raise HTTPException(
            status_code=403,
            detail="Super admins are view-only inside tenants and cannot rebuild a tenant's index",
        )
    def _do_rebuild():
        results = {}

        # 1. Rebuild KB chunks + missing embeddings + FAISS
        try:
            from kb.services.rag import build_chunks_for_kb, rebuild_faiss_index, generate_missing_embeddings
            build_chunks_for_kb()
            results["kb_chunks"] = "ok"
        except Exception as e:
            logger.error(f"KB build_chunks_for_kb failed: {e}")
            results["kb_chunks"] = f"error: {e}"

        try:
            from kb.services.rag import generate_missing_embeddings
            generate_missing_embeddings()
            results["kb_embeddings"] = "ok"
        except Exception as e:
            logger.error(f"KB generate_missing_embeddings failed: {e}")
            results["kb_embeddings"] = f"error: {e}"

        try:
            from kb.services.rag import rebuild_faiss_index
            rebuild_faiss_index()
            results["kb_faiss"] = "ok"
        except Exception as e:
            logger.error(f"KB rebuild_faiss_index failed: {e}")
            results["kb_faiss"] = f"error: {e}"

        # 2. Rebuild FAQ index (hybrid dense+sparse+reranker)
        try:
            from faq.service import faq_index
            faq_index.build(force=True)
            results["faq_index"] = "ok"
            results["faq_vectors"] = faq_index.index.ntotal if faq_index.is_built else 0
        except Exception as e:
            logger.error(f"FAQ index build failed: {e}")
            results["faq_index"] = f"error: {e}"

        # 3. Rebuild product FAISS index
        try:
            from kb.services.rag import rebuild_product_faiss_index
            rebuild_product_faiss_index()
            results["product_index"] = "ok"
        except Exception as e:
            logger.error(f"Product index build failed: {e}")
            results["product_index"] = f"error: {e}"

        return results

    if background_tasks:
        import threading
        threading.Thread(target=_do_rebuild, daemon=True).start()
        return {"status": "rebuild_started", "detail": "Index rebuild running in background. Check logs for completion."}
    else:
        results = await run_in_threadpool(_do_rebuild)
        return {"status": "ok", "results": results}

# ── Analytics endpoints ───────────────────────────────────────────────────

# ── Top questions ─────────────────────────────────────────────────────────

@router.post('/analytics/top-questions')
def get_top_questions(
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(10, ge=1, le=50),
    current_admin: dict = Depends(get_current_admin),
):
    return analytics_top_questions(
        days=days, limit=limit, tenant_id=scoped_tenant_id(current_admin),
    )

class UnansweredToFAQ(BaseModel):
    query: str
    answer: str
    tenant_id: str = "default"
    module: str = "faq"

@router.post("/analytics/unanswered/convert")
def convert_unanswered_to_faq(
    body: UnansweredToFAQ,
    current_admin: dict = Depends(require_permission("upload_faq")),
):
    """Turn a repeatedly-unanswered question into an FAQ the bot can answer.

    Writes a tenant-tagged faq_dataset row; the embedding is generated on the
    next FAQ index build (missing embeddings are computed there), so this
    insert needs no model in the request path.
    """
    query = body.query.strip()
    answer = body.answer.strip()
    if not query or not answer:
        raise HTTPException(status_code=400, detail="Both query and answer are required")
    scope = scoped_tenant_id(current_admin)
    target_tenant = (body.tenant_id or "").strip() or "default"
    if scope and target_tenant != scope:
        raise HTTPException(status_code=403, detail=f"Admin is scoped to tenant '{scope}'")

    row_id = convert_unanswered_to_faq(
        query=query,
        answer=answer,
        module=body.module.strip() or "faq",
        tenant_id=target_tenant,
        source_file=f"admin_unanswered_{current_admin.get('username', 'admin')}",
    )
    logger.info(
        "UNANSWERED_CONVERTED_TO_FAQ | admin=%s | tenant=%s | faq_id=%s",
        current_admin.get("username"), body.tenant_id, row_id)
    return {
        "ok": True,
        "faq_id": row_id,
        "tenant_id": body.tenant_id,
        "note": "Rebuild the FAQ index (Knowledge Base -> Rebuild) to make this answer live.",
    }

# ── Unanswered queries ────────────────────────────────────────────────────

@router.post('/analytics/unanswered')
def get_unanswered_queries(
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(20, ge=1, le=100),
    current_admin: dict = Depends(get_current_admin),
):
    return analytics_unanswered(
        days=days, limit=limit, tenant_id=scoped_tenant_id(current_admin),
    )

# ── File management ───────────────────────────────────────────────────────

@router.post('/files')
def list_admin_files_api(
    module: str = Query(None),
    search: str = Query(None),
    current_admin: dict = Depends(require_permission("view_files")),
):
    files = list_admin_files()
    if module:
        files = [f for f in files if f.get("module") == module]
    if search:
        s = search.lower()
        files = [f for f in files if s in f.get("name", "").lower()]
    return {"files": files}

@router.post('/files/{filename}/preview')
def preview_admin_file(
    filename: str,
    current_admin: dict = Depends(require_permission("view_files")),
):
    filepath = _find_uploaded_file(filename)
    if not filepath:
        raise HTTPException(status_code=404, detail="File not found")
    media_type = _guess_media_type(filename)
    return FileResponse(filepath, media_type=media_type, headers={"Content-Disposition": f"inline; filename=\"{filename}\""})

@router.post('/files/{filename}/download')
def download_admin_file(
    filename: str,
    current_admin: dict = Depends(require_permission("view_files")),
):
    filepath = _find_uploaded_file(filename)
    if not filepath:
        raise HTTPException(status_code=404, detail="File not found")
    media_type = _guess_media_type(filename)
    return FileResponse(filepath, filename=filename, media_type=media_type, headers={"Content-Disposition": f"attachment; filename=\"{filename}\""})

@router.post('/download-remote')
def download_remote_file(
    url: str = Query(...),
    filename: str = Query(None),
    current_admin: dict = Depends(require_permission("view_files")),
):
    """Proxy-download an arbitrary remote file (e.g. catbox/image hosts) so the
    browser always receives Content-Disposition: attachment, avoiding CORS and
    MIME issues that break direct cross-origin downloads."""
    import httpx
    import mimetypes

    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Invalid URL")
    try:
        from services.site_crawler import BlockedUrlError, assert_public_url
    except ImportError:
        from backend.services.site_crawler import BlockedUrlError, assert_public_url
    try:
        assert_public_url(url)
    except BlockedUrlError as blocked:
        raise HTTPException(status_code=400, detail=str(blocked) or "URL blocked") from blocked
    name = filename or url.split("/")[-1].split("?")[0] or "download"
    try:
        with httpx.Client(trust_env=False, follow_redirects=True, timeout=60) as client:
            resp = client.get(url)
        resp.raise_for_status()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"download-remote failed for {url}: {e}")
        raise HTTPException(status_code=502, detail=f"Failed to fetch remote file: {e}")
    media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return Response(
        content=resp.content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=\"{name}\""},
    )

@router.post('/files/{filename}/delete')
def delete_admin_file_api(
    filename: str,
    current_admin: dict = Depends(require_permission("delete_files")),
):
    filepath = _find_uploaded_file(filename)
    if not filepath:
        raise HTTPException(status_code=404, detail="File not found on disk")
    deleted_faq = delete_file_chunks(filename)
    deleted_kb = delete_knowledge_base_file(filename)
    delete_admin_file(filename, actor=current_admin)
    try:
        os.remove(filepath)
    except OSError:
        # deliberate: the DB records are already deleted; a file that
        # cannot be removed (already gone/locked) is only logged.
        logger.debug("FILE_DELETE_CLEANUP_SKIPPED | path=%s", filepath, exc_info=True)
    logger.info(f"Deleted: {filename} (faq={deleted_faq}, kb={deleted_kb})")
    return {"status": "ok", "filename": filename, "deleted_faq": deleted_faq, "deleted_kb": deleted_kb}

@router.post("/files/upload")
async def upload_admin_file(
    request: Request,
    background_tasks: BackgroundTasks,
    module: str = Query("faq"),
    url: str = Query(None),
    media_type: str = Query(None),
    current_admin: dict = Depends(get_current_admin),
):
    """Upload a FAQ/KB/catalogue file (single-tenant path).

    The tenant-aware variant lives in ``routes/tenant_files.py``; both share
    ``run_upload`` so the extraction/indexing logic exists once.
    """
    return await run_upload(request, module, url, media_type, current_admin, tenant_id=None, background_tasks=background_tasks)

def _process_document_background(
    filepath: str,
    filename: str,
    ext: str,
    module: str,
    effective_url: str,
    effective_media_type: str,
    tenant_id: str | None,
):
    """Background worker for document text extraction, chunking, and vector index builds.

    After chunk indexing, runs full LLM auto-bifurcation (products / FAQ / KB / careful
    brand merge) when AUTO_BIFURCATE_FULL is enabled (default on).
    """
    chunks = []
    bifurcation_stats = None
    try:
        # Drop prior indexed rows for this file so re-uploads do not duplicate.
        try:
            delete_file_chunks(filename, tenant_id=tenant_id)
            delete_knowledge_base_file(filename, tenant_id=tenant_id)
        except Exception as purge_err:
            logger.warning("Pre-ingest purge failed for %s: %s", filename, purge_err)

        results = process_file(filepath)
        if results:
            chunks = results_to_chunks(results)
            if chunks:
                if module == "kb":
                    from database import save_knowledge_base_chunks
                    save_knowledge_base_chunks(
                        chunks,
                        filename,
                        media_url=effective_url,
                        media_type=effective_media_type,
                        tenant_id=tenant_id,
                        replace_existing=True,
                    )
                    try:
                        from kb.services.rag import build_chunks_for_kb, generate_missing_embeddings, rebuild_faiss_index
                        build_chunks_for_kb()
                        generate_missing_embeddings()
                        rebuild_faiss_index()
                        logger.info(f"KB_FAISS_REBUILT | {filename} ({len(chunks)} chunks)")
                    except Exception as e:
                        logger.error(f"KB FAISS rebuild failed after background upload {filename}: {e}")
                else:
                    save_chunks(
                        chunks,
                        module=module,
                        media_url=effective_url,
                        media_type=effective_media_type,
                        tenant_id=tenant_id,
                        replace_existing=True,
                    )
                try:
                    from faq.service import faq_index
                    faq_index.build(force=True)
                    logger.info(f"FAQ_INDEX_AUTOSYNCED | {filename} ({len(chunks)} chunks)")
                except Exception as e:
                    logger.warning(f"FAQ index auto-sync failed after background upload {filename}: {e}")

                # Legacy tenant_kb/tenant_faq writer is OFF by default — those tables
                # are not used by live retrieval (faq_dataset / knowledge_base are).
                # Opt in with AUTO_BIFURCATE=1 only when you still need that path.
                if os.environ.get("AUTO_BIFURCATE", "0").strip().lower() not in ("0", "false", "no", "off"):
                    try:
                        try:
                            from bifurcate import bifurcate_and_save_chunks
                        except ImportError:
                            from backend.bifurcate import bifurcate_and_save_chunks
                        target_tenant = tenant_id or os.environ.get("DEFAULT_TENANT_ID") or "default"
                        split = bifurcate_and_save_chunks(
                            chunks,
                            target_tenant,
                            use_llm=os.environ.get("BIFURCATE_USE_LLM", "1").strip().lower()
                            not in ("0", "false", "no", "off"),
                        )
                        logger.info(
                            "AUTO_BIFURCATION_COMPLETED | %s | tenant=%s | industry=%s | kb=%d faq=%d",
                            filename, target_tenant, split["industry"], split["kb_chunks"], split["faq_chunks"],
                        )
                    except Exception as e:
                        logger.warning(f"Auto-bifurcation failed after background upload {filename}: {e}")

        # Full semantic route: products (live) + FAQs + KB + careful brand/menu merge
        if tenant_id and os.path.exists(filepath):
            try:
                with open(filepath, "rb") as disk_f:
                    raw_bytes = disk_f.read()
                try:
                    from services.upload_auto_router import route_uploaded_document
                except ImportError:
                    from backend.services.upload_auto_router import route_uploaded_document
                bifurcation_stats = route_uploaded_document(
                    tenant_id=tenant_id,
                    filename=filename,
                    content=raw_bytes,
                    actor={"username": "upload_auto_router", "role": "system", "tenant_id": tenant_id},
                )
            except Exception as e:
                logger.warning(f"Full upload auto-router failed for {filename}: {e}", exc_info=True)
                bifurcation_stats = {"status": "error", "error": str(e), "files_processed": [filename]}

        bif_err = (
            isinstance(bifurcation_stats, dict)
            and str(bifurcation_stats.get("status") or "").lower() == "error"
        )
        # Only DOCUMENT-DERIVED bifurcation output counts as useful. The
        # auto-router can also emit template menu buttons / intents from
        # vertical defaults for a document it could not read at all, and
        # counting those let a corrupt upload end 'ready' with 0 chunks and
        # an empty error message (QA 2026-11-13).
        bif_useful = isinstance(bifurcation_stats, dict) and any(
            int(bifurcation_stats.get(k) or 0)
            for k in ("offerings_created", "faqs_saved", "kb_chunks_indexed")
        )
        # Extraction yield: the extractors return a result dict even for a
        # file they could not parse (a corrupt PDF yields empty
        # pages/tables/images). No pages, paragraphs, tables or rows at all
        # means the file itself could not be read.
        parse_failed = not results or not any(
            results.get(k) for k in ("pages", "paragraphs", "tables", "rows", "text")
        )
        # Brochure modules may be deliverable as the file itself (0 chunks OK
        # when the file parsed). FAQ/KB uploads with no extract and no useful
        # bifurcation are failures — and so is any upload whose file could
        # not be parsed at all.
        no_content = len(chunks) == 0 and not bif_useful and (
            bif_err or parse_failed or module in ("faq", "kb")
        )
        if no_content:
            err_msg = None
            if isinstance(bifurcation_stats, dict):
                err_msg = bifurcation_stats.get("error")
            if not err_msg and parse_failed:
                err_msg = (
                    "The file could not be parsed — it may be corrupt, "
                    "password-protected, or in an unsupported format. "
                    "No content could be extracted from it."
                )
            update_admin_file_status(
                filename,
                status="failed",
                chunks_count=0,
                error_message=err_msg or "No text could be extracted or configured from the document",
                tenant_id=tenant_id,
                bifurcation_stats=bifurcation_stats,
            )
            logger.warning(
                "ASYNC_INGESTION_EMPTY | %s | chunks=0 | bif_err=%s | tenant=%s",
                filename, bif_err, tenant_id,
            )
        else:
            update_admin_file_status(
                filename,
                status="ready",
                chunks_count=len(chunks),
                error_message="",
                tenant_id=tenant_id,
                bifurcation_stats=bifurcation_stats,
            )
            logger.info(f"ASYNC_INGESTION_COMPLETED | {filename} | chunks={len(chunks)} | tenant={tenant_id}")
            try:
                from kb.services.brain import clear_response_cache
                clear_response_cache()
            except Exception:
                logger.exception("RESPONSE_CACHE_CLEAR_FAILED | file=%s", filename)

            # Auto-split onboarding/main PDFs into FAQ + KB derivative files.
            if ext.lower() == ".pdf" and os.path.exists(filepath):
                try:
                    from services.pdf_section_extractor import auto_extract_and_register
                    extraction_result = auto_extract_and_register(
                        source_filepath=filepath,
                        original_filename=filename,
                        tenant_id=tenant_id,
                        # Upload polling tracks this exact filename and module.
                        # Keep its ready row and stats when derivatives are added.
                        cleanup_original=False,
                        actor={
                            "username": "auto_extractor",
                            "role": "system",
                            "tenant_id": tenant_id,
                        },
                    )
                    logger.info(
                        "PDF_SECTION_EXTRACTION | %s | faq=%s | kb=%s",
                        filename,
                        extraction_result.get("faq_pdf"),
                        extraction_result.get("kb_pdf"),
                    )
                except Exception as _ext_err:
                    logger.warning(
                        "PDF section extraction failed for %s: %s", filename, _ext_err
                    )
    except Exception as exc:
        logger.error(f"ASYNC_INGESTION_FAILED | {filename}: {exc}", exc_info=True)
        update_admin_file_status(
            filename,
            status="failed",
            error_message=str(exc),
            tenant_id=tenant_id,
            bifurcation_stats=bifurcation_stats,
        )

async def run_upload(
    request: Request,
    module: str,
    url: str | None,
    media_type: str | None,
    current_admin: dict,
    tenant_id: str | None = None,
    background_tasks: BackgroundTasks | None = None,
):
    if module == "kb":
        if not has_permission(current_admin, "upload_kb"):
            raise HTTPException(status_code=403, detail="You do not have permission to upload KB files")
    else:
        if not has_permission(current_admin, "upload_faq"):
            raise HTTPException(status_code=403, detail="You do not have permission to upload FAQ files")
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    content_type = request.headers.get("content-type", "")
    filename = ""
    content = b""
    is_image = False

    if "application/json" in content_type:
        body = await request.json()
        filename = body.get("filename", "")
        raw_b64 = body.get("content", "") or ""
        if isinstance(raw_b64, str) and raw_b64.startswith("data:") and "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            content = base64.b64decode(raw_b64, validate=False)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Invalid Base64 in 'content'. Encode the real file bytes "
                    "(not the placeholder BASE64_FILE_CONTENT). "
                    f"Decoder said: {exc}"
                ),
            ) from exc
        if not content:
            raise HTTPException(
                status_code=400,
                detail="Decoded file content is empty — check the Base64 payload.",
            )
        if not url:
            url = body.get("url")
        if not media_type:
            media_type = body.get("media_type")
    elif "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload and hasattr(upload, "read"):
            filename = upload.filename or "unknown"
            content = await upload.read()
            if hasattr(upload, "content_type") and upload.content_type and upload.content_type.startswith("image/"):
                is_image = True
        url = form.get("url") or url
        media_type = form.get("media_type") or media_type
    else:
        raise HTTPException(status_code=400, detail="Unsupported content type")

    if not filename:
        raise HTTPException(status_code=400, detail="Missing filename")

    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Files must be under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )

    ext = Path(filename).suffix.lower()
    image_exts = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
    if ext in image_exts or is_image:
        # Store images on this backend and return its configured public URL.
        try:
            from services.media_host import upload_public_image
        except ImportError:
            from backend.services.media_host import upload_public_image
        effective_url = await run_in_threadpool(
            upload_public_image, content, filename or "image.png", media_type or ""
        )
        if not effective_url:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Image upload failed. Configure PUBLIC_BASE_URL and verify UPLOAD_DIR."
                ),
            )
        effective_media_type = media_type or ext.lstrip(".")
        save_admin_file(
            filename,
            ext.lstrip("."),
            module,
            len(content),
            url=effective_url,
            tenant_id=tenant_id,
            actor=current_admin,
        )
        return {
            "status": "ok",
            "filename": filename,
            "module": module,
            "chunks": 0,
            "size": len(content),
            "file_url": effective_url,
        }

    if ext not in SUPPORTED:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")

    # Store on disk and expose PDFs through PUBLIC_BASE_URL. Catalogue PDF text is intentionally
    # NOT imported into products — "catalogue" requests send the PDF.
    module_dir = os.path.join(UPLOAD_DIR, module)
    os.makedirs(module_dir, exist_ok=True)
    filepath = os.path.join(module_dir, filename)
    with open(filepath, "wb") as f:
        f.write(content)
    size = len(content)

    local_rel = f"/uploaded_files/{module}/{filename}"
    tunnel_url = None
    if not url:
        try:
            from services.media_host import absolutize_upload_url
        except ImportError:
            from backend.services.media_host import absolutize_upload_url
        tunnel_url = absolutize_upload_url(local_rel)
        if tunnel_url and tunnel_url != local_rel:
            logger.info(f"PDF_PUBLIC_BASE | {filename} -> {tunnel_url}")

    effective_url = url or tunnel_url or local_rel
    effective_media_type = media_type or ext.lstrip(".")

    save_admin_file(
        filename,
        ext.lstrip("."),
        module,
        size,
        file_path=filepath,
        url=effective_url,
        tenant_id=tenant_id,
        actor=current_admin,
        status="processing",
        chunks_count=0,
    )

    if background_tasks:
        background_tasks.add_task(
            _process_document_background,
            filepath,
            filename,
            ext,
            module,
            effective_url,
            effective_media_type,
            tenant_id,
        )
    else:
        asyncio.create_task(
            run_in_threadpool(
                _process_document_background,
                filepath,
                filename,
                ext,
                module,
                effective_url,
                effective_media_type,
                tenant_id,
            )
        )

    logger.info(f"ASYNC_INGESTION_DISPATCHED | {filename} ({size} bytes) | tenant={tenant_id}")
    return {
        "status": "ok",
        "state": "processing",
        "filename": filename,
        "module": module,
        "chunks": 0,
        "size": size,
        "file_url": effective_url,
        "message": f"Document '{filename}' uploaded successfully. Vector chunking and index builds are processing in the background.",
    }

# ── Chat history with user lookup ─────────────────────────────────────────

@router.post('/chat-history')
def get_chat_history_api(
    days: int = Query(30, ge=1, le=1095),
    from_date: str = Query(None),
    to_date: str = Query(None),
    search: str = Query(None),
    current_admin: dict = Depends(require_permission("chat_history")),
):
    return admin_chat_history(
        days=days,
        from_date=from_date,
        to_date=to_date,
        search=search,
        tenant_id=scoped_tenant_id(current_admin),
    )

# ── Products / Catalogue ──────────────────────────────────────────────────

@router.post("/products")
def create_product_api(
    data: dict,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    name = data.get("name", "")
    slug = data.get("slug", "")
    if not name or not slug:
        raise HTTPException(status_code=400, detail="name and slug are required")
    pid = save_product(
        name=name,
        slug=slug,
        category=data.get("category", "general"),
        description=data.get("description", ""),
        short_description=data.get("short_description", ""),
        price=data.get("price", ""),
        mrp=data.get("mrp", ""),
        unit=data.get("unit", "piece"),
        moq=data.get("moq", ""),
        media_url=data.get("media_url"),
        media_type=data.get("media_type", "image"),
        ingredients=data.get("ingredients", []),
        sort_order=data.get("sort_order", 0),
        stock_quantity=data.get("stock_quantity"),
        nutritional_facts=data.get("nutritional_facts"),
        bulk_discount_tiers=data.get("bulk_discount_tiers", []),
        actor=current_admin,
    )
    return {"status": "ok", "id": pid}

@router.post('/products/{product_id}/update')
def update_product_api(
    product_id: int,
    data: dict,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    allowed = {k: v for k, v in data.items() if k in {
        "name", "slug", "category", "description", "short_description",
        "price", "mrp", "unit", "moq", "media_url", "media_type", "ingredients", "is_active", "sort_order",
        "stock_quantity", "nutritional_facts", "bulk_discount_tiers"
    }}
    if "ingredients" in allowed and isinstance(allowed["ingredients"], list):
        allowed["ingredients"] = json.dumps(allowed["ingredients"])
    if "bulk_discount_tiers" in allowed and isinstance(allowed["bulk_discount_tiers"], list):
        allowed["bulk_discount_tiers"] = json.dumps(allowed["bulk_discount_tiers"])
    ok = update_product(product_id, actor=current_admin, **allowed)
    if not ok:
        raise HTTPException(status_code=400, detail="Update failed")
    return {"status": "ok"}

@router.post('/products/{product_id}/delete')
def delete_product_api(
    product_id: int,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    ok = delete_product(product_id, hard=True, actor=current_admin)
    if not ok:
        raise HTTPException(status_code=400, detail="Delete failed")
    return {"status": "ok"}

async def _upload_to_catbox(filename: str, content: bytes, content_type: str = "application/octet-stream") -> str:
    """Legacy helper name: store bytes on this backend, never on Catbox."""
    try:
        from services.media_host import upload_public_media
    except ImportError:
        from backend.services.media_host import upload_public_media
    subdir = "product_images" if content_type.startswith("image/") else "brochures"
    url = await run_in_threadpool(upload_public_media, content, filename, content_type, subdir=subdir)
    if not url:
        raise HTTPException(status_code=503, detail="Local media hosting is not configured")
    return url

@router.post("/upload/image")
async def upload_public_image_file(
    file: UploadFile = File(...),
    current_admin: dict = Depends(get_current_admin),
):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Only image files are allowed")

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="The file is empty")
    try:
        from services.media_host import upload_public_image
    except ImportError:
        from backend.services.media_host import upload_public_image
    url = await run_in_threadpool(
        upload_public_image,
        contents,
        file.filename or "image.png",
        file.content_type,
    )
    if not url:
        raise HTTPException(status_code=503, detail="Public image hosting is not configured")
    return {"url": url, "media_type": file.content_type}

LOGOS_DIR = os.path.join(UPLOAD_DIR, "logos")
os.makedirs(LOGOS_DIR, exist_ok=True)
MAX_LOGO_BYTES = 5 * 1024 * 1024

@router.post("/upload/logo")
async def upload_logo(file: UploadFile = File(...)):
    """Store a company logo on disk and return a URL the console can render.

    Kept local (served at ``/api/logos/...``) so it needs no third-party host or
    API key; the profile stores the returned URL as ``brand.logo_url``. PNG only.
    """
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext != ".png" or not (file.content_type or "").startswith("image/png"):
        raise HTTPException(status_code=400, detail="The logo must be a PNG image")

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="The file is empty")
    if len(contents) > MAX_LOGO_BYTES:
        raise HTTPException(status_code=413, detail="The logo must be under 5 MB")

    name = f"{uuid.uuid4().hex}.png"
    with open(os.path.join(LOGOS_DIR, name), "wb") as handle:
        handle.write(contents)
    return {"url": f"/api/logos/{name}", "media_type": "image/png"}

@router.post("/upload/catbox")
async def upload_to_catbox(file: UploadFile = File(...)):
    """Backward-compatible endpoint that now stores files on this backend."""
    contents = await file.read()
    url = await _upload_to_catbox(
        file.filename or "file",
        contents,
        file.content_type or "application/octet-stream",
    )
    return {"url": url, "media_type": file.content_type or "application/octet-stream"}

#: Chat attachments (admin chat + live inbox) are stored on our own disk under
#: ``uploaded_files/chat_attachments`` and served at ``/api/uploads/chat/...``
#: (mounted in main.py) so no third-party host or API key is involved. Kept
#: small enough not to hold a request open for minutes.
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
CHAT_ATTACHMENTS_DIR = os.path.join(UPLOAD_DIR, "chat_attachments")
os.makedirs(CHAT_ATTACHMENTS_DIR, exist_ok=True)

def decode_attachment_body(data: dict) -> tuple[str, bytes, str | None]:
    """Validate a base64 JSON attachment body into ``(filename, bytes, type)``."""
    filename = (data.get("filename") or "").strip()
    raw = data.get("content") or ""
    if not isinstance(raw, str):
        raise HTTPException(status_code=400, detail="content must be a base64 string")
    raw = raw.strip()
    # FileReader / some clients send a data-URL; strip the prefix before decode.
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1].strip()
    if not filename or not raw:
        raise HTTPException(status_code=400, detail="filename and content are required")
    try:
        content = base64.b64decode(raw, validate=False)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"content must be base64 ({type(exc).__name__})",
        ) from exc
    if not content:
        raise HTTPException(status_code=400, detail="The file is empty")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Attachments must be under {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB",
        )
    return filename, content, data.get("media_type")

def _form_text(form, *keys: str) -> str | None:
    """First non-empty plain form field among ``keys`` (skips UploadFile values)."""
    for key in keys:
        value = form.get(key)
        if value is None or hasattr(value, "read"):
            continue
        text = str(value).strip()
        if text:
            return text
    return None


async def read_attachment_upload(
    request,
) -> tuple[str, bytes, str | None, dict]:
    """Read an inbox/chat attachment from multipart ``file`` or JSON+base64.

    Preferred: ``multipart/form-data`` with field ``file`` (raw bytes).
    Optional form/JSON fields: ``wa_id`` / ``wab_id``, ``message``.
    Also accepted: ``application/json`` body
    ``{filename, content (base64), media_type?, wa_id?, message?}``.

    Returns ``(filename, content, media_type, extras)``.
    """
    content_type = (request.headers.get("content-type") or "").lower()
    logger.info(
        "CHAT_ATTACH_REQUEST | content_type=%s | content_length=%s",
        (content_type[:80] or "(missing)"),
        request.headers.get("content-length") or "?",
    )

    if "multipart/form-data" in content_type:
        form = await request.form()
        if form.get("user_id") not in (None, ""):
            request.state.attach_user_id = form.get("user_id")
        if form.get("wa_id") not in (None, ""):
            request.state.attach_wa_id = form.get("wa_id")
        upload = None
        for key in ("file", "attachment", "document", "pdf", "files"):
            candidate = form.get(key)
            if candidate is not None and hasattr(candidate, "read"):
                upload = candidate
                break
        if upload is None:
            # Some UIs send files[] / file[] as a list.
            for key in ("file", "files", "attachment"):
                candidate = form.getlist(key) if hasattr(form, "getlist") else []
                for item in candidate or []:
                    if item is not None and hasattr(item, "read"):
                        upload = item
                        break
                if upload is not None:
                    break
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(
                status_code=400,
                detail="multipart field 'file' is required",
            )
        content = await upload.read()
        filename = (
            str(getattr(upload, "filename", None) or form.get("filename") or "attachment")
        ).strip() or "attachment"
        media_type = (
            getattr(upload, "content_type", None)
            or form.get("media_type")
            or None
        )
        if isinstance(media_type, str):
            media_type = media_type.strip() or None
        if not content:
            raise HTTPException(status_code=400, detail="The file is empty")
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Attachments must be under {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB",
            )
        wa_raw = _form_text(form, "wa_id", "wab_id", "waId")
        msg_raw = _form_text(form, "message", "caption", "text") or ""
        extras = {
            "wa_id": (wa_raw or "").strip().strip('"').strip("'") or None,
            "message": msg_raw.strip().strip('"').strip("'"),
            "user_id": _form_text(form, "user_id", "userId"),
        }
        return filename, content, media_type, extras

    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid JSON body ({type(exc).__name__})",
            ) from exc
        if not isinstance(data, dict):
            raise HTTPException(
                status_code=400,
                detail="JSON body must be an object with filename and content",
            )
        if data.get("user_id") not in (None, ""):
            request.state.attach_user_id = data.get("user_id")
        if data.get("wa_id") not in (None, ""):
            request.state.attach_wa_id = data.get("wa_id")
        filename, content, media_type = decode_attachment_body(data)
        extras = {
            "wa_id": str(
                data.get("wa_id")
                or data.get("wab_id")
                or data.get("waId")
                or ""
            ).strip()
            or None,
            "message": str(data.get("message") or data.get("caption") or data.get("text") or "").strip(),
        }
        return filename, content, media_type, extras

    raise HTTPException(
        status_code=400,
        detail=(
            "Send multipart/form-data field 'file', or JSON "
            "{filename, content (base64), media_type?, wa_id?, message?}"
            f" (got content-type={content_type[:60] or 'missing'})"
        ),
    )

def _compress_chat_image(content: bytes, filename: str) -> tuple[bytes, str, str | None]:
    """Downscale large inbox images so Send2 can fetch them before its read timeout.

    Returns ``(bytes, ext, media_type)``. Non-images / failures return the original.
    """
    ext = Path(filename).suffix.lower() or ".png"
    # Keep small files as-is (Send2 hang is mostly large/slow public fetches).
    if len(content) <= 350_000:
        return content, ext, None
    try:
        from io import BytesIO
        from PIL import Image
    except Exception:
        return content, ext, None
    try:
        img = Image.open(BytesIO(content))
        img.load()
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")
        max_side = 1280
        w, h = img.size
        if max(w, h) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=82, optimize=True)
        compressed = out.getvalue()
        if not compressed or len(compressed) >= len(content):
            return content, ext, None
        logger.info(
            "CHAT_ATTACH_COMPRESS | %s | %s -> %s bytes",
            filename, len(content), len(compressed),
        )
        return compressed, ".jpg", "image/jpeg"
    except Exception:
        logger.warning("CHAT_ATTACH_COMPRESS_SKIP | %s", filename, exc_info=True)
        return content, ext, None


def _public_media_reachable(url: str, *, expect_image: bool = False) -> bool:
    """True when PUBLIC_BASE_URL actually serves the bytes (not a JSON 404 envelope)."""
    if not url.startswith(("http://", "https://")):
        return False
    try:
        import requests
        resp = requests.head(url, timeout=8, allow_redirects=True)
        ctype = (resp.headers.get("content-type") or "").lower()
        # Some stacks only implement GET; fall back when HEAD is empty/odd.
        if resp.status_code >= 400 or "json" in ctype or (expect_image and not ctype.startswith("image/")):
            resp = requests.get(url, timeout=12, stream=True, allow_redirects=True)
            ctype = (resp.headers.get("content-type") or "").lower()
            # Read a tiny prefix so we do not pull multi-MB bodies on failure pages.
            try:
                next(resp.iter_content(256), b"")
            finally:
                resp.close()
        if resp.status_code != 200:
            return False
        if "json" in ctype:
            return False
        if expect_image and not ctype.startswith("image/"):
            return False
        return True
    except Exception:
        logger.debug("CHAT_ATTACH_PUBLIC_CHECK_FAIL | url=%s", url[:160], exc_info=True)
        return False


def _mirror_chat_attachment_to_peers(stored_name: str, content: bytes, media_type: str | None) -> list[str]:
    """Push the exact stored filename to peer API hosts that front PUBLIC_BASE_URL."""
    try:
        from routing.config import CHAT_ATTACH_MIRROR_BASES, CHAT_ATTACH_MIRROR_TOKEN
    except Exception:
        return []
    bases = list(CHAT_ATTACH_MIRROR_BASES or [])
    token = str(CHAT_ATTACH_MIRROR_TOKEN or "").strip()
    if not bases or not stored_name or not content:
        return []
    import requests
    ok_hosts: list[str] = []
    for base in bases:
        url = f"{base}/api/admin/internal/mirror/chat_attachment"
        try:
            resp = requests.post(
                url,
                headers={"X-Mirror-Token": token} if token else {},
                files={
                    "file": (
                        stored_name,
                        content,
                        media_type or "application/octet-stream",
                    )
                },
                data={"filename": stored_name},
                timeout=30,
            )
            if resp.status_code < 300:
                ok_hosts.append(base)
                logger.info("CHAT_ATTACH_MIRROR_OK | host=%s | file=%s", base, stored_name)
            else:
                logger.warning(
                    "CHAT_ATTACH_MIRROR_FAIL | host=%s | status=%s | body=%s",
                    base, resp.status_code, (resp.text or "")[:160],
                )
        except Exception as exc:
            logger.warning("CHAT_ATTACH_MIRROR_ERR | host=%s | err=%s", base, exc)
    return ok_hosts


@router.post("/internal/mirror/chat_attachment")
async def mirror_chat_attachment_receive(request: Request):
    """Receive a chat attachment mirrored from a peer API host.

    Writes the exact ``filename`` into ``chat_attachments`` so PUBLIC_BASE_URL
    paths match the uploader. Protected by ``X-Mirror-Token``.
    """
    try:
        from routing.config import CHAT_ATTACH_MIRROR_TOKEN
        expected = str(CHAT_ATTACH_MIRROR_TOKEN or "").strip()
    except Exception:
        expected = "chat-attach-mirror"
    got = str(request.headers.get("X-Mirror-Token") or "").strip()
    if expected and got != expected:
        raise HTTPException(status_code=403, detail="Invalid mirror token")

    form = await request.form()
    upload = form.get("file")
    stored_name = str(form.get("filename") or getattr(upload, "filename", "") or "").strip()
    stored_name = os.path.basename(stored_name)
    if not stored_name or not re.match(r"^[A-Za-z0-9._-]+$", stored_name):
        raise HTTPException(status_code=400, detail="filename required")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(status_code=400, detail="file required")
    content = await upload.read()
    if not content:
        raise HTTPException(status_code=400, detail="empty file")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="file too large")

    os.makedirs(CHAT_ATTACHMENTS_DIR, exist_ok=True)
    dest = os.path.join(CHAT_ATTACHMENTS_DIR, stored_name)
    with open(dest, "wb") as handle:
        handle.write(content)
    logger.info("CHAT_ATTACH_MIRROR_RECV | file=%s | bytes=%s", stored_name, len(content))
    return {"status": "ok", "filename": stored_name, "size": len(content)}


async def store_chat_attachment(filename: str, content: bytes, media_type: str | None = None) -> dict:
    """Save a chat/inbox attachment and return a public WhatsApp-ready URL.

    Images and documents are always served directly from this backend.
    When this host is not the PUBLIC_BASE_URL origin, the file is mirrored to
    peer hosts so Send2/WhatsApp can fetch it.
    """
    ext = Path(filename).suffix.lower()
    is_image = (media_type or "").startswith("image/") or ext in _IMAGE_EXTS
    if is_image:
        content, ext, compressed_type = _compress_chat_image(content, filename)
        if compressed_type:
            media_type = compressed_type
    safe_ext = ext if 0 < len(ext) <= 10 else (".png" if is_image else ".bin")
    stored = f"{uuid.uuid4().hex}{safe_ext}"
    local_path = os.path.join(CHAT_ATTACHMENTS_DIR, stored)
    with open(local_path, "wb") as handle:
        handle.write(content)

    # Both mounts serve the same folder; prefer /uploaded_files/... for WhatsApp
    # because it matches the rest of media_host and is reliably proxied.
    api_path = f"/api/uploads/chat/{stored}"
    files_path = f"/uploaded_files/chat_attachments/{stored}"
    from routing.config import PUBLIC_BASE_URL
    base = (PUBLIC_BASE_URL or "").rstrip("/")
    public_url = f"{base}{files_path}" if base else files_path
    api_url = f"{base}{api_path}" if base else api_path

    logger.info("CHAT_ATTACH_LOCAL | %s -> %s", filename, public_url)

    # Dual-host fix: .114 local disk is invisible to leewaybook.in (.43).
    if base and not _public_media_reachable(public_url, expect_image=is_image):
        mirrored = await run_in_threadpool(
            _mirror_chat_attachment_to_peers,
            stored,
            content,
            media_type or ("image/jpeg" if is_image else "application/octet-stream"),
        )
        if mirrored and not _public_media_reachable(public_url, expect_image=is_image):
            logger.warning(
                "CHAT_ATTACH_PUBLIC_STILL_MISSING | url=%s | mirrored=%s",
                public_url, mirrored,
            )
        elif mirrored:
            logger.info("CHAT_ATTACH_PUBLIC_OK | url=%s | via_mirror=%s", public_url, mirrored)

    return {
        "url": public_url,
        "local_url": api_path,
        "api_url": api_url,
        "name": filename,
        "type": "image" if is_image else "document",
        "size": len(content),
        "media_type": media_type or ("image/*" if is_image else "application/octet-stream"),
    }

# ── Menu Editor (admin-editable WhatsApp menus) ──────────────────────────
#
# HOW IT WORKS NOW (the "toggling one item kills the whole menu" fix):
# The `menus` table stores PER-ITEM OVERRIDES on top of the hard-coded
# defaults in services/menu_catalog.py — it is never a replacement for the
# whole menu. GET endpoints therefore ALWAYS return the full merged list
# (every default item + admin-created items, with override values applied),
# so the editor keeps showing all items no matter how many have been edited.
# A single PUT toggling is_active now hides exactly that one item at runtime.

KNOWN_MENU_KEYS = ["kb_main"]

@router.post("/menus")
def list_menus_api(current_admin: dict = Depends(get_current_admin)):
    """All menu keys with their full merged item lists (defaults + overrides)."""
    return {
        "menus": [
            {"menu_key": key, "items": get_menu_editor_items(key)}
            for key in KNOWN_MENU_KEYS
        ]
    }

# NOTE: nested settings / items / reorder / reset / update / delete routes
# are declared before the bare POST /menus/{menu_key} so path segments like
# "settings" are never captured as a menu_key or item_id.
@router.post("/menus/{menu_key}/settings")
def get_menu_settings_api(menu_key: str, current_admin: dict = Depends(get_current_admin)):
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")
    return {"menu_key": menu_key, "settings": get_menu_settings(menu_key)}

@router.post("/menus/{menu_key}/settings/update")
def set_menu_settings_api(
    menu_key: str,
    data: dict,
    request: Request,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")
    before = get_menu_settings(menu_key)
    if not set_menu_settings(menu_key, **data):
        raise HTTPException(status_code=400, detail="No valid settings fields supplied")
    after = get_menu_settings(menu_key)
    changed = {key: {"before": before.get(key), "after": after.get(key)} for key in data if before.get(key) != after.get(key)}
    _record_audit(action="menu_settings_updated", actor=current_admin, resource_type="menu", resource_id=menu_key, details={"changed_fields": sorted(changed), "changes": changed})
    invalidate_menu_cache()
    return {"ok": True, "menu_key": menu_key, "settings": after}

@router.post("/menus/{menu_key}/{item_id}/update")
def update_menu_item_api(
    menu_key: str,
    item_id: str,
    data: dict,
    request: Request,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    """Edit any field of a menu item, including item_id.

    Only the supplied fields are changed; everything else keeps its current
    effective value (DB override or code default). This is the fix for
    "can't edit menu items": a toggle of is_active no longer wipes the
    item's other fields, and editing/renaming an item that has never been
    saved to the DB works too (it used to 404 for renames).
    """
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")

    # ── item_id rename ──────────────────────────────────────────────────
    new_item_id = data.get("item_id")
    if new_item_id and new_item_id != item_id:
        new_item_id = str(new_item_id).strip()
        if not new_item_id:
            raise HTTPException(status_code=400, detail="item_id cannot be empty")
        if get_effective_item(menu_key, new_item_id):
            raise HTTPException(status_code=400, detail=f"item_id '{new_item_id}' already exists")

        # BUG FIX: resolve the CURRENT item through the merged view so
        # renaming a never-edited (code-default) item works instead of 404.
        effective = get_effective_item(menu_key, item_id)
        if not effective:
            raise HTTPException(status_code=404, detail=f"Item {item_id} not found")

        # Merge incoming fields over the effective (DB-over-default) values
        merged = {
            "title": data.get("title", effective["title"]),
            "description": data.get("description", effective["description"]),
            "section": data.get("section", effective["section"]),
            "icon": data.get("icon", effective["icon"]),
            "sort_order": data.get("sort_order", effective["sort_order"]),
            "is_active": data.get("is_active", bool(effective["is_active"])),
        }

        # Delete old override row (if any), upsert the full item under the new key.
        # If the old id is a hard-coded code default, hide it with an inactive
        # override row — with per-item merge semantics the default would
        # otherwise keep reappearing alongside the renamed copy.
        try:
            from database import delete_menu_item
        except Exception:
            def delete_menu_item(mkey, iid):
                with get_db_context() as conn:
                    cur = conn.execute(
                        "DELETE FROM menus WHERE menu_key=? AND item_id=?", (mkey, iid)
                    )
                return cur.rowcount > 0

        delete_menu_item(menu_key, item_id)
        if effective["is_default"]:
            upsert_menu_item(menu_key, item_id, is_active=False)
        upsert_menu_item(menu_key, new_item_id, **merged)
        _record_audit(action="menu_item_updated", actor=current_admin, resource_type="menu_item", resource_id=f"{menu_key}/{new_item_id}", details={"menu_key": menu_key, "item_id": new_item_id, "renamed_from": item_id, "changed_fields": ["item_id", "title", "description", "section", "icon", "sort_order", "is_active"]})
        invalidate_menu_cache()
        return {"ok": True, "menu_key": menu_key, "item_id": new_item_id, "renamed_from": item_id}

    # ── normal field update (partial — unprovided fields are preserved) ──
    allowed = {"title", "description", "section", "icon", "sort_order", "is_active"}
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        raise HTTPException(status_code=400, detail="No editable fields supplied")
    effective = get_effective_item(menu_key, item_id)
    if not effective:
        raise HTTPException(status_code=404, detail=f"Item {item_id} not found")
    changed = {key: {"before": effective.get(key), "after": value} for key, value in fields.items() if effective.get(key) != value}
    upsert_menu_item(menu_key, item_id, **fields)
    if changed:
        _record_audit(action="menu_item_updated", actor=current_admin, resource_type="menu_item", resource_id=f"{menu_key}/{item_id}", details={"menu_key": menu_key, "item_id": item_id, "changed_fields": sorted(changed), "changes": changed})
    invalidate_menu_cache()
    return {"ok": True, "menu_key": menu_key, "item_id": item_id}

@router.post("/menus/{menu_key}/items")
def create_menu_item_api(
    menu_key: str,
    data: dict,
    request: Request,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    """Add a brand-new item to the menu (stored as a DB row; it is not part
    of the code defaults, so Reset removes it)."""
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")

    item_id = str(data.get("item_id", "")).strip()
    title = str(data.get("title", "")).strip()
    if not item_id or not title:
        raise HTTPException(status_code=400, detail="item_id and title are required")
    if get_effective_item(menu_key, item_id):
        raise HTTPException(status_code=400, detail=f"item_id '{item_id}' already exists")

    ok = upsert_menu_item(
        menu_key,
        item_id,
        title=title,
        description=data.get("description", ""),
        section=data.get("section", "General"),
        icon=data.get("icon", ""),
        sort_order=data.get("sort_order"),
        is_active=bool(data.get("is_active", True)),
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Could not create menu item")
    _record_audit(action="menu_item_created", actor=current_admin, resource_type="menu_item", resource_id=f"{menu_key}/{item_id}", details={"menu_key": menu_key, "item_id": item_id, "title": title[:120], "section": str(data.get("section", "General"))[:80]})
    invalidate_menu_cache()
    return {"ok": True, "menu_key": menu_key, "item_id": item_id}

@router.post("/menus/{menu_key}/reorder")
def reorder_menu_items_api(
    menu_key: str,
    data: dict,
    request: Request,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    """Set the display order for the whole menu in one call.

    Body: {"item_ids": ["menu_products", "menu_new_arrivals", ...]} — the
    list position becomes each item's sort_order. Items not included keep
    their current order (they sort after the listed ones).
    """
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")

    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    item_ids = data.get("item_ids")
    if not isinstance(item_ids, list) or not item_ids:
        raise HTTPException(status_code=400, detail="item_ids (non-empty list) is required")

    applied = 0
    for idx, iid in enumerate(item_ids):
        if upsert_menu_item(menu_key, str(iid).strip(), sort_order=idx):
            applied += 1
    _record_audit(action="menu_reordered", actor=current_admin, resource_type="menu", resource_id=menu_key, details={"menu_key": menu_key, "item_count": applied, "item_ids": [str(i)[:80] for i in item_ids[:100]]})
    invalidate_menu_cache()
    return {"ok": True, "menu_key": menu_key, "reordered": applied}

@router.post("/menus/{menu_key}/{item_id}/delete")
def delete_menu_item_api(
    menu_key: str,
    item_id: str,
    request: Request,
    current_admin: dict = Depends(require_permission("edit_delete_products")),
):
    """Remove an item from the menu.

    - Admin-created items: the DB row is deleted entirely.
    - Code-default items: cannot be removed (they live in code), so they are
      hidden with an inactive override row — they come back on Reset.
    """
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")

    effective = get_effective_item(menu_key, item_id)
    if not effective:
        raise HTTPException(status_code=404, detail=f"Item {item_id} not found")

    if effective["is_default"]:
        upsert_menu_item(menu_key, item_id, is_active=False)
        _record_audit(action="menu_item_deleted", actor=current_admin, resource_type="menu_item", resource_id=f"{menu_key}/{item_id}", details={"menu_key": menu_key, "item_id": item_id, "title": str(effective.get("title", ""))[:120], "hidden": True})
        invalidate_menu_cache()
        return {"ok": True, "menu_key": menu_key, "item_id": item_id, "hidden": True}

    try:
        from database import delete_menu_item
    except Exception:
        def delete_menu_item(mkey, iid):
            with get_db_context() as conn:
                cur = conn.execute(
                    "DELETE FROM menus WHERE menu_key=? AND item_id=?", (mkey, iid)
                )
            return cur.rowcount > 0

    deleted = delete_menu_item(menu_key, item_id)
    invalidate_menu_cache()
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Item {item_id} not found")
    _record_audit(action="menu_item_deleted", actor=current_admin, resource_type="menu_item", resource_id=f"{menu_key}/{item_id}", details={"menu_key": menu_key, "item_id": item_id, "title": str(effective.get("title", ""))[:120], "hidden": False})
    return {"ok": True, "menu_key": menu_key, "item_id": item_id, "hidden": False}

@router.post("/menus/{menu_key}/reset")
def reset_menu_api(menu_key: str, request: Request, current_admin: dict = Depends(require_permission("edit_delete_products"))):
    """Delete DB overrides (items + settings) for one menu; code defaults take effect again."""
    try:
        from backend.services.audit_context import set_audit_actor
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")
    removed = reset_menu(menu_key)
    _record_audit(action="menu_reset", actor=current_admin, resource_type="menu", resource_id=menu_key, details={"menu_key": menu_key, "removed_count": removed})
    invalidate_menu_cache()
    return {"ok": True, "menu_key": menu_key, "removed": removed}

@router.post("/menus/{menu_key}")
def get_menu_api(menu_key: str, current_admin: dict = Depends(get_current_admin)):
    if menu_key not in KNOWN_MENU_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown menu_key: {menu_key}")

    # BUG FIX: this used to return ONLY the raw DB rows once a single edit
    # existed, which made every other menu item vanish from the editor after
    # the first save/toggle. get_menu_editor_items() always merges the code
    # defaults with the DB overrides so the editor sees the complete menu.
    return {
        "menu_key": menu_key,
        "items": get_menu_editor_items(menu_key),
        "settings": get_menu_settings(menu_key),
    }

# ============================================================================
# BROCHURE MANAGEMENT ENDPOINTS
# ============================================================================

class BrochureInfo(BaseModel):
    name: str
    module: str
    description: str = ""
    category: str = ""
    tags: List[str] = []

@router.post('/brochures', dependencies=[Depends(get_current_admin)])
async def list_brochures(tenant_id: str = Query(None)):
    """List all brochures for a tenant or globally."""
    from backend.services.brochure_service import BrochureService
    
    service = BrochureService()
    brochures = service.get_all_brochures(tenant_id)
    
    result = []
    for brochure in brochures:
        result.append({
            "id": brochure.file_id,
            "tenant_id": brochure.tenant_id,
            "module": brochure.module,
            "name": brochure.name,
            "filename": brochure.filename,
            "url": brochure.url,
            "size": brochure.size,
            "keywords": brochure.keywords,
            "metadata": brochure.metadata,
            "created_at": brochure.created_at,
        })
    
    return {"ok": True, "brochures": result, "count": len(result)}

@router.post('/brochures/{brochure_id}', dependencies=[Depends(get_current_admin)])
async def get_brochure(brochure_id: int):
    """Get information about a specific brochure."""
    from backend.services.brochure_service import BrochureService
    
    service = BrochureService()
    
    try:
        row = get_admin_file_row(brochure_id)
        if row:
                brochure = service.Brochure(
                    file_id=row["id"],
                    tenant_id=row["tenant_id"] or "",
                    module=row["module"] or "general",
                    name=row["name"] or "",
                    filename=row["name"] or row.get("filename", ""),
                    url=row["url"] or "",
                    file_path=row["file_path"] or "",
                    ext=row["ext"] or "",
                    size=row["size"] or 0,
                    doc_id=row["doc_id"] or None,
                    created_at=row["created_at"] or "",
                )
                return {
                    "ok": True,
                    "brochure": {
                        "id": brochure.file_id,
                        "tenant_id": brochure.tenant_id,
                        "module": brochure.module,
                        "name": brochure.name,
                        "filename": brochure.filename,
                        "url": brochure.url,
                        "size": brochure.size,
                        "keywords": brochure.keywords,
                        "metadata": brochure.metadata,
                        "created_at": brochure.created_at,
                    }
                }
    except Exception as e:
        logger.error(f"Failed to get brochure {brochure_id}: {e}")
    
    return {"ok": False, "error": f"Brochure {brochure_id} not found"}

@router.post('/brochures/{brochure_id}/delete', dependencies=[Depends(get_current_admin)])
async def delete_brochure(brochure_id: int, current_admin: dict = Depends(get_current_admin)):
    """Delete a specific brochure."""
    try:
        row = get_admin_file_row(brochure_id)
        if not row:
            return {"ok": False, "error": f"Brochure {brochure_id} not found"}
        if not delete_admin_file_row(brochure_id):
            return {"ok": False, "error": f"Brochure {brochure_id} not found"}
        audit = dict(
            action="brochure_delete",
            actor=current_admin,
            resource_type="brochure",
            resource_id=brochure_id,
            details={"filename": row.get("name", "Unknown"), "module": row.get("module", "unknown")},
        )
        if use_mongodb():
            record_admin_audit_event(None, **audit)
        else:
            with get_db_context() as conn:
                record_admin_audit_event(conn, **audit)
        
        return {"ok": True, "deleted": brochure_id}
        
    except Exception as e:
        logger.error(f"Failed to delete brochure {brochure_id}: {e}")
        return {"ok": False, "error": str(e)}

@router.post("/brochures/upload", dependencies=[Depends(get_current_admin)])
async def upload_brochure(
    file: UploadFile = File(...),
    module: str = Form("catalogue"),
    name: str = Form(""),
    description: str = Form(""),
    category: str = Form(""),
    tags: str = Form(""),
    tenant_id: str = Form(None),
    current_admin: dict = Depends(get_current_admin)
):
    """Upload a new brochure file."""
    from backend.services.brochure_service import extract_file_metadata
    from backend.services.audit_context import set_audit_actor
    
    # Ensure we have admin permissions
    if not has_permission(current_admin, "upload_files"):
        raise HTTPException(status_code=403, detail="You do not have permission to upload brochures")
    
    if module not in ["catalogue", "new_arrival", "product_brochure", "service_brochure", 
                     "company_profile", "technical_brochure", "pricing", "customer_case_study",
                     "industry_brochure", "general"]:
        return {"ok": False, "error": f"Invalid module. Must be one of: {BROCHURE_MODULES}"}
    
    try:
        set_audit_actor(current_admin)
    except Exception:
        # deliberate: audit attribution is best-effort — the request
        # itself must not fail because the actor could not be stamped.
        logger.debug("AUDIT_ACTOR_SET_SKIPPED | route continues without actor", exc_info=True)
    
    # Read file content
    content = await file.read()
    filename = file.filename or "brochure"
    ext = os.path.splitext(filename)[1].lower()
    
    # Validate file type
    if ext not in SUPPORTED:
        return {"ok": False, "error": f"Unsupported file type: {ext}. Supported: {SUPPORTED}"}
    
    # Save the file
    try:
        # Create upload directory if it doesn't exist
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        
        # Generate unique filename
        import hashlib
        import time
        timestamp = int(time.time())
        file_hash = hashlib.md5(content[:1024]).hexdigest()[:8]
        unique_filename = f"{timestamp}_{file_hash}_{filename}"
        filepath = os.path.join(UPLOAD_DIR, unique_filename)
        
        with open(filepath, "wb") as f:
            f.write(content)
        
        # Extract metadata
        if not name:
            name = filename
        metadata = extract_file_metadata(filename)
        if description:
            metadata['description'] = description
        if category:
            metadata['category'] = category
        if tags:
            metadata['tags'] = [tag.strip() for tag in tags.split(",") if tag.strip()]
        
        # Save to database
        save_admin_file(
            name=name,
            ext=ext.lstrip("."),
            module=module,
            size=len(content),
            file_path=filepath,
            url=None,  # No direct URL, will use file path
            tenant_id=tenant_id,
            actor=current_admin
        )
        
        # Record audit event
        _record_audit(
            action="brochure_upload",
            actor=current_admin,
            resource_type="brochure",
            resource_id=filename,
            details={
                "filename": filename,
                "module": module,
                "size": len(content),
                "metadata": metadata,
            },
        )
        
        return {
            "ok": True,
            "message": "Brochure uploaded successfully",
            "filename": filename,
            "module": module,
            "path": filepath,
            "metadata": metadata
        }
        
    except Exception as e:
        logger.error(f"Failed to upload brochure: {e}")
        return {"ok": False, "error": str(e)}

@router.post("/brochures/extract-metadata", dependencies=[Depends(get_current_admin)])
async def extract_brochure_metadata(
    file: UploadFile = File(...),
    current_admin: dict = Depends(get_current_admin)
):
    """Extract metadata from a brochure file for preview."""
    from backend.services.brochure_service import extract_file_metadata
    
    if not has_permission(current_admin, "upload_files"):
        raise HTTPException(status_code=403, detail="You do not have permission to extract metadata")
    
    try:
        # For now, we only extract from filename
        # Could be extended to parse PDF/DOCX content
        filename = file.filename or "brochure"
        metadata = extract_file_metadata(filename)
        
        return {
            "ok": True,
            "filename": filename,
            "metadata": metadata
        }
    except Exception as e:
        logger.error(f"Failed to extract metadata: {e}")
        return {"ok": False, "error": str(e)}

@router.post('/brochures/relevant', dependencies=[Depends(get_current_admin)])
async def find_relevant_brochures(
    query: str = Query(""),
    tenant_id: str = Query(None),
    module: str = Query(None)
):
    """Find brochures relevant to a specific query."""
    from backend.services.brochure_service import BrochureService, categorize_query
    
    service = BrochureService()
    
    if module:
        # Get by specific module
        brochure = service.get_brochure_by_module(module, tenant_id)
        relevant_brochures = [brochure] if brochure else []
    elif query:
        # Categorize query and get relevant brochures
        category = categorize_query(query)
        relevant_brochures = service.get_brochures_by_category(category, tenant_id)
        if not relevant_brochures:
            # Fallback to general search
            relevant_brochures = service.get_all_brochures(tenant_id)
    else:
        # Return all brochures
        relevant_brochures = service.get_all_brochures(tenant_id)
    
    result = []
    for brochure in relevant_brochures:
        result.append({
            "id": brochure.file_id,
            "tenant_id": brochure.tenant_id,
            "module": brochure.module,
            "name": brochure.name,
            "filename": brochure.filename,
            "url": brochure.url,
            "keywords": brochure.keywords,
            "metadata": brochure.metadata,
        })
    
    return {
        "ok": True, 
        "query": query,
        "category": module or (categorize_query(query) if query else "unknown"),
        "brochures": result,
        "count": len(result)
    }

# Available brochure modules for the frontend
BROCHURE_MODULES = [
    "catalogue", "new_arrival", "product_brochure", "service_brochure",
    "company_profile", "technical_brochure", "pricing", "customer_case_study",
    "industry_brochure", "general"
]
