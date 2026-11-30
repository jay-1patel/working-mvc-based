"""Dedicated Language Menu APIs (all POST) for the admin console.

Frontend contract — place the toggle anywhere; call these endpoints:

  POST /api/admin/tenants/{tenant_id}/language-menu/status
      Body: {}
      → { ok, tenant_id, feature, enabled, live_enabled, draft_enabled,
          supported_languages, menu_button_ids }

  POST /api/admin/tenants/{tenant_id}/language-menu/set
      Body: { "enabled": true|false, "publish": false }
      → same status fields + draft_saved; if publish=true also version

  POST /api/admin/tenants/{tenant_id}/language-menu/enable
      Body: { "publish": false }
      → same as set with enabled=true

  POST /api/admin/tenants/{tenant_id}/language-menu/disable
      Body: { "publish": false }
      → same as set with enabled=false

Auth: same as other tenant admin routes (require_tenant_access).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from database import record_admin_audit_event
from routes.auth import require_tenant_access
from shared.tenancy import cache as tenancy_cache
from shared.tenancy import loader as tenancy_loader
from shared.tenancy import store as tenancy_store
from shared.tenancy.defaults import LANGUAGE_MENU_BUTTONS, ensure_language_menu
from shared.tenancy.merge import merge_drafts

logger = logging.getLogger("language_menu")

router = APIRouter(prefix="/api/admin/tenants", tags=["language-menu"])

FEATURE_NAME = "language_menu"
SUPPORTED_LANGUAGES: List[str] = ["en", "hi", "bn"]
MENU_BUTTON_IDS: List[str] = [str(b["id"]) for b in LANGUAGE_MENU_BUTTONS]


class LanguageMenuSetBody(BaseModel):
    enabled: bool
    publish: bool = False


class LanguageMenuToggleBody(BaseModel):
    publish: bool = False


def _require_tenant(tenant_id: str) -> Dict[str, Any]:
    row = tenancy_store.get_tenant(tenant_id)
    if not row:
        raise HTTPException(status_code=404, detail="tenant not found")
    return row


def _draft_language_enabled(draft: Optional[Dict[str, Any]]) -> Optional[bool]:
    if not isinstance(draft, dict):
        return None
    features = draft.get("features")
    if not isinstance(features, dict) or FEATURE_NAME not in features:
        return None
    return bool(features.get(FEATURE_NAME))


def _status_payload(tenant_id: str) -> Dict[str, Any]:
    profile = tenancy_loader.get_tenant_profile(tenant_id)
    live_enabled = bool(profile.feature_on(FEATURE_NAME))
    draft = tenancy_store.get_draft(tenant_id)
    draft_enabled = _draft_language_enabled(draft)
    # What the next publish would apply (draft override, else live).
    pending_enabled = live_enabled if draft_enabled is None else draft_enabled
    visible_lang = [
        b.id
        for b in profile.menu.visible_buttons(profile.features)
        if str(b.id).startswith("lang_") or str(b.id) == "menu_change_language"
    ]
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "feature": FEATURE_NAME,
        "enabled": pending_enabled,
        "live_enabled": live_enabled,
        "draft_enabled": draft_enabled,
        "has_unpublished_draft": draft is not None and bool(draft),
        "supported_languages": list(SUPPORTED_LANGUAGES),
        "menu_button_ids": list(MENU_BUTTON_IDS),
        "visible_language_buttons": visible_lang,
    }


def _apply_language_menu(
    tenant_id: str,
    *,
    enabled: bool,
    publish: bool,
    principal: dict,
) -> Dict[str, Any]:
    _require_tenant(tenant_id)
    by = principal.get("username") or principal.get("label", "") or "api"

    draft = tenancy_store.get_draft(tenant_id) or {}
    snapshot: Dict[str, Any] = {
        "features": {FEATURE_NAME: bool(enabled)},
    }
    # Keep language rows present so turning the flag on is enough for WhatsApp.
    ensure_language_menu(snapshot)
    merged = merge_drafts(draft, snapshot)
    ensure_language_menu(merged)
    tenant_record = tenancy_store.get_tenant(tenant_id) or {}
    tenancy_loader.clamp_profile_features(
        merged, merged.get("vertical") or tenant_record.get("vertical") or "generic"
    )
    # clamp/effective_features keeps language_menu opt-in from saved value
    features = merged.setdefault("features", {})
    if isinstance(features, dict):
        features[FEATURE_NAME] = bool(enabled)

    tenancy_store.save_draft(tenant_id, merged, updated_by=by)
    try:
        record_admin_audit_event(
            None,
            action="language_menu_updated",
            actor=principal,
            resource_type="tenant_profile",
            resource_id=tenant_id,
            tenant_id=tenant_id,
            details={"enabled": bool(enabled), "publish": bool(publish)},
        )
    except Exception:
        logger.debug("language_menu audit skipped", exc_info=True)

    result = _status_payload(tenant_id)
    result["draft_saved"] = True
    result["enabled"] = bool(enabled)
    result["draft_enabled"] = bool(enabled)

    if not publish:
        result["published"] = False
        return result

    # Publish the full pending draft (same path as profile publish).
    try:
        profile = tenancy_loader.validate_merged_profile(tenant_id, merged)
    except tenancy_loader.ProfileValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Draft saved but publish failed validation: {exc}",
        ) from exc

    version = tenancy_store.publish_version(tenant_id, merged, published_by=by)
    tenancy_cache.purge(tenant_id)
    try:
        tenancy_loader.write_client_config_file(tenant_id, merged)
    except Exception as exc:
        logger.warning("Could not sync client config for %s: %s", tenant_id, exc)

    result = _status_payload(tenant_id)
    result.update({
        "draft_saved": True,
        "published": True,
        "version": version,
        "enabled": bool(enabled),
        "live_enabled": bool(enabled),
        "draft_enabled": bool(enabled),
        "vertical": profile.vertical,
    })
    logger.info(
        "LANGUAGE_MENU_SET | tenant=%s | enabled=%s | published=%s | by=%s",
        tenant_id, enabled, publish, by,
    )
    return result


@router.post("/{tenant_id}/language-menu/status")
def language_menu_status(
    tenant_id: str,
    principal: dict = Depends(require_tenant_access()),
):
    """Return whether the language menu is enabled for this tenant."""
    _require_tenant(tenant_id)
    return _status_payload(tenant_id)


@router.post("/{tenant_id}/language-menu/set")
def language_menu_set(
    tenant_id: str,
    body: LanguageMenuSetBody,
    principal: dict = Depends(require_tenant_access()),
):
    """Enable or disable ``features.language_menu`` (draft; optional publish)."""
    return _apply_language_menu(
        tenant_id,
        enabled=bool(body.enabled),
        publish=bool(body.publish),
        principal=principal,
    )


@router.post("/{tenant_id}/language-menu/enable")
def language_menu_enable(
    tenant_id: str,
    body: LanguageMenuToggleBody = LanguageMenuToggleBody(),
    principal: dict = Depends(require_tenant_access()),
):
    """Turn the language menu on."""
    return _apply_language_menu(
        tenant_id,
        enabled=True,
        publish=bool(body.publish),
        principal=principal,
    )


@router.post("/{tenant_id}/language-menu/disable")
def language_menu_disable(
    tenant_id: str,
    body: LanguageMenuToggleBody = LanguageMenuToggleBody(),
    principal: dict = Depends(require_tenant_access()),
):
    """Turn the language menu off."""
    return _apply_language_menu(
        tenant_id,
        enabled=False,
        publish=bool(body.publish),
        principal=principal,
    )
