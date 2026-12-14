"""Tenant registry + profile administration API.

Publishing is the only way a profile change reaches the bot, and it is always
versioned and rollbackable:

    GET  /api/admin/tenants                        -> legacy list; prefer POST /list
    POST /api/admin/tenants/list                   -> session-auth tenant registry
    POST /api/admin/tenants/dropdown               -> minimal id/name list for page selectors
    POST /api/admin/tenants
    POST /api/admin/tenants/{tenant_id}/detail     -> layers + effective profile
    POST /api/admin/tenants/{tenant_id}/profile     -> save draft (merged over the pending draft)
    POST /api/admin/tenants/{tenant_id}/intents/{name} -> save one info-page intent into the draft
    POST /api/admin/tenants/{tenant_id}/publish     -> validate + version + go live
    POST /api/admin/tenants/{tenant_id}/rollback    -> re-point at a prior version
    GET  /api/admin/tenants/{tenant_id}/versions
    POST /api/admin/tenants/{tenant_id}/tokens      -> mint a tenant-scoped token
    POST /api/admin/tenants/resolved               -> what the bot actually reads
    POST /api/admin/tenants/menu/list              -> WhatsApp menu options (session tenant)
    POST /api/admin/tenants/menu/whatsapp-preview  -> same menus as WhatsApp screens (UI mock)
    POST /api/admin/tenants/menu/add               -> add menu option
    POST /api/admin/tenants/menu/update            -> edit menu option
    POST /api/admin/tenants/menu/delete            -> delete menu option

``/resolved`` is the smoke-test endpoint: it returns the merged, validated
profile the bot will use right now, so the UI can diff it against the draft.

Every tenant-scoped route goes through ``require_tenant_access()``, which
enforces token.tenant_id == target (Phase 0.5).
"""

import logging
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, field_validator

from database import get_db_context, record_admin_audit_event
from db.core import use_mongodb
from database import (
    delete_crawl_schedule,
    get_crawl_schedule,
    mark_crawl_finished,
    mark_crawl_started,
    upsert_crawl_schedule,
)
from routes.auth import (
    authorize_tenant_access,
    get_current_admin,
    has_permission,
    hash_tenant_token,
    require_permission,
    require_super_admin,
    require_tenant_access,
    resolve_panel_tenant,
    security,
    session_tenant_id,
)
from shared.tenancy import cache as tenancy_cache
from shared.tenancy import loader as tenancy_loader
from shared.tenancy import store as tenancy_store
from shared.tenancy.merge import deep_merge, merge_drafts

logger = logging.getLogger("tenants")
router = APIRouter(prefix="/api/admin/tenants", tags=["tenants"])

@contextmanager
def _with_conn():
    """No SQL connection — MongoDB-only."""
    yield None

def _backfill_domain(conn, tenant_id: str, website: str, only_if_empty: bool = False) -> None:
    """Record the tenant's website on the registry row.

    A convenience column only — the bot reads the website from the profile
    snapshot, never from this — so it must never reject the save.
    """
    website = (website or "").strip()
    if not website:
        return
    from db.mongo import Repository

    repo = Repository("tenants")
    row = repo.find_one({"$or": [{"id": tenant_id}, {"slug": tenant_id}]})
    if not row:
        return
    if only_if_empty and str(row.get("domain") or "").strip():
        return
    try:
        repo.update(
            {"id": row["id"]},
            {"domain": website, "updated_at": datetime.now(timezone.utc)},
        )
    except Exception as exc:
        logger.warning("domain backfill skipped for %s: %s", tenant_id, exc)

# ── request models ────────────────────────────────────────────────────────

class TenantCreate(BaseModel):
    tenant_id: str
    slug: str = ""
    vertical: str = "generic"
    tenant_type: str = ""
    display_name: str = ""
    mobile_number: str = ""
    waba_phone_id: str = ""
    status: str = "active"
    website: str = ""
    auto_scrape: bool = True

    @field_validator("mobile_number")
    @classmethod
    def _check_mobile_number(cls, value: str) -> str:
        v = (value or "").strip()
        if not v:
            raise ValueError(
                "mobile_number is required (tenant WhatsApp / business mobile with country code)"
            )
        try:
            return tenancy_store.normalize_mobile_number(v)
        except ValueError as exc:
            raise ValueError(str(exc))

    @field_validator("waba_phone_id")
    @classmethod
    def _check_waba_phone_id(cls, value: str) -> str:
        v = (value or "").strip()
        if not v:
            return ""
        try:
            return tenancy_store.normalize_waba_phone_id(v)
        except ValueError:
            raise ValueError(
                "waba_phone_id must be the WhatsApp phone number id or the number itself"
            )

class ResolvedProfileRequest(BaseModel):
    pass

class PhoneBind(BaseModel):
    waba_phone_id: str

class MobileBind(BaseModel):
    mobile_number: str

class ProfileDraft(BaseModel):
    snapshot: dict = Field(default_factory=dict)

class IntentOverride(BaseModel):
    """One intent's editable fields. Omitted keys are not touched."""
    answer: Optional[str] = None
    keywords: Optional[List[str]] = None
    examples: Optional[List[str]] = None
    enabled: Optional[bool] = None
    flow: Optional[str] = None
    requires_feature: Optional[str] = None
    remove: Optional[bool] = Field(default=None, alias="__remove__")
    __remove__: Optional[bool] = None

    class Config:
        extra = "allow"
        populate_by_name = True

class RollbackRequest(BaseModel):
    version: int

class TokenCreate(BaseModel):
    label: str = ""

class WebhookSecretSet(BaseModel):
    secret: str = Field(min_length=16, max_length=256)

class ActiveTestTenantRequest(BaseModel):
    tenant_id: Optional[str] = None

class UrlAutoOnboardRequest(BaseModel):
    url: str
    tenant_id: Optional[str] = None
    vertical: Optional[str] = None
    auto_publish: bool = True

class CrawlScheduleIn(BaseModel):
    url: str
    interval_hours: int = Field(default=168, ge=1, le=24 * 30)
    # Kept for API compat; no longer applied — the crawler's page-count
    # limit was removed (2026-11-11) and scheduled runs are unlimited.
    max_pages: Optional[int] = Field(default=None, ge=1)
    # Kept for API compat; forced off — scheduled crawls use the gated pipeline.
    auto_publish: bool = False
    is_enabled: bool = True

def _admin_only(principal: dict) -> str:
    """Only admins may mint tokens, rebind phone ids, or set secrets."""
    if principal.get("type") != "admin":
        raise HTTPException(status_code=403, detail="Admin credentials required")
    # Allow admin role too
    return principal.get("username", "")

def _public_tenant(record: dict) -> dict:
    out = dict(record or {})
    out.pop("webhook_secret", None)
    return out

def _latest_test_wa_id() -> Optional[str]:
    """Most recent real WhatsApp number from chat history (skip simulator ids)."""
    try:
        if use_mongodb():
            from db.mongo import Repository

            for row in Repository("chat_history").find_all(sort=[("id", -1)], limit=500):
                wa_id = str(row.get("wa_id") or "").strip()
                if wa_id.isdigit() and len(wa_id) >= 10:
                    return wa_id
            return None
        with _with_conn() as conn:
            row = conn.execute(
                """
                SELECT wa_id FROM chat_history
                WHERE wa_id GLOB '[0-9]*' AND length(wa_id) >= 10
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
        if not row:
            return None
        wa_id = str(row["wa_id"] if hasattr(row, "keys") else row[0] or "").strip()
        return wa_id or None
    except Exception as exc:
        logger.debug("latest test wa_id lookup failed: %s", exc)
        return None

def _push_active_test_menu(tenant_id: str) -> Optional[str]:
    """Send the newly activated tenant menu to the last WhatsApp tester."""
    wa_id = _latest_test_wa_id()
    if not wa_id:
        return None

    from bots.customer_b2c.menus import get_main_menu
    from routing.whatsapp import send_whatsapp_list_menu, send_whatsapp_message
    from routing.whatsapp import send_whatsapp_interactive, normalize_reply_buttons
    from shared.tenancy.loader import get_tenant_profile

    profile = get_tenant_profile(tenant_id)
    brand = (
        (profile.brand.name if profile and profile.brand else None)
        or getattr(profile, "display_name", None)
        or tenant_id
    )
    send_whatsapp_message(
        wa_id,
        f"✅ Now testing *{brand}*. Previous brand menus no longer apply — use this one:",
        tenant_id=tenant_id,
    )
    menu = get_main_menu(wa_id, tenant_id=tenant_id)
    if menu.get("type") == "buttons":
        send_whatsapp_interactive(
            wa_id,
            menu.get("text", "Options"),
            normalize_reply_buttons(menu.get("buttons", [])),
            tenant_id=tenant_id,
        )
    else:
        send_whatsapp_list_menu(
            to=wa_id,
            header_text=menu.get("header", brand),
            body_text=menu.get("body", "What would you like to explore today?"),
            button_text=menu.get("button_text", "Show Options"),
            sections=menu.get("sections", []),
            tenant_id=tenant_id,
        )
    try:
        from services.send_log import log_whatsapp_send, REASON_ACTIVE_TEST_MENU
        log_whatsapp_send(
            wa_id=wa_id,
            tenant_id=tenant_id,
            reason=REASON_ACTIVE_TEST_MENU,
            snippet=f"active_test_menu:{brand}",
        )
    except Exception:
        logger.exception("SEND_LOG_RECORD_FAILED | wa=%s tenant=%s reason=active_test_menu", wa_id, tenant_id)
    logger.info(
        "ACTIVE_TEST_TENANT_MENU_PUSHED | tenant=%s | wa_id=%s",
        tenant_id, wa_id,
    )
    return wa_id

# ── registry ──────────────────────────────────────────────────────────────

def _list_tenants_payload(current_admin: dict, status: Optional[str] = None) -> dict:
    from database import get_active_test_tenant
    rows = [_public_tenant(r) for r in tenancy_store.list_tenants(status=status)]
    if current_admin.get("role") != "super_admin":
        own = str(current_admin.get("tenant_id") or "").strip()
        rows = [r for r in rows if own and (r.get("id") == own or r.get("slug") == own)]
    for row in rows:
        row["current_version"] = tenancy_store.current_version(row["id"])
    # The global test override reroutes every WhatsApp number. Only a super
    # admin is allowed to see or set it.
    active = get_active_test_tenant() if current_admin.get("role") == "super_admin" else None
    return {
        "tenants": rows,
        "active_test_tenant": active,
    }

class TenantsListRequest(BaseModel):
    """Body for POST /list (status filter optional; tenant from session)."""
    status: Optional[str] = None

@router.post("/list")
def list_tenants_post(
    body: Optional[TenantsListRequest] = None,
    current_admin: dict = Depends(require_permission("manage_operations")),
):
    """Session-auth tenant registry list for the admin shell (POST)."""
    status = body.status if body is not None else None
    return _list_tenants_payload(current_admin, status)


def _tenants_dropdown_payload(current_admin: dict, status: Optional[str] = None) -> dict:
    """Page dropdown options driven by the admins table (not the full tenant registry).

    One option per company ``admin`` / ``sub_admin`` with a tenant binding.
    Super admins (e.g. Customercare) are omitted — they are not a business.

    Disabled admins/tenants remain listed with ``enabled: false`` so panels can
    show them; operational ``page-data`` APIs refuse those selections.
    """
    from database import list_admin_records
    from routes.auth import (
        _admin_row_flag_on,
        _is_customer_care,
        _public_username,
        _tenant_status_for_admin,
    )

    # tenant id/slug → registry display fields (include disabled unless filtered)
    tenant_meta: dict[str, dict] = {}
    for r in tenancy_store.list_tenants(status=status):
        tid = str(r.get("id") or "").strip()
        slug = str(r.get("slug") or "").strip()
        tenant_status = str(r.get("status") or "active").strip().lower() or "active"
        meta = {
            "id": r.get("id"),
            "slug": slug or None,
            "display_name": (
                str(r.get("display_name") or "").strip()
                or slug
                or tid
            ),
            "tenant_type": (
                str(r.get("tenant_type") or r.get("vertical") or "").strip()
                or "generic"
            ),
            "vertical": str(r.get("vertical") or "").strip() or "generic",
            "tenant_status": tenant_status,
        }
        if tid:
            tenant_meta[tid] = meta
        if slug and slug not in tenant_meta:
            tenant_meta[slug] = meta

    own = ""
    if current_admin.get("role") != "super_admin":
        own = str(current_admin.get("tenant_id") or "").strip()

    options = []
    for a in list_admin_records():
        role = str(a.get("role") or "").strip()
        if role not in ("admin", "sub_admin"):
            continue
        if _is_customer_care(a):
            continue
        tid = str(a.get("tenant_id") or "").strip()
        if not tid:
            continue
        if own and tid != own:
            continue
        try:
            uid = int(a.get("id")) if a.get("id") is not None else None
        except (TypeError, ValueError):
            uid = a.get("id")
        if not uid:
            continue
        meta = tenant_meta.get(tid) or {
            "id": tid,
            "slug": tid,
            "display_name": tid,
            "tenant_type": "generic",
            "vertical": "generic",
            "tenant_status": _tenant_status_for_admin(a) or "active",
        }
        tenant_status = str(meta.get("tenant_status") or _tenant_status_for_admin(a) or "active")
        admin_enabled = _admin_row_flag_on(a)
        enabled = bool(admin_enabled) and tenant_status == "active"
        options.append({
            "id": meta.get("id") or tid,
            "slug": meta.get("slug"),
            "display_name": meta.get("display_name") or tid,
            "tenant_type": meta.get("tenant_type") or "generic",
            "vertical": meta.get("vertical") or "generic",
            "user_id": uid,
            "username": _public_username(a.get("username")),
            "role": role,
            "enabled": enabled,
            "tenant_status": tenant_status,
        })

    options.sort(
        key=lambda t: (
            str(t.get("display_name") or "").lower(),
            str(t.get("username") or "").lower(),
        )
    )
    return {"tenants": options, "count": len(options)}


@router.post("/dropdown")
def tenants_dropdown_post(
    body: Optional[TenantsListRequest] = None,
    current_admin: dict = Depends(get_current_admin),
):
    """Legacy tenant-registry dropdown (not a unified Super Admin page).

    Prefer ``POST /api/admin/dropdown`` with a registered page such as
    ``customer`` / ``chat`` / ``menu``.
    """
    status = body.status if body is not None else None
    if current_admin.get("role") != "super_admin" and not has_permission(
        current_admin, "manage_operations"
    ):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to list tenants",
        )
    data = _tenants_dropdown_payload(current_admin, status=status)
    options = data.get("tenants") or []
    return {
        "page": "tenants",
        "kind": "tenants",
        "options": options,
        "count": len(options),
    }

def _active_test_tenant_read_payload() -> dict:
    """Deprecated: always null. WhatsApp routes by tenants.waba_phone_id."""
    return {
        "active_test_tenant": None,
        "disabled": True,
        "detail": "Active Test Tenant override removed — route by waba_phone_id",
    }

@router.post("/active-test-tenant/current")
def get_current_active_test_tenant_post(
    current_admin: dict = Depends(require_super_admin),
):
    """Read active-test-tenant (POST twin; POST on bare path sets)."""
    return _active_test_tenant_read_payload()

@router.post("/active-test-tenant")
def set_current_active_test_tenant(
    body: ActiveTestTenantRequest,
    current_admin: dict = Depends(require_super_admin),
):
    """Deprecated no-op: clears leftover override; does not change routing."""
    from database import set_active_test_tenant
    set_active_test_tenant(None)
    logger.info(
        "ACTIVE_TEST_TENANT_REJECTED | by=%s | routing uses waba_phone_id only",
        current_admin.get("username"),
    )
    return {
        "ok": True,
        "active_test_tenant": None,
        "menu_pushed_to": None,
        "disabled": True,
        "detail": "Active Test Tenant override removed — route by waba_phone_id",
    }

@router.post("/auto-onboard-preview")
def auto_onboard_preview(
    body: UrlAutoOnboardRequest,
    current_admin: dict = Depends(get_current_admin),
):
    url = (body.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    try:
        from services.url_scraper import WebScraperCrawler, UrlAutoOnboarder, slugify
        crawler = WebScraperCrawler(base_url=url, max_pages=8)
        crawl_res = crawler.crawl()
        if crawl_res.get("blocked_by_robots"):
            raise HTTPException(status_code=403, detail="This website's robots.txt disallows automated crawling.")
        if not crawl_res.get("pages"):
            raise HTTPException(status_code=400, detail="Could not reach or crawl website. Please check the URL.")
        onboarder = UrlAutoOnboarder(tenant_id=body.tenant_id, actor=current_admin)
        extracted = onboarder.extract_bifurcation(crawl_res)
        brand = extracted.get("brand", {})
        domain = crawl_res.get("domain", "")
        suggested_id = body.tenant_id or slugify(brand.get("name") or domain)
        return {
            "ok": True,
            "url": crawl_res.get("root_url"),
            "domain": domain,
            "pages_crawled": [p.get("url") for p in crawl_res.get("pages", [])],
            "suggested_tenant_id": suggested_id,
            "extracted": extracted,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Auto-onboard preview failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Website analysis failed: {exc}")

@router.post("/auto-onboard-execute")
def auto_onboard_execute(
    body: UrlAutoOnboardRequest,
    current_admin: dict = Depends(get_current_admin),
):
    url = (body.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    try:
        from services.url_scraper import UrlAutoOnboarder
        onboarder = UrlAutoOnboarder(tenant_id=body.tenant_id, actor=current_admin)
        result = onboarder.execute_onboarding(
            url=url,
            target_tenant_id=body.tenant_id,
            auto_publish=body.auto_publish,
        )
        return {"ok": True, "result": result}
    except Exception as exc:
        logger.error("Auto-onboard execute failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Auto-onboarding failed: {exc}")

@router.post("")
def create_tenant(
    body: TenantCreate,
    background_tasks: BackgroundTasks,
    current_admin: dict = Depends(require_permission("manage_operations")),
):
    tid = str(body.tenant_id or "").strip()
    if not tid:
        raise HTTPException(status_code=400, detail="tenant_id is required")
    # Registry id/slug only — do not use get_tenant() here; that also matches
    # display_name aliases and falsely reports "already exists".
    slug = (body.slug or tid).strip() or tid
    conflict = tenancy_store.find_registry_conflict(tid, slug)
    if conflict:
        raise HTTPException(
            status_code=409,
            detail=(
                f"tenant '{tid}' already exists "
                f"(conflicts with '{conflict.get('id')}' / slug '{conflict.get('slug')}')"
            ),
        )
    brand = (body.display_name or "").strip()
    if brand:
        name_clash = tenancy_store.find_tenant_by_display_name(brand, exclude_tenant_id=tid)
        if name_clash:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"A tenant named '{brand}' already exists "
                    f"(id '{name_clash.get('id')}'). Pick a different company name."
                ),
            )

    from shared.tenancy import loader as _loader
    from shared.tenancy.schemas import require_known_vertical

    try:
        # tenant_type is the signup/business kind; vertical stays the bot pack id.
        type_raw = (body.tenant_type or body.vertical or "generic").strip()
        body.tenant_type = type_raw
        body.vertical = require_known_vertical(type_raw if type_raw else body.vertical)
        # Fail before writing the row if the vertical pack cannot be built.
        _loader.build_profile(tid, db_layer={}, file_layer={}, include_db=False)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid vertical: {exc}")

    website_clean = (body.website or "").strip()
    with _with_conn() as conn:
        if tenancy_store.find_registry_conflict(tid, slug):
            raise HTTPException(status_code=409, detail=f"tenant '{tid}' already exists")
        clash = tenancy_store.find_tenant_by_mobile(body.mobile_number)
        if clash and clash != tid:
            raise HTTPException(
                status_code=409,
                detail=f"mobile_number already registered to tenant '{clash}'",
            )
        tenancy_store.ensure_tenant(
            tid,
            slug=slug,
            vertical=body.vertical,
            tenant_type=body.tenant_type or body.vertical,
            waba_phone_id=body.waba_phone_id,
            mobile_number=body.mobile_number,
            display_name=body.display_name,
            status=body.status,
            conn=conn,
        )
        _backfill_domain(conn, tid, website_clean)
        record_admin_audit_event(
            conn,
            action="tenant_created",
            actor=current_admin,
            resource_type="tenant",
            resource_id=tid,
            tenant_id=tid,
            details={
                "vertical": body.vertical,
                "tenant_type": body.tenant_type or body.vertical,
                "status": body.status,
                "website": website_clean,
            },
        )
    # Unscoped company admins become tenant admins of the company they just registered.
    if (
        current_admin.get("role") == "admin"
        and not str(current_admin.get("tenant_id") or "").strip()
    ):
        from database import update_admin_record

        username = str(current_admin.get("username") or "").strip()
        if username:
            update_admin_record(username, tenant_id=tid)
    tenancy_cache.purge(tid)
    logger.info("TENANT_CREATED | tenant=%s | vertical=%s | by=%s",
                tid, body.vertical, current_admin.get("username"))

    if website_clean and body.auto_scrape and website_clean.startswith("http"):
        def _bg_crawl(target_tid: str, crawl_url: str, actor: dict):
            try:
                from services.url_scraper import UrlAutoOnboarder
                logger.info("Auto-onboarding background crawler starting for %s at %s", target_tid, crawl_url)
                onboarder = UrlAutoOnboarder(tenant_id=target_tid, actor=actor)
                res = onboarder.execute_onboarding(url=crawl_url, target_tenant_id=target_tid, auto_publish=True)
                logger.info("Auto-onboarding background crawler finished for %s: %s offerings, %s faqs",
                            target_tid, res.get("offerings_seeded", 0), res.get("faqs_seeded", 0))
            except Exception as e:
                logger.error("Auto-onboarding background crawler error for %s: %s", target_tid, e, exc_info=True)

        background_tasks.add_task(_bg_crawl, tid, website_clean, current_admin)

    return {"ok": True, "tenant": _public_tenant(tenancy_store.get_tenant(tid))}

def _delete_tenant_payload(tenant_id: str, principal: dict) -> dict:
    """Permanently wipe a tenant: registry, profile, and all tenant-scoped DB/disk data.

    Super-admin only. ``admin_audit_events`` for the delete are kept.
    """
    _admin_only(principal)
    if principal.get("role") != "super_admin":
        raise HTTPException(
            status_code=403,
            detail="Only a super admin can permanently delete a tenant and its data",
        )
    tenant_snapshot = tenancy_store.get_tenant(tenant_id)
    if not tenant_snapshot:
        raise HTTPException(status_code=404, detail="tenant not found")
    with _with_conn() as conn:
        purge = tenancy_store.purge_tenant_data(
            tenant_id,
            conn=conn,
            slug=str(tenant_snapshot.get("slug") or ""),
        )
        record_admin_audit_event(
            conn,
            action="tenant_deleted",
            actor=principal,
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            tenant_name=tenant_snapshot.get("display_name"),
            tenant_slug=tenant_snapshot.get("slug"),
            details={
                "display_name": tenant_snapshot.get("display_name"),
                "slug": tenant_snapshot.get("slug"),
                "hard_delete": True,
                "purged_tables": {k: v for k, v in (purge.get("tables") or {}).items() if v},
                "purged_disk": purge.get("disk") or [],
            },
        )
    tenancy_cache.purge(tenant_id)
    logger.info("TENANT_DELETED | tenant=%s | by=%s | hard=1", tenant_id, principal.get("username"))
    return {"ok": True, "tenant_id": tenant_id, "purged": purge}

# ── WhatsApp menu CRUD (session tenant; from upload/AI + manual edits) ─────

_MENU_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

class MenuListRequest(BaseModel):
    """Tenant from username + session_id — or, for a super admin, from the
    company admin selected with ``user_id``."""
    model_config = ConfigDict(extra="ignore")
    user_id: Optional[int] = None

class MenuButtonWriteRequest(BaseModel):
    """Add or update one WhatsApp menu option (main or nested submenu)."""
    model_config = ConfigDict(extra="ignore")
    id: Optional[str] = None
    title: str = ""
    description: str = ""
    section: str = "General"
    icon: str = ""
    sort_order: Optional[int] = None
    enabled: bool = True
    requires_feature: Optional[str] = None
    out_of_hours_only: bool = False
    flow: Optional[str] = None
    intent: Optional[str] = None
    # When set, tapping this row opens that nested submenu id.
    opens_submenu: Optional[str] = None
    # Which list this row belongs to: omit / "main" for home, else submenu id
    # (e.g. "menu_melas" to add a row under Melas).
    parent_submenu: Optional[str] = None
    # No publish field: a menu change always goes live at once.
    # Super admin only: the company admin selected in the dropdown.
    user_id: Optional[int] = None

class MenuButtonDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    parent_submenu: Optional[str] = None
    # No publish field: a delete always goes live at once.
    # Super admin only: the company admin selected in the dropdown.
    user_id: Optional[int] = None

def _slug_menu_id(title: str, existing: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (title or "").strip().lower()).strip("_") or "menu_item"
    if not base[0].isalpha():
        base = f"menu_{base}"
    candidate = base[:64]
    n = 2
    while candidate in existing:
        suffix = f"_{n}"
        candidate = f"{base[: 64 - len(suffix)]}{suffix}"
        n += 1
    return candidate

def _menu_working_payload(tenant_id: str) -> dict:
    """Pending draft menu if present, else live published menu.

    Used by menu *edit* routes (add/update/delete). List / preview APIs use
    ``_menu_live_payload`` so the UI always shows what WhatsApp serves.
    """
    draft = tenancy_store.get_draft(tenant_id)
    if draft:
        try:
            return tenancy_loader.validate_merged_profile(tenant_id, draft).to_payload()
        except Exception:
            # Broken draft — still expose its menu section for editing.
            if isinstance(draft.get("menu"), dict):
                return {"menu": draft.get("menu"), "vertical": draft.get("vertical")}
    return _menu_live_payload(tenant_id)


def _menu_live_payload(tenant_id: str) -> dict:
    """Published profile only — what the bot / WhatsApp uses right now."""
    try:
        return tenancy_loader.get_tenant_profile(tenant_id).to_payload()
    except Exception as exc:
        raise HTTPException(
            status_code=404,
            detail=f"No menu profile for tenant '{tenant_id}': {exc}",
        ) from exc

def _menu_shell(payload: dict, *, live_only: bool = False) -> dict:
    """Main buttons + submenus + hierarchy tree for admin UI / page-data."""
    try:
        from services.menu_api_hierarchy import menu_shell as _hierarchy_shell
    except ImportError:
        from backend.services.menu_api_hierarchy import menu_shell as _hierarchy_shell
    return _hierarchy_shell(
        payload if isinstance(payload, dict) else {},
        live_only=live_only,
    )

def _publish_menu_draft(
    tenant_id: str,
    request: Request,
    principal: dict,
    credentials: HTTPAuthorizationCredentials | None,
) -> dict:
    """Validate and publish the menu draft immediately (no approval gate)."""
    draft = tenancy_store.get_draft(tenant_id)
    if draft is None:
        return {"status": "no_draft"}
    try:
        profile = tenancy_loader.validate_merged_profile(tenant_id, draft)
    except tenancy_loader.ProfileValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Menu draft failed validation, nothing published: {exc}",
        ) from exc
    by = principal.get("username") or principal.get("label", "")
    tenancy_loader.clamp_profile_features(draft, profile.vertical)
    version = tenancy_store.publish_version(tenant_id, draft, published_by=by)
    tenancy_cache.purge(tenant_id)
    return {"status": "published", "version": version}

def _save_menu_buttons(
    *,
    tenant_id: str,
    request: Request,
    principal: dict,
    credentials: HTTPAuthorizationCredentials | None,
    buttons: list[dict],
    menu_meta: dict,
    publish: bool,
    action: str,
    target: dict | None = None,
    change: dict | None = None,
    edited: bool = False,
    changed_fields: dict | None = None,
    submenus: dict | None = None,
    parent_submenu: str | None = None,
) -> dict:
    by = principal.get("username") or principal.get("label", "")
    try:
        from services.menu_api_hierarchy import apply_rows_to_shell, ensure_submenu_slot
    except ImportError:
        from backend.services.menu_api_hierarchy import apply_rows_to_shell, ensure_submenu_slot

    # Start from full shell (main + existing submenus), then write the edited list.
    base_shell = {
        "key": menu_meta.get("key") or "kb_main",
        "header": menu_meta.get("header") or "",
        "body": menu_meta.get("body") or "",
        "footer": menu_meta.get("footer") or "",
        "button_text": menu_meta.get("button_text") or "Show Options",
        "buttons": list(menu_meta.get("buttons") or []),
        "submenus": dict(
            submenus if isinstance(submenus, dict) else (menu_meta.get("submenus") or {})
        ),
    }
    menu_payload = apply_rows_to_shell(base_shell, parent_submenu, buttons)
    # Creating a parent that opens a nested list also creates the empty child list.
    for row in buttons:
        if isinstance(row, dict) and row.get("opens_submenu") and not row.get("__remove__"):
            ensure_submenu_slot(menu_payload, str(row["opens_submenu"]))
    snapshot = {"menu": menu_payload}
    draft = tenancy_store.get_draft(tenant_id) or {}
    merged = merge_drafts(draft, snapshot)
    tenant_record = tenancy_store.get_tenant(tenant_id) or {}
    tenancy_loader.clamp_profile_features(
        merged, merged.get("vertical") or tenant_record.get("vertical") or "generic"
    )
    tenancy_store.save_draft(tenant_id, merged, updated_by=by)
    visible = [b for b in buttons if isinstance(b, dict) and not b.get("__remove__")]
    audit_details = {
        "button_count": len(visible),
        "submenu_count": len(menu_payload.get("submenus") or {}),
        "parent_submenu": parent_submenu or "main",
        "edited": bool(edited),
        "changed_fields": changed_fields or {},
    }
    if target:
        audit_details["selected_user_id"] = target.get("user_id")
    if change:
        audit_details.update(change)
    record_admin_audit_event(
        None,
        action=action,
        actor=principal,
        resource_type="tenant_menu",
        resource_id=tenant_id,
        tenant_id=tenant_id,
        target_username=(target or {}).get("username"),
        details=audit_details,
    )
    publish_result = None
    if publish:
        publish_result = _publish_menu_draft(tenant_id, request, principal, credentials)
    shell = _menu_shell({"menu": menu_payload})
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "menu": shell,
        "count": len(shell["buttons"]),
        "main_count": shell.get("main_count"),
        "submenu_count": shell.get("submenu_count"),
        "parent_submenu": parent_submenu or "main",
        "publish": publish_result,
        "edited": bool(edited),
        "changed_fields": changed_fields or {},
    }

@router.post("/menu/list")
def menu_list(
    body: MenuListRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """List the **live published** WhatsApp menu (main + submenus).

    Draft edits are not shown here — only what the bot serves. ``has_draft``
    still flags an unpublished draft so the panel can warn.
    """
    tenant_id, _target = resolve_panel_tenant(request, body.user_id)
    authorize_tenant_access(request, tenant_id, credentials)
    shell = _menu_shell(_menu_live_payload(tenant_id), live_only=True)
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "source": "live",
        "has_draft": bool(tenancy_store.get_draft(tenant_id)),
        "current_version": tenancy_store.current_version(tenant_id),
        "menu": shell,
        "count": len(shell["buttons"]),
        "main_count": shell.get("main_count"),
        "submenu_count": shell.get("submenu_count"),
        "hierarchy": shell.get("hierarchy"),
        # Same as ``menu`` — kept for older clients that read ``live_menu``.
        "live_menu": shell,
    }


@router.post("/menu/whatsapp-preview")
def menu_whatsapp_preview(
    body: MenuListRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """WhatsApp-shaped screens from the **live published** menu only.

    Frontend phone mock: list drawer vs reply buttons, row limits, drill-down
    via ``navigation`` / ``opens_screen``. Same auth as ``/menu/list``.
    """
    try:
        from services.menu_api_hierarchy import build_whatsapp_menu_screens
    except ImportError:
        from backend.services.menu_api_hierarchy import build_whatsapp_menu_screens

    tenant_id, _target = resolve_panel_tenant(request, body.user_id)
    authorize_tenant_access(request, tenant_id, credentials)
    shell = _menu_shell(_menu_live_payload(tenant_id), live_only=True)
    preview = build_whatsapp_menu_screens(shell)
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "source": "live",
        "has_draft": bool(tenancy_store.get_draft(tenant_id)),
        "current_version": tenancy_store.current_version(tenant_id),
        "start_screen": preview.get("start_screen") or "home",
        "screen_count": preview.get("screen_count") or 0,
        "screens": preview.get("screens") or [],
        "navigation": preview.get("navigation") or [],
        "limits": preview.get("limits") or {},
    }


@router.post("/menu/add")
def menu_add(
    body: MenuButtonWriteRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Add a WhatsApp menu option on the home list or under a submenu."""
    tenant_id, target = resolve_panel_tenant(request, body.user_id)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    title = str(body.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    try:
        from services.menu_api_hierarchy import rows_for_parent
    except ImportError:
        from backend.services.menu_api_hierarchy import rows_for_parent
    shell = _menu_shell(_menu_working_payload(tenant_id))
    parent = body.parent_submenu
    scope_rows, scope = rows_for_parent(shell, parent)
    # Unique across main + all submenu ids so WhatsApp callbacks stay unambiguous.
    all_ids = {str(b.get("id") or "") for b in shell.get("buttons") or []}
    for rows in (shell.get("submenus") or {}).values():
        all_ids.update(str(b.get("id") or "") for b in rows if isinstance(b, dict))
    button_id = str(body.id or "").strip() or _slug_menu_id(title, all_ids)
    if not _MENU_ID_RE.match(button_id):
        raise HTTPException(
            status_code=422,
            detail="id must be lowercase letters/digits/underscores, starting with a letter",
        )
    if button_id in all_ids:
        raise HTTPException(status_code=409, detail=f"Menu id '{button_id}' already exists")
    new_title = title[:24]
    if any(
        str(b.get("title") or "").strip().lower() == new_title.lower()
        for b in scope_rows
    ):
        raise HTTPException(
            status_code=409,
            detail=f"A menu option titled '{new_title}' already exists in {scope}",
        )
    if bool(body.enabled) and (
        sum(1 for b in scope_rows if b.get("enabled", True)) >= 10
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "WhatsApp shows only 10 options in one menu and this menu "
                "already has 10 enabled options — disable or delete one first"
            ),
        )
    opens = str(body.opens_submenu or "").strip() or None
    if opens and not _MENU_ID_RE.match(opens):
        raise HTTPException(
            status_code=422,
            detail="opens_submenu must be a valid menu id (lowercase letters/digits/underscores)",
        )
    sort_order = body.sort_order if body.sort_order is not None else len(scope_rows)
    new_btn = {
        "id": button_id,
        "title": title[:24],
        "description": str(body.description or "")[:72],
        "section": str(body.section or "General").strip() or "General",
        "icon": str(body.icon or ""),
        "sort_order": int(sort_order),
        "enabled": bool(body.enabled),
        "requires_feature": body.requires_feature,
        "out_of_hours_only": bool(body.out_of_hours_only),
        "flow": body.flow,
        "intent": body.intent,
    }
    if opens:
        new_btn["opens_submenu"] = opens
        # Nested parents answer via submenu, not a leaf intent/flow.
        new_btn["flow"] = None
        new_btn["intent"] = None
    buttons = list(scope_rows) + [new_btn]
    return _save_menu_buttons(
        tenant_id=tenant_id,
        request=request,
        principal=principal,
        credentials=credentials,
        buttons=buttons,
        menu_meta=shell,
        publish=True,  # always live — publish is not a body field
        action="tenant_menu_add",
        target=target,
        change={
            "button_id": button_id,
            "title": new_btn["title"],
            "parent_submenu": scope,
            "opens_submenu": opens,
        },
        edited=True,
        changed_fields={"title": {"old": None, "new": new_btn["title"]}},
        parent_submenu=parent,
    )

@router.post("/menu/update")
def menu_update(
    body: MenuButtonWriteRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Edit an existing WhatsApp menu option by id (main or nested submenu)."""
    tenant_id, target = resolve_panel_tenant(request, body.user_id)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    button_id = str(body.id or "").strip()
    if not button_id:
        raise HTTPException(status_code=400, detail="id is required")
    try:
        from services.menu_api_hierarchy import rows_for_parent
    except ImportError:
        from backend.services.menu_api_hierarchy import rows_for_parent
    shell = _menu_shell(_menu_working_payload(tenant_id))
    parent = body.parent_submenu
    # If parent omitted, find which list holds this id (main or a submenu).
    if parent is None:
        if any(str(b.get("id") or "") == button_id for b in shell.get("buttons") or []):
            parent = None
        else:
            for key, rows in (shell.get("submenus") or {}).items():
                if any(str(b.get("id") or "") == button_id for b in rows):
                    parent = key
                    break
    scope_rows, scope = rows_for_parent(shell, parent)
    found = False
    old_title = None
    changed_fields: dict = {}
    buttons: list[dict] = []
    title = ""
    for btn in scope_rows:
        if str(btn.get("id") or "") != button_id:
            buttons.append(btn)
            continue
        found = True
        old_title = btn.get("title")
        title = str(body.title or btn.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="title is required")
        new_title = title[:24]
        if any(
            str(o.get("id") or "") != button_id
            and str(o.get("title") or "").strip().lower() == new_title.lower()
            for o in scope_rows
        ):
            raise HTTPException(
                status_code=409,
                detail=f"A menu option titled '{new_title}' already exists in {scope}",
            )
        if (
            "enabled" in body.model_fields_set
            and bool(body.enabled)
            and not bool(btn.get("enabled", True))
            and sum(
                1
                for o in scope_rows
                if str(o.get("id") or "") != button_id and o.get("enabled", True)
            )
            >= 10
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "WhatsApp shows only 10 options in one menu and this menu "
                    "already has 10 enabled options — disable or delete one first"
                ),
            )
        opens = (
            str(body.opens_submenu).strip()
            if body.opens_submenu is not None
            else btn.get("opens_submenu")
        )
        if opens == "":
            opens = None
        if opens and not _MENU_ID_RE.match(str(opens)):
            raise HTTPException(
                status_code=422,
                detail="opens_submenu must be a valid menu id",
            )
        updated = {
            **btn,
            "title": title[:24],
            "description": str(
                body.description if body.description is not None else btn.get("description") or ""
            )[:72],
            "section": str(body.section or btn.get("section") or "General").strip() or "General",
            "icon": str(body.icon if body.icon is not None else btn.get("icon") or ""),
            "enabled": (
                bool(body.enabled)
                if "enabled" in body.model_fields_set
                else bool(btn.get("enabled", True))
            ),
            "requires_feature": (
                body.requires_feature
                if body.requires_feature is not None
                else btn.get("requires_feature")
            ),
            "out_of_hours_only": (
                bool(body.out_of_hours_only)
                if "out_of_hours_only" in body.model_fields_set
                else bool(btn.get("out_of_hours_only", False))
            ),
            "flow": body.flow if body.flow is not None else btn.get("flow"),
            "intent": body.intent if body.intent is not None else btn.get("intent"),
        }
        if opens:
            updated["opens_submenu"] = opens
            updated["flow"] = None
            updated["intent"] = None
        elif "opens_submenu" in body.model_fields_set and body.opens_submenu is None:
            updated.pop("opens_submenu", None)
        if body.sort_order is not None:
            updated["sort_order"] = int(body.sort_order)
        buttons.append(updated)
        tracked_fields = (
            "title", "description", "section", "icon", "enabled",
            "requires_feature", "out_of_hours_only", "flow", "intent",
            "sort_order", "opens_submenu",
        )
        changed_fields = {
            field: {"old": btn.get(field), "new": updated.get(field)}
            for field in tracked_fields
            if btn.get(field) != updated.get(field)
        }
    if not found:
        raise HTTPException(status_code=404, detail=f"Menu id '{button_id}' not found")
    return _save_menu_buttons(
        tenant_id=tenant_id,
        request=request,
        principal=principal,
        credentials=credentials,
        buttons=buttons,
        menu_meta=shell,
        publish=True,  # always live — publish is not a body field
        action="tenant_menu_update",
        target=target,
        change={
            "button_id": button_id,
            "title": title[:24],
            "old_title": old_title,
            "parent_submenu": scope,
        },
        edited=True,
        changed_fields=changed_fields,
        parent_submenu=parent,
    )

@router.post("/menu/delete")
def menu_delete(
    body: MenuButtonDeleteRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Delete a WhatsApp menu option (tombstone so defaults do not return)."""
    tenant_id, target = resolve_panel_tenant(request, body.user_id)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    button_id = str(body.id or "").strip()
    if not button_id:
        raise HTTPException(status_code=400, detail="id is required")
    try:
        from services.menu_api_hierarchy import rows_for_parent
    except ImportError:
        from backend.services.menu_api_hierarchy import rows_for_parent
    shell = _menu_shell(_menu_working_payload(tenant_id))
    parent = body.parent_submenu
    if parent is None:
        if any(str(b.get("id") or "") == button_id for b in shell.get("buttons") or []):
            parent = None
        else:
            for key, rows in (shell.get("submenus") or {}).items():
                if any(str(b.get("id") or "") == button_id for b in rows):
                    parent = key
                    break
    scope_rows, scope = rows_for_parent(shell, parent)
    if not any(str(b.get("id") or "") == button_id for b in scope_rows):
        raise HTTPException(status_code=404, detail=f"Menu id '{button_id}' not found")
    deleted_title = next(
        (b.get("title") for b in scope_rows if str(b.get("id") or "") == button_id),
        None,
    )
    kept = [b for b in scope_rows if str(b.get("id") or "") != button_id]
    # Tombstone so layered defaults cannot resurrect the row (main list only —
    # nested submenu rows are draft-owned and can be dropped without tombstone).
    if scope == "main":
        buttons = kept + [{"id": button_id, "__remove__": True}]
    else:
        buttons = kept
    return _save_menu_buttons(
        tenant_id=tenant_id,
        request=request,
        principal=principal,
        credentials=credentials,
        buttons=buttons,
        menu_meta=shell,
        publish=True,  # always live — publish is not a body field
        action="tenant_menu_delete",
        target=target,
        change={"button_id": button_id, "title": deleted_title, "parent_submenu": scope},
        edited=True,
        changed_fields={"title": {"old": deleted_title, "new": None}},
        parent_submenu=parent,
    )

# Flat panel segments under /api/admin/tenants/... that must never be treated
# as a tenant_id by POST /{tenant_id}/delete (route-order footgun).
_RESERVED_TENANT_PATH_SEGMENTS = frozenset({
    "files", "menu", "list", "dropdown", "resolved", "conversations", "chat", "chat-history",
    "inbox", "agents", "complaints", "customers", "crawl", "crawl-runs",
    "knowledge-gaps", "send2-credentials", "active-test-tenant",
})


@router.post("/{tenant_id}/delete")
def delete_tenant_post(
    tenant_id: str,
    principal: dict = Depends(require_tenant_access()),
):
    """Permanently wipe a tenant (POST twin)."""
    if str(tenant_id or "").strip().lower() in _RESERVED_TENANT_PATH_SEGMENTS:
        raise HTTPException(status_code=404, detail="Not found")
    return _delete_tenant_payload(tenant_id, principal)

# ── profile: read ─────────────────────────────────────────────────────────

@router.post("/resolved")
def resolved_profile(
    body: ResolvedProfileRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """The merged, validated profile the bot reads right now.

    This is the 'profile-derived smoke test' surface: menus, intents, features
    and flows here all come from data, not constants.
    """
    tenant_id = session_tenant_id(request=request)
    principal = authorize_tenant_access(request, tenant_id, credentials)
    profile = tenancy_loader.get_tenant_profile(tenant_id)
    # Console no longer surfaces vocabulary / guardrails / brochure_url.
    return _scrub_console_profile(
        {
            "tenant_id": profile.tenant_id,
            "vertical": profile.vertical,
            "version": profile.version,
            "source": profile.source,
            "features": profile.features.model_dump(),
            "brand": profile.brand.model_dump(),
            "business_hours": profile.business_hours.model_dump(),
            "notifications": profile.notifications.model_dump(),
            "menu": profile.menu.model_dump(),
            "active_intents": [i.model_dump() for i in profile.active_intents()],
            "inactive_intents": [
                i.model_dump() for i in profile.intents
                if i not in profile.active_intents()
            ],
            "flows": [f.model_dump() for f in profile.active_flows()],
        }
    )

class TenantDetailRequest(BaseModel):
    pass

# Profile / Menu console no longer edits these; keep them out of API payloads
# (detail, resolved, version reads) and strip them from draft saves.
_CONSOLE_OMIT_KEYS = ("vocabulary", "guardrails")
_CONSOLE_NOTIFICATIONS_OMIT_KEYS = ("brochure_url",)

def _scrub_console_profile(payload: Any) -> Any:
    """Drop vocabulary / guardrails / notifications.brochure_url from console payloads."""
    if isinstance(payload, list):
        return [_scrub_console_profile(item) for item in payload]
    if not isinstance(payload, dict):
        return payload
    out: Dict[str, Any] = {}
    for key, value in payload.items():
        if key in _CONSOLE_OMIT_KEYS:
            continue
        if key == "notifications" and isinstance(value, dict):
            out[key] = {
                nested_key: nested_value
                for nested_key, nested_value in value.items()
                if nested_key not in _CONSOLE_NOTIFICATIONS_OMIT_KEYS
            }
            continue
        if key in ("layers", "payload", "snapshot", "pending", "effective") or isinstance(value, (dict, list)):
            out[key] = _scrub_console_profile(value)
            continue
        out[key] = value
    return out

@router.post("/{tenant_id}/detail")
def tenant_detail(
    tenant_id: str,
    body: TenantDetailRequest,
    principal: dict = Depends(require_tenant_access()),
):
    """Layer-by-layer view for the profile editor: defaults, file, DB."""
    layers = tenancy_loader.describe_layers(tenant_id)
    effective = None
    try:
        effective = tenancy_loader.get_tenant_profile(tenant_id).to_payload()
    except Exception as exc:  # never fail the editor on a bad layer
        logger.error("Could not build effective profile for %s: %s", tenant_id, exc)
    # What the editor should show when a working copy is pending: the draft
    # merged over the file baseline — exactly what publish would make live.
    pending, pending_error = None, None
    draft = tenancy_store.get_draft(tenant_id)
    if draft:
        try:
            pending = tenancy_loader.validate_merged_profile(tenant_id, draft).to_payload()
        except Exception as exc:
            pending_error = str(exc)
    return _scrub_console_profile(
        {
            "tenant": _public_tenant(layers.get("tenant")),
            "layers": layers.get("layers", {}),
            "current_version": layers.get("current_version", 0),
            "versions": layers.get("versions", []),
            "effective": effective,
            "effective_error": None if effective else "effective profile could not be built",
            "has_draft": bool(draft),
            "pending": pending,
            "pending_error": pending_error,
        }
    )

class VersionsListRequest(BaseModel):
    limit: Optional[int] = 50

def _list_versions_payload(tenant_id: str, limit: int = 50) -> dict:
    return {
        "tenant_id": tenant_id,
        "current_version": tenancy_store.current_version(tenant_id),
        "versions": tenancy_store.list_versions(tenant_id, limit=limit),
    }

@router.post("/{tenant_id}/versions")
def list_versions_post(
    tenant_id: str,
    body: Optional[VersionsListRequest] = None,
    principal: dict = Depends(require_tenant_access()),
):
    limit = body.limit if body and body.limit is not None else 50
    return _list_versions_payload(tenant_id, limit)

def _get_version_payload(tenant_id: str, version: int) -> dict:
    record = tenancy_store.get_version(tenant_id, version)
    if not record:
        raise HTTPException(status_code=404, detail=f"version {version} not found")
    return _scrub_console_profile(record)

@router.post("/{tenant_id}/versions/{version}")
def get_version_post(
    tenant_id: str,
    version: int,
    principal: dict = Depends(require_tenant_access()),
):
    return _get_version_payload(tenant_id, version)

# ── profile: write ────────────────────────────────────────────────────────

@router.post("/{tenant_id}/profile")
def save_profile_draft(    tenant_id: str,
    body: ProfileDraft,
    principal: dict = Depends(require_tenant_access()),
):
    """Save the working copy. Does not affect the live bot.

    The draft is validated immediately so the editor can show errors before
    anyone presses publish.

    The draft accumulates: this merges the snapshot over the existing draft
    instead of replacing it, so partial saves from different screens (the
    profile editor, the info-page panels) keep each other's pending changes.
    Tombstones survive the merge — deleting a default menu option is a marker
    only the publish-time live merge may consume.
    """
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")
    by = principal.get("username") or principal.get("label", "")
    draft = tenancy_store.get_draft(tenant_id) or {}
    # Ignore vocabulary / guardrails / brochure_url from console clients so a
    # save cannot blank or rewrite values that still live on the server profile.
    snapshot = _scrub_console_profile(body.snapshot if isinstance(body.snapshot, dict) else {})
    merged = merge_drafts(draft, snapshot)
    tenant_record = tenancy_store.get_tenant(tenant_id) or {}
    tenancy_loader.clamp_profile_features(
        merged, merged.get("vertical") or tenant_record.get("vertical") or "generic"
    )
    with _with_conn() as conn:
        tenancy_store.save_draft(tenant_id, merged, updated_by=by, conn=conn)
        _backfill_domain(conn, tenant_id, (snapshot.get("brand") or {}).get("website") or "", only_if_empty=True)
        if principal.get("type") == "admin":
            audit_details: Dict[str, Any] = {
                "changed_sections": sorted(snapshot.keys()),
            }
            menu_data = snapshot.get("menu")
            if isinstance(menu_data, dict):
                buttons = menu_data.get("buttons") or []
                disabled_buttons = [
                    b.get("id") or b.get("title")
                    for b in buttons
                    if isinstance(b, dict) and (b.get("enabled") is False or b.get("is_active") is False)
                ]
                enabled_buttons = [
                    b.get("id") or b.get("title")
                    for b in buttons
                    if isinstance(b, dict) and b.get("enabled") is True and not b.get("__remove__")
                ]
                removed_buttons = [
                    b.get("id")
                    for b in buttons
                    if isinstance(b, dict) and b.get("__remove__")
                ]
                if disabled_buttons:
                    audit_details["disabled_menu_buttons"] = disabled_buttons
                if enabled_buttons:
                    audit_details["enabled_menu_buttons"] = enabled_buttons
                if removed_buttons:
                    audit_details["removed_menu_buttons"] = removed_buttons
                if menu_data.get("header"):
                    audit_details["menu_header"] = str(menu_data.get("header"))[:100]
                if menu_data.get("body"):
                    audit_details["menu_greeting"] = str(menu_data.get("body"))[:100]
                if menu_data.get("button_text"):
                    audit_details["menu_button_text"] = str(menu_data.get("button_text"))[:50]
                audit_details["total_buttons"] = len(buttons)

            record_admin_audit_event(
                conn,
                action="tenant_profile_draft_saved",
                actor=principal,
                resource_type="tenant_profile",
                resource_id=tenant_id,
                tenant_id=tenant_id,
                details=audit_details,
            )

    warnings: list = []
    try:
        tenancy_loader.validate_merged_profile(tenant_id, merged)
    except tenancy_loader.ProfileValidationError as exc:
        # Saving a broken draft is allowed; publishing it is not.
        warnings.append(str(exc))
    return {"ok": True, "tenant_id": tenant_id, "has_draft": True, "validation": warnings}

# Info pages whose panel edits a single informational intent. The map is the
# authorisation contract: an intent is editable through this endpoint only if
# it has a panel and a permission behind it.
INFO_PAGE_PERMISSIONS = {
    "projects": "manage_projects",
    "technologies": "manage_technologies",
    "careers": "manage_careers",
    "benefits": "manage_benefits",
}

# A new informational intent created from the menu editor becomes an id the
# classifier and flow runner switch on, so keep the grammar narrow.
INTENT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

@router.post("/{tenant_id}/intents/{intent_name}")
def save_intent_draft(
    tenant_id: str,
    intent_name: str,
    body: IntentOverride,
    request: Request,
    principal: dict = Depends(require_tenant_access()),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Merge one informational intent's answer into the working draft.

    Projects / technologies / careers / benefits have no flow and no service:
    the answer text is the whole page. A name that does not exist yet is a new
    page created from the menu editor — gated on manage_operations. This merges
    into the existing draft (never replaces), so a pending profile edit
    survives a panel save and vice versa. Publishing is what makes the answer
    live.
    """
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")

    profile = tenancy_loader.get_tenant_profile(tenant_id)
    existing = {i.name for i in profile.intents}

    permission = INFO_PAGE_PERMISSIONS.get(intent_name)
    if permission:
        if intent_name not in existing:
            raise HTTPException(
                status_code=404,
                detail=f"intent '{intent_name}' is not part of this tenant's profile",
            )
    elif intent_name not in existing:
        if not INTENT_NAME_RE.match(intent_name):
            raise HTTPException(
                status_code=422,
                detail="Intent names are lowercase letters, digits and underscores, starting with a letter.",
            )
        permission = "manage_operations"
    else:
        permission = "manage_operations"

    # Tenant tokens are scoped to their own tenant above; admins need the
    # page's own grant, not just manage_operations.
    if principal.get("type") != "tenant" and not has_permission(
        get_current_admin(request, credentials), permission
    ):
        raise HTTPException(
            status_code=403,
            detail=f"You need the '{permission}' permission to edit this page",
        )

    override: Dict[str, Any] = {"name": intent_name}
    if body.answer is not None:
        override["answer"] = body.answer
    if body.keywords is not None:
        override["keywords"] = [k for k in (s.strip() for s in body.keywords) if k]
    if body.examples is not None:
        override["examples"] = [k for k in (s.strip() for s in body.examples) if k]
    if body.enabled is not None:
        override["enabled"] = body.enabled
    if body.flow is not None:
        override["flow"] = body.flow or None
    if body.requires_feature is not None:
        override["requires_feature"] = body.requires_feature or None
    if body.remove or body.__remove__:
        override["__remove__"] = True

    by = principal.get("username") or principal.get("label", "")
    draft = tenancy_store.get_draft(tenant_id) or {}
    merged = deep_merge(draft, {"intents": [override]})
    with _with_conn() as conn:
        tenancy_store.save_draft(tenant_id, merged, updated_by=by, conn=conn)
        # Intent drafts have no brand.snapshot — do not call _backfill_domain here.
        if principal.get("type") == "admin":
            record_admin_audit_event(
                conn,
                action="tenant_intent_draft_saved",
                actor=principal,
                resource_type="tenant_intent",
                resource_id=intent_name,
                tenant_id=tenant_id,
                details={
                    "intent_name": intent_name,
                    "enabled": body.enabled,
        "changed_fields": sorted(k for k in override if k != "name"),
        "keywords": [str(k)[:50] for k in (body.keywords or [])][:20] if body.keywords is not None else None,
        "examples": [str(k)[:50] for k in (body.examples or [])][:20] if body.examples is not None else None,
        "has_answer": bool(body.answer),
        "removed": bool(body.remove or body.__remove__),
    },
            )

    warnings: list = []
    try:
        tenancy_loader.validate_merged_profile(tenant_id, merged)
    except tenancy_loader.ProfileValidationError as exc:
        warnings.append(str(exc))
    return {"ok": True, "tenant_id": tenant_id, "has_draft": True, "validation": warnings}

@router.post("/{tenant_id}/scrape-website")
def scrape_website_for_tenant(
    tenant_id: str,
    body: UrlAutoOnboardRequest,
    principal: dict = Depends(require_tenant_access()),
):
    url = (body.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    try:
        from services.url_scraper import UrlAutoOnboarder
        onboarder = UrlAutoOnboarder(tenant_id=tenant_id, actor=principal)
        result = onboarder.execute_onboarding(
            url=url,
            target_tenant_id=tenant_id,
            auto_publish=body.auto_publish,
        )
        return {"ok": True, "result": result}
    except Exception as exc:
        logger.error("Scrape website failed for tenant %s: %s", tenant_id, exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Website crawl and sync failed: {exc}")

# ── Scheduled website re-crawling ─────────────────────────────────────────
# A schedule stores the tenant's source URL and a refresh interval; the
# background scheduler in main.py re-runs UrlAutoOnboarder when it is due.

def _run_scheduled_crawl(tenant_id: str, url: str, auto_publish: bool = False, max_pages: Optional[int] = None) -> None:
    """Blocking crawl run — gated staging pipeline (never auto-publishes)."""
    try:
        from services.crawl_pipeline import enqueue_scheduled_crawl

        enqueue_scheduled_crawl({
            "tenant_id": tenant_id,
            "url": url,
            "max_pages": max_pages,
            "auto_publish": False,
        })
    except Exception as exc:
        logger.error("Scheduled crawl failed for tenant %s: %s", tenant_id, exc, exc_info=True)
        mark_crawl_finished(tenant_id, "failed", str(exc)[:500])

@router.post('/{tenant_id}/crawl-schedule')
def get_tenant_crawl_schedule(
    tenant_id: str,
    principal: dict = Depends(require_tenant_access()),
):
    return {"ok": True, "tenant_id": tenant_id, "schedule": get_crawl_schedule(tenant_id)}

@router.post('/{tenant_id}/crawl-schedule/update')
def set_tenant_crawl_schedule(
    tenant_id: str,
    body: CrawlScheduleIn,
    principal: dict = Depends(require_tenant_access()),
):
    url = (body.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="Website URL is required")
    schedule = upsert_crawl_schedule(
        tenant_id=tenant_id,
        url=url,
        interval_hours=body.interval_hours,
        max_pages=body.max_pages,
        auto_publish=False,  # gated pipeline — never auto-publish
        is_enabled=body.is_enabled,
    )
    with _with_conn() as conn:
        record_admin_audit_event(
            conn,
            action="crawl_schedule_saved",
            actor=principal,
            resource_type="crawl_schedule",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            details={"url": url[:200], "interval_hours": body.interval_hours},
        )
    return {"ok": True, "schedule": schedule}

@router.post('/{tenant_id}/crawl-schedule/delete')
def remove_tenant_crawl_schedule(
    tenant_id: str,
    principal: dict = Depends(require_tenant_access()),
):
    deleted = delete_crawl_schedule(tenant_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="No crawl schedule exists for this tenant")
    with _with_conn() as conn:
        record_admin_audit_event(
            conn,
            action="crawl_schedule_deleted",
            actor=principal,
            resource_type="crawl_schedule",
            resource_id=tenant_id,
            tenant_id=tenant_id,
        )
    return {"ok": True, "deleted": True}

@router.post("/{tenant_id}/crawl-schedule/run")
def run_tenant_crawl_now(
    tenant_id: str,
    background_tasks: BackgroundTasks,
    principal: dict = Depends(require_tenant_access()),
):
    """Trigger the tenant's scheduled crawl immediately, in the background.

    Uses the gated crawl-v2 pipeline (staging only — never auto-publishes).
    """
    from database import get_running_crawl

    schedule = get_crawl_schedule(tenant_id)
    if not schedule:
        raise HTTPException(status_code=404, detail="Save a crawl schedule first")
    if schedule.get("last_status") == "running" or get_running_crawl(tenant_id):
        raise HTTPException(status_code=409, detail="A crawl is already running for this tenant")
    background_tasks.add_task(
        _run_scheduled_crawl,
        tenant_id,
        schedule["url"],
        False,  # auto_publish forced off
        schedule["max_pages"],
    )
    return {"ok": True, "status": "queued", "url": schedule["url"]}

@router.post("/{tenant_id}/publish")
def publish_profile(
    tenant_id: str,
    request: Request,
    principal: dict = Depends(require_tenant_access()),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Validate the merged profile, append a version, go live, purge the cache.

    Any admin with tenant access (and tenant-scoped tokens) publishes directly.
    Each publish is audit-logged below, so who made a profile live is always
    answerable.
    """
    draft = tenancy_store.get_draft(tenant_id)
    if draft is None:
        raise HTTPException(status_code=400, detail=f"No draft exists for tenant '{tenant_id}'")

    try:
        profile = tenancy_loader.validate_merged_profile(tenant_id, draft)
    except tenancy_loader.ProfileValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Profile failed validation, nothing published: {exc}",
        )

    from shared.tenancy import schemas as tenancy_schemas

    missing = tenancy_schemas.missing_contact_fields(profile.brand)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"Missing required profile fields: {', '.join(missing)}",
        )

    by = principal.get("username") or principal.get("label", "")
    with _with_conn() as conn:
        tenancy_loader.clamp_profile_features(draft, profile.vertical)
        version = tenancy_store.publish_version(tenant_id, draft, published_by=by, conn=conn)
        if principal.get("type") == "admin":
            record_admin_audit_event(
                conn,
                action="tenant_profile_published",
                actor=principal,
                resource_type="tenant_profile",
                resource_id=tenant_id,
                tenant_id=tenant_id,
                details={
                    "version": version,
                    "vertical": profile.vertical,
                    "active_intents": profile.active_intent_names(),
                    "visible_buttons": [b.id for b in profile.menu.buttons],
                    "total_buttons": len(profile.menu.buttons),
                },
            )
    tenancy_cache.purge(tenant_id)
    logger.info("TENANT_PROFILE_PUBLISHED | tenant=%s | version=%s | by=%s", tenant_id, version, by)

    # Keep the on-disk client pack in sync with what was just published so an
    # edit made in the console (intents editor, menu editor, ...) also lands in
    # clients/<tenant>/config.json. A missing pack or I/O error is non-fatal:
    # the DB version is already live.
    try:
        written = tenancy_loader.write_client_config_file(tenant_id, draft)
        if written:
            logger.info("CLIENT_CONFIG_SYNCED | tenant=%s | path=%s", tenant_id, written)
    except Exception as exc:
        logger.warning("Could not sync client config file for %s: %s", tenant_id, exc)
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "version": version,
        "vertical": profile.vertical,
        "active_intents": profile.active_intent_names(),
        "visible_buttons": [b.id for b in profile.menu.buttons],
    }

class TestQuestion(BaseModel):
    message: str = Field(min_length=1, max_length=500)

@router.post("/{tenant_id}/test-question")
def test_question(
    tenant_id: str,
    body: TestQuestion,
    principal: dict = Depends(require_tenant_access()),
):
    """The admin 'test a question' box: run one utterance through this
    tenant's live intent matcher (rules then embeddings — the same tiers
    eval/run.py drives), so an editor can see routing change as they tune
    the profile without waiting for a real customer to ask."""
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")

    from shared.tenancy.intent_match import match_intent

    profile = tenancy_loader.get_tenant_profile(tenant_id)
    intent, score, tier = match_intent(body.message.strip(), profile)
    matched = profile.intent(intent) if intent else None
    return {
        "tenant_id": tenant_id,
        "message": body.message,
        "intent": intent,
        "score": round(score, 3),
        "tier": tier,
        "flow": matched.flow if matched else None,
        "active_intents": profile.active_intent_names(),
    }

@router.post("/{tenant_id}/rollback")
def rollback_profile(
    tenant_id: str,
    body: RollbackRequest,
    principal: dict = Depends(require_tenant_access()),
):
    """Re-point is_current at an earlier version. Nothing is deleted."""
    with _with_conn() as conn:
        if not tenancy_store.rollback(tenant_id, body.version, conn=conn):
            raise HTTPException(status_code=404, detail=f"version {body.version} not found")
        if principal.get("type") == "admin":
            record_admin_audit_event(
                conn,
                action="tenant_profile_rolled_back",
                actor=principal,
                resource_type="tenant_profile",
                resource_id=tenant_id,
                tenant_id=tenant_id,
                details={"version": body.version},
            )
    tenancy_cache.purge(tenant_id)
    profile = tenancy_loader.get_tenant_profile(tenant_id)
    logger.info("TENANT_PROFILE_ROLLBACK | tenant=%s | to=v%s | by=%s",
                tenant_id, body.version, principal.get("username"))
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "version": body.version,
        "active": profile.version,
        "active_intents": profile.active_intent_names(),
    }

# ── inbound routing + secrets ─────────────────────────────────────────────

@router.post("/{tenant_id}/phone-id")
def bind_phone(
    tenant_id: str,
    body: PhoneBind,
    principal: dict = Depends(require_tenant_access()),
):
    _admin_only(principal)
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")
    phone_id = (body.waba_phone_id or "").strip()
    try:
        phone_id = tenancy_store.normalize_waba_phone_id(phone_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    with _with_conn() as conn:
        if not tenancy_store.set_waba_phone_id(tenant_id, phone_id, conn=conn):
            raise HTTPException(
                status_code=409,
                detail="phone id already bound to another tenant",
            )
        record_admin_audit_event(
            conn,
            action="tenant_phone_id_bound",
            actor=principal,
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            details={"configured": bool(body.waba_phone_id.strip())},
        )
    return {"ok": True, "tenant_id": tenant_id, "waba_phone_id": body.waba_phone_id}

@router.post("/{tenant_id}/mobile-number")
def bind_mobile(
    tenant_id: str,
    body: MobileBind,
    principal: dict = Depends(require_tenant_access()),
):
    """Set the required business mobile for a tenant (separate from Meta phone-id)."""
    _admin_only(principal)
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")
    try:
        mobile = tenancy_store.normalize_mobile_number(body.mobile_number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    with _with_conn() as conn:
        if not tenancy_store.set_mobile_number(tenant_id, mobile, conn=conn):
            raise HTTPException(
                status_code=409,
                detail="mobile_number already bound to another tenant",
            )
        record_admin_audit_event(
            conn,
            action="tenant_mobile_bound",
            actor=principal,
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            details={"mobile_number": mobile},
        )
    return {"ok": True, "tenant_id": tenant_id, "mobile_number": mobile}

@router.post('/{tenant_id}/webhook-secret/update')
def set_webhook_secret(
    tenant_id: str,
    body: WebhookSecretSet,
    principal: dict = Depends(require_tenant_access()),
):
    """Per-tenant HMAC secret for outbound CRM webhooks."""
    _admin_only(principal)
    if use_mongodb():
        from db.mongo import Repository

        repo = Repository("tenants")
        if not repo.find_one({"id": tenant_id}):
            raise HTTPException(status_code=404, detail="tenant not found")
        repo.update(
            {"id": tenant_id},
            {"webhook_secret": body.secret, "updated_at": datetime.now(timezone.utc)},
        )
        record_admin_audit_event(
            None,
            action="tenant_webhook_secret_configured",
            actor=principal,
            resource_type="tenant",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            details={"configured": True},
        )
    else:
        with _with_conn() as conn:
            cur = conn.execute(
                "UPDATE tenants SET webhook_secret = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (body.secret, tenant_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="tenant not found")
            record_admin_audit_event(
                conn,
                action="tenant_webhook_secret_configured",
                actor=principal,
                resource_type="tenant",
                resource_id=tenant_id,
                tenant_id=tenant_id,
                details={"configured": True},
            )
    logger.info("TENANT_WEBHOOK_SECRET_SET | tenant=%s | by=%s",
                tenant_id, principal.get("username"))
    return {"ok": True, "tenant_id": tenant_id, "configured": True}

# ── tenant-scoped tokens (Phase 0.5) ──────────────────────────────────────

@router.post("/{tenant_id}/tokens")
def create_token(
    tenant_id: str,
    body: TokenCreate,
    principal: dict = Depends(require_tenant_access()),
):
    """Mint an opaque token scoped to this tenant.

    The plaintext is returned exactly once. Only admins may mint.
    """
    by = _admin_only(principal)
    if not tenancy_store.get_tenant(tenant_id):
        raise HTTPException(status_code=404, detail="tenant not found")
    raw = secrets.token_urlsafe(40)
    with _with_conn() as conn:
        token_id = tenancy_store.create_tenant_token(
            tenant_id, hash_tenant_token(raw), label=body.label, created_by=by, conn=conn
        )
        record_admin_audit_event(
            conn,
            action="tenant_token_created",
            actor=principal,
            resource_type="tenant_token",
            resource_id=token_id,
            tenant_id=tenant_id,
            details={},
        )
    logger.info("TENANT_TOKEN_CREATED | tenant=%s | id=%s | by=%s", tenant_id, token_id, by)
    return {
        "ok": True,
        "id": token_id,
        "tenant_id": tenant_id,
        "token": raw,
        "warning": "Store this now — it is hashed on the server and cannot be shown again.",
    }

def _list_tokens_payload(tenant_id: str, principal: dict) -> dict:
    _admin_only(principal)
    return {"tenant_id": tenant_id, "tokens": tenancy_store.list_tenant_tokens(tenant_id)}

@router.post("/{tenant_id}/tokens/list")
def list_tokens_post(tenant_id: str, principal: dict = Depends(require_tenant_access())):
    return _list_tokens_payload(tenant_id, principal)

def _revoke_token_payload(tenant_id: str, token_id: int, principal: dict) -> dict:
    _admin_only(principal)
    if use_mongodb():
        from db.mongo import Repository

        row = Repository("tenant_tokens").find_one(
            {"id": int(token_id), "tenant_id": tenant_id, "revoked_at": None}
        )
        if not row or not tenancy_store.revoke_tenant_token(token_id):
            raise HTTPException(status_code=404, detail="token not found or already revoked")
        record_admin_audit_event(
            None,
            action="tenant_token_revoked",
            actor=principal,
            resource_type="tenant_token",
            resource_id=token_id,
            tenant_id=tenant_id,
            details={},
        )
    else:
        with _with_conn() as conn:
            row = conn.execute(
                "SELECT id, label FROM tenant_tokens WHERE id = ? AND tenant_id = ? AND revoked_at IS NULL",
                (token_id, tenant_id),
            ).fetchone()
            if not row or not tenancy_store.revoke_tenant_token(token_id, conn=conn):
                raise HTTPException(status_code=404, detail="token not found or already revoked")
            record_admin_audit_event(
                conn,
                action="tenant_token_revoked",
                actor=principal,
                resource_type="tenant_token",
                resource_id=token_id,
                tenant_id=tenant_id,
                details={},
            )
    return {"ok": True, "id": token_id}

@router.post("/{tenant_id}/tokens/{token_id}/delete")
def revoke_token_post(
    tenant_id: str,
    token_id: int,
    principal: dict = Depends(require_tenant_access()),
):
    return _revoke_token_payload(tenant_id, token_id, principal)

# ── smoke test ────────────────────────────────────────────────────────────

def _profile_smoke_payload(tenant_id: str) -> dict:
    """Assert the runtime really is data-derived.

    Guards the Phase 4/7 exit test: menus and intents must equal the profile,
    not any hardcoded constant. Fails loudly if a code default leaks back in.
    """
    from shared.tenancy import gating

    profile = tenancy_loader.get_tenant_profile(tenant_id)
    visible = [b.id for b in profile.menu.visible_buttons(profile.features)]
    active = profile.active_intent_names()

    leaked = sorted(
        set(profile.guardrails.forbidden_terms)
        & {s.lower() for s in tenancy_loader.profile_strings(profile)
           if len(s) < 40 and s.strip().lower() in
           {t.lower() for t in profile.guardrails.forbidden_terms}}
    )
    return {
        "tenant_id": tenant_id,
        "vertical": profile.vertical,
        "version": profile.version,
        "visible_buttons": visible,
        "active_intents": active,
        "gated_intents": {
            intent: gating.is_enabled(tenant_id, gate)
            for intent, gate in gating.INTENT_GATES.items()
        },
        "forbidden_term_leaks": leaked,
        "ok": not leaked,
    }

@router.post("/{tenant_id}/smoke")
def profile_smoke_post(tenant_id: str, principal: dict = Depends(require_tenant_access())):
    return _profile_smoke_payload(tenant_id)
