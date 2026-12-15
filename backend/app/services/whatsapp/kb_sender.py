"""
WhatsApp Integration Layer for send2.digital CPaaS API.

This module supports both the OLD API (List Menus) and NEW Unified API (Text, Media, Buttons).
- OLD API: Used for large menus (>3 options) that require list format
- NEW API: Used for text, media, and interactive buttons (max 3 buttons)

Key distinction:
- OLD API uses 'number' field for contact
- NEW API uses 'contact_no' field for contact
"""

import json
import os
import re
import base64
from typing import List, Dict, Optional
import httpx

from kb.database import is_session_open, update_session_outbound
from routing.config import (
    SEND2_SESSION_MSG_URL,
    SEND2_INCOMING_URL,
    SEND2_SESSION_SEND_URL,
    SEND2_LIST_MENU_URL,
    SEND2_QUICK_BUTTON_URL,
    SEND2_MEDIA_URL,
    BUSINESS_NAME,
    BOT_NAME,
    WELCOME_MESSAGE,
    MENU_HEADER,
    MENU_BODY,
    MENU_FOOTER,
    SIGNATURE,
    TEMPLATE_PREFIX,
    logger,
)


def _mongo_repo(name: str):
    from db.mongo import Repository
    return Repository(name)


# ============================================
# API ENDPOINT CONSTANTS
# ============================================

# OFFICIAL send2.digital API Endpoints (sourced from .env via routing.config)
LIST_MENU_URL = SEND2_LIST_MENU_URL
QUICK_BUTTON_URL = SEND2_QUICK_BUTTON_URL
# Session/unified outgoing messages (text, media) are sent to the
# session-msg-send endpoint, which is the one that authenticates this account
# (user_name + contact_no) and reaches the send stage. The old incoming-report
# URL (/devdesk/incoming-report) is a report API and rejects sends with
# "Please provide Username".
SESSION_MSG_URL = SEND2_SESSION_SEND_URL

# Legacy endpoints (kept for backward compatibility)
# SEND2_INCOMING_URL and SEND2_MEDIA_URL are imported from routing.config


# ============================================
# BASE REQUEST HELPERS
# ============================================

def _tenant_for_send(tenant_id: str | None = None, wa_id: str | None = None) -> str | None:
    """Resolve the tenant for an outbound request without using global creds."""
    tid = str(tenant_id or "").strip()
    if tid:
        return tid
    try:
        from routing.database import get_request_tenant
        tid = str(get_request_tenant() or "").strip()
        if tid:
            return tid
    except Exception:
        logger.debug("SEND2_REQUEST_TENANT_LOOKUP_SKIPPED", exc_info=True)
    if wa_id:
        try:
            from shared.tenancy.resolver import resolve_tenant_for_user
            tid = str(resolve_tenant_for_user(str(wa_id)) or "").strip()
            if tid:
                return tid
        except Exception:
            logger.debug("SEND2_RECIPIENT_TENANT_LOOKUP_SKIPPED", exc_info=True)
    return None


def _send2_login(tenant_id: str = None, *, wa_id: str = None) -> tuple:
    """Resolve this recipient's tenant credentials from the DB/vault."""
    try:
        from services.credential_vault import resolve_send2_username_password
    except ImportError:
        from backend.services.credential_vault import resolve_send2_username_password
    resolved_tenant = _tenant_for_send(tenant_id, wa_id)
    if not resolved_tenant:
        raise RuntimeError("Cannot resolve tenant for Send2 credentials")
    return resolve_send2_username_password(resolved_tenant)


def _stamp_from_number(payload: dict, tenant_id: str = None) -> dict:
    """Force Send2 to reply from the inbound business line (display_phone_number).

    Without ``from_number``, a multi-number CPaaS login defaults to the account
    primary line — so a message to 15558072955 can be answered from 15559227148.
    """
    try:
        from routing.whatsapp import resolve_outbound_from_number
    except Exception:
        try:
            from backend.app.services.whatsapp.routing_sender import (
                resolve_outbound_from_number,
            )
        except Exception:
            logger.warning("OUTBOUND_FROM_HELPER_MISSING | tenant=%s", tenant_id or "")
            return payload
    try:
        from routing.whatsapp import resolve_outbound_phone_number_id
    except Exception:
        try:
            from backend.app.services.whatsapp.routing_sender import (
                resolve_outbound_phone_number_id,
            )
        except Exception:
            resolve_outbound_phone_number_id = None  # type: ignore
    from_no = resolve_outbound_from_number(tenant_id)
    phone_id = (
        resolve_outbound_phone_number_id(tenant_id)
        if resolve_outbound_phone_number_id
        else from_no
    )
    customer = (
        payload.get("contact_no")
        or payload.get("number")
        or payload.get("to")
        or ""
    )
    if from_no or phone_id:
        if from_no:
            payload["from_number"] = from_no
            payload["display_phone_number"] = from_no
            payload["from"] = from_no
            payload["whatsapp_number"] = from_no
        if phone_id:
            payload["phone_number_id"] = phone_id
        logger.info(
            "MSG_OUT | reply_from=%s | phone_number_id=%s | customer=%s | tenant=%s | "
            "type=%s | via=kb_sender",
            from_no or "(none)",
            phone_id or "(none)",
            customer or "?",
            tenant_id or "",
            payload.get("message_type") or "?",
        )
        logger.info(
            "OUTBOUND_FROM_NUMBER | from=%s | phone_number_id=%s | tenant=%s",
            from_no or "(none)", phone_id or "(none)", tenant_id or "",
        )
    else:
        logger.warning(
            "MSG_OUT | reply_from=(MISSING) | customer=%s | tenant=%s | via=kb_sender | "
            "Send2 may use account default number",
            customer or "?",
            tenant_id or "",
        )
        logger.warning("OUTBOUND_FROM_NUMBER_MISSING | tenant=%s", tenant_id or "")
    return payload


def _cred_user_pass(tenant_id: str = None, *, wa_id: str = None) -> dict:
    tenant_id = _tenant_for_send(tenant_id, wa_id)
    username, password = _send2_login(tenant_id, wa_id=wa_id)
    return _stamp_from_number(
        {"user_name": username, "password": password},
        tenant_id,
    )


def _cred_username_pass(tenant_id: str = None, *, wa_id: str = None) -> dict:
    tenant_id = _tenant_for_send(tenant_id, wa_id)
    username, password = _send2_login(tenant_id, wa_id=wa_id)
    return _stamp_from_number(
        {"username": username, "password": password},
        tenant_id,
    )

def _inject_credentials(payload: dict, tenant_id: str = None) -> dict:
    """Inject send2.digital credentials into payload (vault → optional fallback)."""
    recipient = payload.get("contact_no") or payload.get("number") or payload.get("to")
    tenant_id = _tenant_for_send(tenant_id, recipient)
    username, password = _send2_login(tenant_id, wa_id=recipient)
    payload["username"] = username
    payload["password"] = password
    return _stamp_from_number(payload, tenant_id)


def _redacted_payload_preview(payload: dict) -> str:
    """Safe log preview — never include password/username values."""
    safe = {}
    for key, value in (payload or {}).items():
        lk = str(key).lower()
        if lk in {"password", "username", "user_name", "userName", "api_secret", "api_key"}:
            safe[key] = "***"
        else:
            safe[key] = value
    return str(safe)[:200]


async def _send_post_request(url: str, payload: dict, timeout: int = 30) -> dict:
    """
    Base async helper for POST httpx to send2.digital API.

    Args:
        url: API endpoint URL
        payload: Request payload (credentials will be injected)
        timeout: Request timeout in seconds

    Returns:
        dict: Response JSON data

    Raises:
        httpx.HTTPError: If request fails
    """
    payload = _inject_credentials(payload)

    logger.info(f"API_REQUEST | url={url} | timeout={timeout} | payload_preview={_redacted_payload_preview(payload)}")

    async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
        try:
            response = await client.post(url, json=payload)
            response.raise_for_status()

            result = response.json()
            logger.info(f"API_RESPONSE | status={response.status_code} | success={result.get('success', True)}")
            return result

        except httpx.HTTPStatusError as e:
            logger.error(f"API_ERROR | status={e.response.status_code} | body={e.response.text[:300]}")
            raise
        except httpx.RequestError as e:
            logger.error(f"API_NETWORK_ERROR | error={e}")
            raise


def _send_post_request_sync(url: str, payload: dict, timeout: int = 30) -> dict:
    """
    Synchronous version of POST request helper for backward compatibility.

    Args:
        url: API endpoint URL
        payload: Request payload (credentials will be injected)
        timeout: Request timeout in seconds

    Returns:
        dict: Response JSON data
    """
    # Use httpx for consistency with async functions
    payload = _inject_credentials(payload)

    logger.info(f"API_REQUEST_SYNC | url={url} | timeout={timeout} | payload_preview={str(payload)[:200]}")

    try:
        response = httpx.post(url, json=payload, timeout=timeout)
        response.raise_for_status()

        result = response.json()
        logger.info(f"API_RESPONSE_SYNC | status={response.status_code} | success={result.get('success', True)}")
        return result

    except httpx.HTTPStatusError as e:
        logger.error(f"API_ERROR_SYNC | status={e.response.status_code} | body={e.response.text[:300]}")
        raise
    except httpx.RequestError as e:
        logger.error(f"API_NETWORK_ERROR | error={e}")
        raise


# ============================================
# BUTTON BUILDER HELPER (NEW API)
# ============================================

def build_button(id: str = None, title: str = None, url: str = None) -> dict:
    """
    Build a button for the NEW API interactive messages.

    Args:
        id: Button ID for reply buttons
        title: Button display text (required for both types)
        url: URL for URL buttons (optional)

    Returns:
        dict: Button object in NEW API format

    Raises:
        ValueError: If parameters are invalid

    Examples:
        # Reply button
        build_button(id="download", title="Download")
        # Returns: {"type": "reply", "reply": {"id": "download", "title": "Download"}}

        # URL button
        build_button(title="Visit Website", url="https://example.com")
        # Returns: {"type": "url", "url": {"display_text": "Visit Website", "url": "https://example.com"}}
    """
    if not title:
        raise ValueError("Button title is required")

    if url:
        # URL button
        return {
            "type": "url",
            "url": {
                "display_text": title,
                "url": url
            }
        }
    elif id:
        # Reply button
        return {
            "type": "reply",
            "reply": {
                "id": id,
                "title": title
            }
        }
    else:
        raise ValueError("Either 'id' (for reply) or 'url' (for URL button) must be provided")


# ============================================
# NEW API: UNIFIED MESSAGE SENDERS
# ============================================

def _chunk_text(text: str, limit: int = 4000) -> list:
    """Split long text into safe chunks for WhatsApp (Meta max 4096 chars)."""
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        split_at = text.rfind("\n\n", 0, limit)
        if split_at == -1 or split_at < limit // 3:
            split_at = text.rfind("\n", 0, limit)
        if split_at == -1 or split_at < limit // 3:
            split_at = text.rfind(" ", 0, limit)
        if split_at == -1:
            split_at = limit
        chunk = text[:split_at].strip()
        if chunk:
            chunks.append(chunk)
        text = text[split_at:].strip()
    return chunks


async def send_text_message(contact_no: str, text: str, tenant_id: str = None) -> bool:
    """
    Send text message using NEW API.

    Args:
        contact_no: WhatsApp number (with country code, no spaces/dashes)
        text: Message text

    Returns:
        bool: True if successful, False otherwise

    Example:
        success = await send_text_message("919876543210", "Hello from our bot!")
    """
    if not text or not text.strip():
        logger.warning("Empty text message, skipping send")
        return False

    tenant_id = _tenant_for_send(tenant_id, contact_no)
    # Normalize formatting + append the tenant's signature
    text = format_for_whatsapp(text, contact_no)
    chunks = _chunk_text(text, limit=4000)
    if not chunks:
        return False

    all_ok = True
    for chunk in chunks:
        payload = {
            **_cred_user_pass(tenant_id, wa_id=contact_no),
            "contact_no": contact_no,
            "message_type": "text",
            "message": chunk
        }

        try:
            logger.info(f"API_REQUEST | url={SESSION_MSG_URL} | timeout=30 | payload_preview={str(payload)[:200]}")

            async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                response = await client.post(SESSION_MSG_URL, json=payload)
                logger.info(f"API_RESPONSE | status={response.status_code} | body={response.text[:300]}")
                try:
                    from routing.hookdeck import tee_outbound
                    tee_outbound(SESSION_MSG_URL, payload, response.status_code, response.text, to=contact_no)
                except Exception:
                    # deliberate: the outbound tee is an observability side-channel —
                    # it must never affect the actual send.
                    logger.debug("TEE_OUTBOUND_FAILED | to=%s", contact_no, exc_info=True)

                logger.info(
                    "MSG_OUT_RESULT | reply_from=%s | customer=%s | type=text | status=%s | body=%s",
                    payload.get("from_number") or "(none)",
                    contact_no,
                    response.status_code,
                    (response.text or "")[:300],
                )
                if response.status_code == 200:
                    try:
                        update_session_outbound(contact_no)
                    except Exception:
                        logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", contact_no)

                    logger.info(f"TEXT_SENT | to={contact_no} | chars={len(chunk)}")
                else:
                    logger.error(f"TEXT_SEND_FAILED | to={contact_no} | status={response.status_code} | body={response.text[:300]}")
                    all_ok = False

        except Exception as e:
            logger.error(f"TEXT_SEND_FAILED | to={contact_no} | error={e}")
            all_ok = False
    return all_ok


def _brochure_pdf_allowed(contact_no: str) -> bool:
    """Check if document/PDF delivery is enabled for the recipient's tenant."""
    try:
        from shared.tenancy.resolver import resolve_tenant_for_user
        from shared.tenancy.loader import get_tenant_profile
        tid = resolve_tenant_for_user(contact_no)
        profile = get_tenant_profile(tid)
        if profile and profile.features:
            return bool(getattr(profile.features, "brochure_pdf", True))
    except Exception:
        # deliberate: feature check is best-effort — default is "allowed"
        # (the return True below).
        logger.debug("BROCHURE_PDF_CHECK_DEFAULTED | contact=%s", contact_no, exc_info=True)
    return True


async def _send_document_media(
    contact_no: str, media_url: str, caption: str = None, tenant_id: str = None,
) -> bool:
    """Send a document (PDF) directly via WhatsApp API."""
    try:
        from routing.whatsapp import send_whatsapp_message, _resolve_media_url
        resolved = resolve_public_media_url(media_url) or _resolve_media_url(media_url)
        import asyncio
        loop = asyncio.get_event_loop()
        tenant_id = _tenant_for_send(tenant_id, contact_no)
        return await loop.run_in_executor(
            None,
            lambda: send_whatsapp_message(
                contact_no, resolved, msg_type="document", tenant_id=tenant_id,
            ),
        )
    except Exception as e:
        logger.error(f"_send_document_media failed: {e}")
        return False


async def send_media_message(
    contact_no: str, media_type: str, media_url: str, caption: str = None,
    tenant_id: str = None,
) -> bool:
    """
    Send media message (image/video/document) using NEW API.

    Args:
        contact_no: WhatsApp number (with country code)
        media_type: Media type - "image", "video", or "document"
        media_url: Public URL of the media file
        caption: Optional caption text for the media

    Returns:
        bool: True if successful, False otherwise

    Example:
        success = await send_media_message("919876543210", "image", "https://example.com/product.jpg")
    """
    if media_type not in ("image", "video", "document"):
        raise ValueError(f"Invalid media_type: {media_type}. Must be 'image', 'video', or 'document'")

    tenant_id = _tenant_for_send(tenant_id, contact_no)

    if media_type == "document" and not _brochure_pdf_allowed(contact_no):
        logger.info(f"MEDIA_SEND_DISABLED | to={contact_no} | type=document | brochure_pdf off | url={str(media_url)[:120]}")
        return False

    if media_type == "document":
        return await _send_document_media(contact_no, media_url, caption=caption, tenant_id=tenant_id)

    try:
        from routing.whatsapp import send_whatsapp_message as routing_send, _resolve_media_url
        resolved = resolve_public_media_url(media_url) or _resolve_media_url(media_url)
        import asyncio
        loop = asyncio.get_event_loop()
        ok = await loop.run_in_executor(
            None, lambda: routing_send(contact_no, resolved, msg_type=media_type, tenant_id=tenant_id)
        )
        if ok and caption:
            await loop.run_in_executor(
                None, lambda: routing_send(contact_no, caption, msg_type="text", tenant_id=tenant_id)
            )
        return bool(ok)
    except Exception as e:
        logger.error(f"send_media_message failed: {e}")
        return False



async def send_button_message(
    contact_no: str,
    body_text: str,
    buttons: List[dict],
    header_media: dict = None,
    footer_text: str = None,
    tenant_id: str = None,
) -> bool:
    """
    Send interactive button message using NEW API.

    Args:
        contact_no: WhatsApp number (with country code)
        body_text: Main message body text
        buttons: List of button objects created by build_button() (max 3)
        header_media: Optional header media dict like:
            {"type": "image", "image": {"link": "https://..."}}
            {"type": "video", "video": {"link": "https://..."}}
            {"type": "document", "document": {"link": "https://...", "filename": "file.pdf"}}
        footer_text: Optional footer text

    Returns:
        bool: True if successful, False otherwise

    Note:
        WhatsApp limits interactive buttons to maximum 3 per message.
        For menus with >3 options, use send_list_menu() with OLD API instead.

    Example:
        buttons = [
            build_button(id="download", title="Download Brochure"),
            build_button(title="Visit Website", url="https://example.com")
        ]
        success = await send_button_message("919876543210", "Choose an option:", buttons)
    """
    tenant_id = _tenant_for_send(tenant_id, contact_no)
    if not buttons or len(buttons) == 0:
        logger.warning("No buttons provided, falling back to text message")
        return await send_text_message(contact_no, body_text, tenant_id=tenant_id)

    if len(buttons) > 3:
        logger.warning(f"Too many buttons ({len(buttons)}), limiting to 3")
        buttons = buttons[:3]

    # Normalize formatting + append the tenant's signature to the button message body
    body_text = format_for_whatsapp(body_text, contact_no)
    if body_text and len(body_text) > 950:
        logger.info(f"INTERACTIVE_SPLIT | to={contact_no} | chars={len(body_text)} | sending full text first")
        await send_text_message(contact_no, body_text, tenant_id=tenant_id)
        body_text = "Please select an option below:"

    # Primary path: session-msg-send Cloud interactive API — ONE call carrying
    # optional media header + body + footer + buttons together.
    # (The Quick Button endpoint does not support media headers and uses a
    # legacy payload shape, so it is kept only as a fallback below.)
    # NOTE: footer must be a NON-EMPTY string, otherwise send2.digital
    # rejects the whole request with {"error":"INVALID PARAMETER"}.
    cloud_buttons = []
    for btn in buttons[:3]:
        if isinstance(btn, dict) and btn.get("type") in ("reply", "url"):
            cloud_buttons.append(btn)
    if not cloud_buttons:
        cloud_buttons = [build_button(id=f"btn_{i+1}", title=str(b)) for i, b in enumerate(buttons[:3])]

    interactive_body = {
        "type": "button",
        "body": {"text": body_text},
        "footer": {"text": footer_text or " "},
        "action": {"buttons": cloud_buttons},
    }
    if header_media and isinstance(header_media, dict):
        header_type = header_media.get("type")
        media_obj = header_media.get(header_type) if header_type else None
        if header_type in ("image", "video", "document") and isinstance(media_obj, dict) and media_obj.get("link"):
            if header_type == "document":
                interactive_body["header"] = {"type": "document", "document": {
                    "link": media_obj["link"],
                    **({"filename": media_obj["filename"]} if media_obj.get("filename") else {}),
                }}
            else:
                interactive_body["header"] = {"type": header_type, header_type: {"link": media_obj["link"]}}

    cloud_payload = {
        **_cred_user_pass(tenant_id, wa_id=contact_no),
        "contact_no": contact_no,
        "message_type": "interactive",
        "interactive": interactive_body,
    }
    try:
        logger.info(f"API_REQUEST | url={SESSION_MSG_URL} (cloud interactive)")
        async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
            response = await client.post(SESSION_MSG_URL, json=cloud_payload)
        logger.info(f"API_RESPONSE | status={response.status_code} | body={response.text[:300]}")
        low = response.text.lower()
        accepted = (
            response.status_code == 200
            and "invalid parameter" not in low
            and "unexpected server error" not in low
            and "interactive payload is required" not in low
        )
        # Note: "user has OPT OUT" means the payload was ACCEPTED and the
        # pipeline reached the delivery stage — format is proven correct.
        opted_out = "opt out" in low
        if accepted:
            if not opted_out:
                try:
                    update_session_outbound(contact_no)
                except Exception:
                    logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", contact_no)
            logger.info(
                f"BUTTON_MESSAGE_SENT | to={contact_no} | buttons={len(cloud_buttons)} | "
                f"media_header={'yes' if 'header' in interactive_body else 'no'} | "
                f"delivered={'no (recipient opted out)' if opted_out else 'yes'}"
            )
            return True
        logger.warning(f"Cloud interactive send failed ({response.status_code}), falling back to quick-button endpoint")
    except Exception as e:
        logger.warning(f"Cloud interactive send error: {e}, falling back to quick-button endpoint")

    # Fallback: Quick Button endpoint (text header only, no media).
    payload = {
        **_cred_username_pass(tenant_id, wa_id=contact_no),
        "number": contact_no,
        "headertype": "text",
        "headertext": " ",
        "bodytext": body_text,
        "footertext": footer_text or " ",
        "total_buttons": len(buttons),
        "buttons": buttons,
    }

    try:
        logger.info(f"API_REQUEST | url={QUICK_BUTTON_URL} | timeout=30 | payload_preview={str(payload)[:200]}")

        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            response = await client.post(QUICK_BUTTON_URL, json=payload)
            logger.info(f"API_RESPONSE | status={response.status_code} | body={response.text[:300]}")

            if response.status_code == 200:
                try:
                    update_session_outbound(contact_no)
                except Exception:
                    logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", contact_no)

                logger.info(f"BUTTON_MESSAGE_SENT | to={contact_no} | buttons={len(buttons)}")
                return True
            else:
                logger.error(f"BUTTON_MESSAGE_FAILED | to={contact_no} | status={response.status_code} | body={response.text[:300]}")
                return False

    except Exception as e:
        logger.error(f"BUTTON_MESSAGE_FAILED | to={contact_no} | error={e}")
        return False


# ============================================
# OLD API: LIST MENU SENDER (>3 options)
# ============================================

async def send_list_menu(
    contact_no: str,
    header_text: str,
    body_text: str,
    button_text: str,
    sections: List[dict],
    footer_text: str = None,
    tenant_id: str = None,
) -> bool:
    """
    Send list menu message using OLD API (>3 options support).

    Args:
        contact_no: WhatsApp number (with country code)
        header_text: Menu header/title text
        body_text: Menu body/description text
        button_text: Button text (e.g., "View Options")
        sections: List of section dicts with format:
            [{"title": "Section 1", "rows": [{"id": "1", "title": "Option 1", "description": "..."}, ...]}]
        footer_text: Optional footer text

    Returns:
        bool: True if successful, False otherwise

    Note:
        OLD API uses 'number' field instead of 'contact_no'.
        Use this for menus with more than 3 options that can't fit in interactive buttons.

    Example:
        sections = [{
            "title": "Products",
            "rows": [
                {"id": "1", "title": "Product A", "description": "Description A"},
                {"id": "2", "title": "Product B", "description": "Description B"}
            ]
        }]
        success = await send_list_menu("919876543210", "Our Products", "Browse below:", "View", sections)
    """
    tenant_id = _tenant_for_send(tenant_id, contact_no)
    if not sections or len(sections) == 0:
        logger.warning("No sections provided, cannot send list menu")
        return False

    # Normalize formatting + append the tenant's signature to the menu body text
    body_text = format_for_whatsapp(body_text, contact_no)
    if body_text and len(body_text) > 950:
        logger.info(f"LIST_MENU_SPLIT | to={contact_no} | chars={len(body_text)} | sending full text first")
        await send_text_message(contact_no, body_text, tenant_id=tenant_id)
        body_text = "Please select an option below:"

    # FIX: Transform sections structure to match OFFICIAL send2.digital API format
    # Based on official docs: sections use "title" and rows use "id", "title", "description"
    api_sections = []
    for section in sections:
        api_section = {
            "title": section.get("title", ""),  # API expects 'title'
            "rows": []
        }

        for row in section.get("rows", []):
            api_row = {
                "id": row.get("id", ""),
                "title": row.get("title", ""),
            }
            desc = str(row.get("description", "") or "").strip()
            if desc:
                api_row["description"] = desc
            api_section["rows"].append(api_row)

        api_sections.append(api_section)

    # FIX: Build payload with CORRECT send2.digital field names from official documentation
    payload = {
        **_cred_username_pass(tenant_id, wa_id=contact_no),  # API expects 'username' not 'user_name'
        "number": contact_no,
        "headertext": header_text or " ",  # ✅ non-empty required by send2
        "bodytext": body_text or " ",      # ✅ non-empty required by send2
        "footertext": footer_text or " ",  # ✅ non-empty required by send2
        "buttontext": button_text or "Menu",  # ✅ non-empty required by send2
        "total_number_section": len(api_sections),
        "total_rows": sum(len(section.get("rows", [])) for section in api_sections),
        "sections": api_sections         # ✅ Use sections with correct field names
    }

    try:
        # FIX: Use direct httpx call instead of _send_post_request to avoid double credential injection
        logger.info(f"API_REQUEST | url={LIST_MENU_URL} | timeout=30 | payload_preview={str(payload)[:200]}")
        logger.debug(f"FULL LIST_MENU_PAYLOAD: {json.dumps(payload, indent=2)}")  # DEBUG: Log full payload

        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            response = await client.post(LIST_MENU_URL, json=payload)
            logger.info(f"API_RESPONSE | status={response.status_code} | body={response.text[:300]}")

            if response.status_code == 200:
                try:
                    update_session_outbound(contact_no)
                except Exception:
                    logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", contact_no)

                logger.info(f"LIST_MENU_SENT | to={contact_no} | sections={len(api_sections)} | rows={sum(len(section.get('rows', [])) for section in api_sections)}")
                return True
            else:
                logger.error(f"LIST_MENU_FAILED | to={contact_no} | status={response.status_code} | body={response.text[:300]}")

                # DEBUG: Log detailed error information
                logger.error(f"FAILED_REQUEST_DETAILS | url={LIST_MENU_URL} | payload_keys={list(payload.keys())} | sections_count={len(api_sections)}")
                if api_sections and len(api_sections) > 0:
                    logger.error(f"FIRST_API_SECTION | {str(api_sections[0])[:300]}")

                return False

    except Exception as e:
        logger.error(f"LIST_MENU_FAILED | to={contact_no} | error={e}")
        return False


async def send_quick_button_message(
    number: str,
    header_text: str,
    body_text: str,
    footer_text: str,
    buttons: List[dict],
    tenant_id: str = None,
) -> bool:
    """
    Send interactive button message using OFFICIAL send2.digital Quick Button API.

    Args:
        number: WhatsApp number (with country code)
        header_text: Header text
        body_text: Main message body text
        footer_text: Footer text
        buttons: List of button objects with format:
            [{"type": "reply", "reply": {"id": "btn1", "title": "Button 1"}}, ...]

    Returns:
        bool: True if successful, False otherwise

    Note:
        Max 3 buttons allowed per message.
        Uses the official send2.digital session_msg_quickbtn endpoint.

    Example:
        buttons = [
            {"type": "reply", "reply": {"id": "download", "title": "Download"}},
            {"type": "reply", "reply": {"id": "cancel", "title": "Cancel"}}
        ]
        success = await send_quick_button_message("919876543210", "Header", "Body text", "Footer", buttons)
    """
    tenant_id = _tenant_for_send(tenant_id, number)
    if not buttons or len(buttons) == 0:
        logger.warning("No buttons provided, cannot send quick button message")
        return False

    if len(buttons) > 3:
        logger.warning(f"Too many buttons ({len(buttons)}), limiting to 3")
        buttons = buttons[:3]

    if body_text and len(body_text) > 950:
        logger.info(f"QUICK_BUTTON_SPLIT | to={number} | chars={len(body_text)} | sending full text first")
        await send_text_message(number, body_text, tenant_id=tenant_id)
        body_text = "Please select an option below:"

    # Build payload with OFFICIAL send2.digital field names.
    # NOTE: headertext and footertext must be NON-EMPTY strings, otherwise
    # send2.digital rejects the whole request with {"error":"INVALID PARAMETER"}.
    payload = {
        **_cred_username_pass(tenant_id, wa_id=number),
        "number": number,
        "headertype": "text",
        "headertext": header_text or " ",
        "bodytext": body_text,
        "footertext": footer_text or " ",
        "total_buttons": len(buttons),
        "buttons": buttons
    }

    try:
        logger.info(f"API_REQUEST | url={QUICK_BUTTON_URL} | timeout=30 | payload_preview={str(payload)[:200]}")
        logger.debug(f"FULL BUTTON_PAYLOAD: {json.dumps(payload, indent=2)}")

        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            response = await client.post(QUICK_BUTTON_URL, json=payload)
            logger.info(f"API_RESPONSE | status={response.status_code} | body={response.text[:300]}")

            if response.status_code == 200:
                try:
                    update_session_outbound(number)
                except Exception:
                    logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", number)

                logger.info(f"QUICK_BUTTON_SENT | to={number} | buttons={len(buttons)}")
                return True
            else:
                logger.error(f"QUICK_BUTTON_FAILED | to={number} | status={response.status_code} | body={response.text[:300]}")
                return False

    except Exception as e:
        logger.error(f"QUICK_BUTTON_FAILED | to={number} | error={e}")
        return False


# ============================================
# UTILITY FUNCTIONS
# ============================================

def _tenant_signature(wa_id: str = "") -> str:
    """The closing signature of the tenant that owns this conversation.

    Resolved from the tenant's profile (the per-tenant data layer), keyed by
    the recipient's WhatsApp number. The legacy env SIGNATURE is only a
    fallback for deployments with no profile layer at all; when a profile
    exists its value wins, including an empty one.
    """
    try:
        import sys as _sys
        from pathlib import Path as _Path

        root = str(_Path(__file__).resolve().parents[2])
        if root not in _sys.path:
            _sys.path.insert(0, root)

        from shared.tenancy import loader
        from shared.tenancy.resolver import resolve_tenant_for_user

        profile = loader.get_tenant_profile(resolve_tenant_for_user(wa_id))
        return profile.brand.signature
    except Exception:  # defensive: sending must never fail over branding
        return SIGNATURE or ""


def append_signature(text: str, wa_id: str = "") -> str:
    """Append the owning tenant's signature to a message unless already present."""
    signature = _tenant_signature(wa_id)
    if not signature:
        return text or ""
    text = text or ""
    if signature in text:
        return text
    return text.rstrip() + f"\n\n--- {signature}"


def normalize_whatsapp_formatting(text: str) -> str:
    """
    Normalize Markdown-ish emphasis, headers, links, and bullets so WhatsApp
    renders clean bold/italic (*bold* / _italic_) and clickable URLs instead of
    broken raw markdown syntax.
    """
    if not text:
        return text or ""

    # 1. Markdown headers (# Header, ## Subheading) -> WhatsApp bold (*Header*)
    text = re.sub(r"(?m)^#{1,6}\s*(.+?)\s*$", r"*\1*", text)

    # 2. Markdown links: [Title](https://...) -> Title: https://...
    def _link_repl(m):
        title = m.group(1).strip()
        url = m.group(2).strip()
        if not title or title.lower() == url.lower():
            return url
        return f"{title}: {url}"
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\)]+)\)", _link_repl, text)

    # 3. Bold + Italic: ***text*** / ___text___ -> *_text_*
    text = re.sub(r"\*\*\*(.+?)\*\*\*", r"*_\1_*", text)
    text = re.sub(r"___(.+?)___", r"*_\1_*", text)

    # 4. Bold: **text** / __text__ -> *text*
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"__(.+?)__", r"*\1*", text)

    # 5. Strikethrough: ~~text~~ -> ~text~
    text = re.sub(r"~~(.+?)~~", r"~\1~", text)

    # 6. Asterisk bullet points at line starts (* Item) -> • Item
    text = re.sub(r"(?m)^\*\s+", r"• ", text)

    return text


def format_for_whatsapp(text: str, wa_id: str = "") -> str:
    """Apply formatting normalization + the tenant's signature to a message body."""
    if not text:
        return ""
    text = normalize_whatsapp_formatting(text)
    return append_signature(text, wa_id)


def _send2_response_ok(resp) -> bool:
    """send2 often returns HTTP 200 with an error string body — treat those as failure."""
    if resp is None or resp.status_code != 200:
        return False

    body = (resp.text or "").strip()
    lower = body.lower()

    hard_fail = (
        "invalid message type",
        "opt out",
        "unable to send",
        '"success":false',
        '"success": false',
        "error",
        "failed",
    )

    # More lenient: only treat explicit failures as errors
    if any(m in lower for m in hard_fail):
        # Double-check that it's actually an error, not just containing these words
        explicit_errors = ("invalid message type", "opt out", "unable to send", "request failed")
        if any(e in lower for e in explicit_errors):
            return False

    try:
        data = resp.json()
        if isinstance(data, dict):
            # Only treat explicit success:false as failure
            if data.get("success") is False and not data.get("message"):
                return False
            # Treat explicit error status as failure
            if data.get("status") == "error" and data.get("message"):
                return False
            # Accept success:true or any other response
            if data.get("success") is True:
                return True
            # If we got valid JSON but unclear status, assume success for 200
            return True
    except (ValueError, TypeError):
        # deliberate: a non-JSON body is judged by the phrase checks below.
        logger.debug("SEND2_RESPONSE_PARSE_SKIPPED | non-JSON response body", exc_info=True)

    # plain error phrases (non-JSON) - be more specific
    if lower.startswith("we sorry") or lower.startswith("invalid ") or lower == "failed":
        return False

    # For HTTP 200 with no clear error, assume success
    return True


def resolve_public_media_url(media_url: str) -> Optional[str]:
    """
    Turn any stored media path into a URL under PUBLIC_BASE_URL (Cloudflare).

    PDFs and photos use the same origin from ``routing/.env``. Absolute URLs
    that still point at an old host but keep a backend media path are rebased
    onto the current PUBLIC_BASE_URL.

    Resolution order:
    1. Map local files under UPLOAD_DIR through PUBLIC_BASE_URL
    2. Rebase /uploaded_files (and related) paths onto PUBLIC_BASE_URL
    3. Leave unrelated external https URLs unchanged

    No third-party media host is contacted.
    """
    if not media_url:
        return None

    try:
        from services.media_host import public_url_for_local_path, rebase_public_url
    except ImportError:
        from backend.services.media_host import public_url_for_local_path, rebase_public_url

    from routing.config import UPLOAD_DIR

    local_path = None
    path_only = media_url
    if media_url.startswith(("http://", "https://")):
        try:
            from urllib.parse import urlparse
            path_only = urlparse(media_url).path or ""
        except Exception:
            path_only = media_url

    if path_only.startswith("/media/serve/"):
        parts = path_only.split("/")
        if len(parts) >= 5:
            subdir, stored_name = parts[3], parts[4]
            local_path = os.path.join(UPLOAD_DIR, subdir, stored_name)
    elif path_only.startswith("/uploaded_files/"):
        rel_sub = path_only[len("/uploaded_files/"):].lstrip("/\\")
        potential = os.path.join(UPLOAD_DIR, rel_sub)
        if os.path.isfile(potential):
            local_path = potential
    elif path_only.startswith("/api/uploads/chat/"):
        stored_name = path_only.rstrip("/").split("/")[-1]
        potential = os.path.join(UPLOAD_DIR, "chat_attachments", stored_name)
        if os.path.isfile(potential):
            local_path = potential
    elif os.path.isfile(media_url):
        local_path = media_url
    else:
        potential = os.path.join(UPLOAD_DIR, media_url.lstrip("/\\"))
        if os.path.isfile(potential):
            local_path = potential

    if local_path and os.path.isfile(local_path):
        mapped_url = public_url_for_local_path(local_path)
        if mapped_url:
            return mapped_url

    rebased = rebase_public_url(media_url)
    if rebased and rebased != media_url:
        return rebased
    if media_url.startswith(("http://", "https://")):
        return media_url
    return rebased


def _upload_image_file(file_path: str) -> Optional[str]:
    """Copy a local file into backend storage and return its backend URL."""
    try:
        with open(file_path, "rb") as f:
            file_bytes = f.read()
    except Exception as e:
        logger.error(f"upload_image: could not read {file_path}: {e}")
        return None

    name = os.path.basename(file_path)
    ext = os.path.splitext(name)[1].lower()
    subdir = "product_images" if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg") else "brochures"
    try:
        try:
            from services.media_host import upload_public_media, public_url_for_local_path
        except ImportError:
            from backend.services.media_host import upload_public_media, public_url_for_local_path
        # Prefer mapping a file already located below UPLOAD_DIR.
        mapped = public_url_for_local_path(file_path)
        if mapped:
            return mapped
        url = upload_public_media(file_bytes, name, subdir=subdir)
        if url:
            logger.info(f"upload_image: media_host -> {url}")
            return url
    except Exception as e:
        logger.error(f"upload_image: media_host failed: {e}")

    return None


# ============================================
# BACKWARD COMPATIBILITY WRAPPERS
# ============================================

# These functions maintain backward compatibility with existing code
# They map old function names to the new API functions

def send_whatsapp_message(to, text, message_type="text", tenant_id=None):
    """Legacy wrapper - maps to routing.whatsapp (text + media)."""
    tenant_id = _tenant_for_send(tenant_id, to)
    mt = (message_type or "text").lower().strip()
    if mt != "text":
        try:
            from routing.whatsapp import send_whatsapp_message as routing_send
            url = text
            if mt in ("image", "document", "video", "audio"):
                resolved = resolve_public_media_url(str(text or ""))
                if resolved:
                    url = resolved
            logger.info(f"OUTGOING (LEGACY MEDIA) | to={to} | type={mt} | url={str(url)[:120]}")
            return routing_send(to, url, msg_type=mt, tenant_id=tenant_id)
        except Exception as e:
            logger.error(f"legacy media send failed: {e}")
            return False
    # This is kept for synchronous compatibility
    import asyncio
    import threading

    def run_async():
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(send_text_message(to, text, tenant_id=tenant_id))
        finally:
            loop.close()

    # FIX: Check if event loop is running correctly
    try:
        loop = asyncio.get_event_loop()
        is_running = loop.is_running()
    except RuntimeError:
        # No event loop exists
        is_running = False

    if is_running:
        # If we're in an async context, we can't use run_until_complete
        # Fall back to sync implementation
        text = format_for_whatsapp(text, to)
        payload = {
            **_cred_user_pass(tenant_id, wa_id=to),
            "contact_no": to,
            "message_type": "text",
            "message": text,
        }

        msg_preview = text[:100] + "..." if len(str(text)) > 100 else text
        logger.info(f"OUTGOING (LEGACY) | to={to} | type=text | msg={msg_preview}")

        return _send_whatsapp_sync(to, payload, "text")
    else:
        # Run in background thread
        thread = threading.Thread(target=run_async, daemon=True)
        thread.start()
        return True


def _send_whatsapp_sync(to, payload, message_type):
    """Legacy synchronous sender for backward compatibility."""
    timeout_val = 120 if message_type in ("document", "image", "video", "audio") else 30
    try:
        resp = httpx.post(SEND2_SESSION_SEND_URL, json=payload, timeout=timeout_val)
        ok = _send2_response_ok(resp)
        logger.info(
            f"OUTGOING_RESULT | to={to} | status={resp.status_code} | ok={ok} | resp={resp.text[:200]}"
        )
        if ok:
            try:
                update_session_outbound(to)
            except Exception:
                logger.exception("SESSION_OUTBOUND_UPDATE_FAILED | to=%s", to)
        return ok
    except Exception as e:
        logger.error(f"OUTGOING_FAILED | to={to} | error={e}")
        return False


def send_image(to: str, media_url: str) -> bool:
    """Send image directly via WhatsApp API (routing/send2)."""
    try:
        from routing.whatsapp import send_whatsapp_message as routing_send, _resolve_media_url
        resolved = resolve_public_media_url(media_url) or _resolve_media_url(media_url)
        logger.info(f"SEND_IMAGE | to={to} | url={resolved}")
        return routing_send(to, resolved, msg_type="image")
    except Exception as e:
        logger.error(f"send_image failed: {e}")
        return False


def send_video(to: str, video_url: str) -> bool:
    """Send video directly via WhatsApp API (routing/send2)."""
    try:
        from routing.whatsapp import send_whatsapp_message as routing_send, _resolve_media_url
        resolved = resolve_public_media_url(video_url) or _resolve_media_url(video_url)
        logger.info(f"SEND_VIDEO | to={to} | url={resolved}")
        return routing_send(to, resolved, msg_type="video")
    except Exception as e:
        logger.error(f"send_video failed: {e}")
        return False


def send_audio(to: str, audio_url: str) -> bool:
    """Send audio directly via WhatsApp API (routing/send2)."""
    try:
        from routing.whatsapp import send_whatsapp_message as routing_send, _resolve_media_url
        resolved = resolve_public_media_url(audio_url) or _resolve_media_url(audio_url)
        logger.info(f"SEND_AUDIO | to={to} | url={resolved}")
        return routing_send(to, resolved, msg_type="audio")
    except Exception as e:
        logger.error(f"send_audio failed: {e}")
        return False


def send_document(
    to: str, doc_url: str, filename: str = None, tenant_id: str = None,
) -> bool:
    """Send document (PDF) directly via WhatsApp API."""
    try:
        from routing.whatsapp import send_whatsapp_message, _resolve_media_url
        resolved = resolve_public_media_url(doc_url) or _resolve_media_url(doc_url)
        logger.info(f"SEND_DOCUMENT | to={to} | filename={filename} | url={resolved}")
        return send_whatsapp_message(
            to, resolved, msg_type="document", tenant_id=tenant_id,
        )
    except Exception as e:
        logger.error(f"send_document failed: {e}")
        return False


def send_sticker(to: str, sticker_url: str) -> bool:
    """Legacy wrapper — direct media sends are disabled for the bot."""
    logger.info(f"MEDIA_SEND_DISABLED | to={to} | type=sticker | url={str(sticker_url)[:120]}")
    return False


def send_interactive_buttons(
    to: str,
    body_text: str,
    buttons: List[Dict],
    header_text: Optional[str] = None,
    footer_text: Optional[str] = None,
    header_media: Optional[Dict] = None,
    tenant_id: str = None,
) -> bool:
    """Legacy wrapper - maps to NEW API send_button_message."""
    import asyncio

    # Convert old button format to new format if needed
    normalized_buttons = []
    tenant_id = _tenant_for_send(tenant_id, to)
    for btn in buttons[:3]:  # Max 3 buttons
        if isinstance(btn, dict):
            if btn.get("type") == "reply" and "reply" in btn:
                reply = btn["reply"]
                normalized_buttons.append(build_button(id=reply.get("id"), title=reply.get("title")))
            elif btn.get("id") and btn.get("title"):
                # Simple format
                normalized_buttons.append(build_button(id=btn["id"], title=btn["title"]))

    try:
        loop = asyncio.get_event_loop()
        # FIX: Check if loop is running correctly
        try:
            is_running = loop.is_running()
        except RuntimeError:
            is_running = False

        if is_running:
            asyncio.create_task(send_button_message(
                to, body_text, normalized_buttons, header_media, footer_text,
                tenant_id=tenant_id,
            ))
            return True
        else:
            return loop.run_until_complete(send_button_message(
                to, body_text, normalized_buttons, header_media, footer_text,
                tenant_id=tenant_id,
            ))
    except:
        # Fallback to numbered text
        logger.warning(f"BUTTON_MESSAGE_FALLBACK | to={to} | using text format")
        rows = []
        for btn in normalized_buttons[:10]:
            reply = btn.get("reply") or {}
            rows.append({"id": reply.get("id", ""), "title": reply.get("title", "")})
        sections = [{"title": header_text or "Options", "rows": rows}]
        return _send_list_as_text_fallback(to, body_text, sections, footer_text=footer_text or "Reply with a number", store_options=True, tenant_id=tenant_id)


def send_interactive_list(
    to: str,
    body_text: str,
    button_text: str,
    sections: List[Dict],
    header_text: Optional[str] = None,
    footer_text: Optional[str] = None,
    tenant_id: str = None,
) -> bool:
    """Legacy wrapper - maps to OLD API send_list_menu."""
    import asyncio
    tenant_id = _tenant_for_send(tenant_id, to)

    try:
        loop = asyncio.get_event_loop()
        # FIX: Check if loop is running correctly
        try:
            is_running = loop.is_running()
        except RuntimeError:
            is_running = False

        if is_running:
            asyncio.create_task(send_list_menu(
                to, header_text or "", body_text, button_text, sections, footer_text,
                tenant_id=tenant_id,
            ))
            return True
        else:
            return loop.run_until_complete(send_list_menu(
                to, header_text or "", body_text, button_text, sections, footer_text,
                tenant_id=tenant_id,
            ))
    except:
        # Fallback to text format
        logger.warning(f"LIST_MENU_FALLBACK | to={to} | using text format")
        return _send_list_as_text_fallback(to, body_text, sections or [], footer_text=footer_text, store_options=True, tenant_id=tenant_id)


def _send_list_as_text_fallback(
    to: str,
    body_text: str,
    sections: List[Dict],
    footer_text: Optional[str] = None,
    store_options: bool = True,
    tenant_id: str = None,
) -> bool:
    """Numbered text menu + store option map so user can reply 1, 2, 3..."""
    text = (body_text or "").rstrip() + "\n\n"
    options = []
    count = 0
    for sec in sections[:8]:
        if sec.get("title"):
            text += f"*{sec['title']}*\n"
        for row in sec.get("rows", [])[:10]:
            count += 1
            row_id = row.get("id", "") or f"opt_{count}"
            title = (row.get("title") or "").strip() or f"Option {count}"
            desc = (row.get("description") or "").strip()
            text += f"{count}. {title}"
            if desc:
                text += f" - {desc[:60]}"
            text += "\n"
            options.append({"n": count, "id": row_id, "title": title})
            if count >= 20:
                break
        if count >= 20:
            break
    if count == 0:
        text += "_No options available._\n"
    else:
        text += f"\nReply with a number (*1*-*{count}*)"
    if footer_text:
        text += f"\n_{footer_text}_"

    if store_options and options:
        try:
            from kb.database import update_user_context
            update_user_context(to, {"pending_options": options})
        except Exception as e:
            logger.warning(f"Failed to store pending menu options for {to}: {e}")

    return send_whatsapp_message(to, text, tenant_id=tenant_id)


# ============================================
# REMAINING LEGACY FUNCTIONS (Kept for compatibility)
# ============================================

# Functions below are kept from the original implementation for backward compatibility
# They handle menus, incoming messages, media operations, etc.

def _build_product_message(product: dict) -> str:
    """Build the text message for a product with emojis and bold formatting."""
    name = product.get("name", "")
    desc = product.get("short_description") or product.get("description", "")
    price = product.get("price", "")
    mrp = product.get("mrp", "")
    moq = product.get("moq", "")
    unit = product.get("unit", "")
    category = product.get("category", "")

    lines = [f"📦 *{name}*"]
    if category:
        lines.append(f"🏷️ Category: {category}")
    if desc:
        lines.append(f"\n📝 {desc}")
    if price:
        lines.append(f"\n💰 *Price: ₹{price}*" + (f" / {unit}" if unit else ""))
    if mrp and mrp != price:
        lines.append(f"~MRP: ₹{mrp}~")
    if moq:
        lines.append(f"🛍️ Min Order: {moq}")
    return "\n".join(lines)


def send_product_with_image(to: str, product: dict) -> bool:
    """Send product as a single interactive button message with image header.

    Payload shape matches the send2.digital session-msg-send interactive API:
    {
        "message_type": "interactive",
        "interactive": {
            "type": "button",
            "header": {"type": "image", "image": {"link": "..."}},
            "body":   {"text": "..."},
            "footer": {"text": "..."},
            "action": {"buttons": [...]}
        }
    }
    """
    media_url = product.get("media_url")
    product_id = product.get("id", "")
    name = product.get("name", "Product")

    body_text = _build_product_message(product)
    if not body_text:
        body_text = name

    buttons = []
    if product_id:
        buttons.append(build_button(id=f"b2c_add_cart_{product_id}", title="🛒 Add to Cart"))
    buttons.append(build_button(id="b2c_products", title="📦 View Products"))
    buttons.append(build_button(id="main_menu", title="🏠 Main Menu"))

    header_media = None
    if media_url:
        header_media = {"type": "image", "image": {"link": media_url}}

    return send_interactive_buttons(
        to=to,
        body_text=body_text,
        buttons=buttons[:3],
        header_media=header_media,
        footer_text="Reply with a number or tap a button",
    )


def send_with_main_menu_fallback(
    to: str,
    text: str,
    include_menu_button: bool = True,
) -> bool:
    """Send text; append menu hint (send2 has no native buttons)."""
    if not include_menu_button:
        return send_whatsapp_message(to, text)
    footer = "\n\n_Reply *menu* for Main Menu_"
    return send_whatsapp_message(to, (text or "").rstrip() + footer)


def send_main_menu(to: str, tenant_id: str = None) -> bool:
    """Send main menu as numbered text (send2 has no interactive lists)."""
    from kb.services.menu_router import build_main_menu_list, set_state, UserState

    tenant_id = _tenant_for_send(tenant_id, to)
    menu_config = build_main_menu_list(to)
    set_state(to, UserState.MAIN_MENU)

    return send_interactive_list(
        to=to,
        body_text=menu_config.get("body", f"Welcome to {BUSINESS_NAME}!"),
        button_text=menu_config.get("button", "Main Menu"),
        sections=menu_config.get("sections", []),
        header_text=menu_config.get("header", BUSINESS_NAME),
        footer_text=menu_config.get("footer", "Type menu anytime to return here"),
        tenant_id=tenant_id,
    )


def fetch_incoming_messages(from_date, to_date):
    payload = {
        **_cred_username_pass(),
        "from_date": from_date,
        "to_date": to_date,
    }
    headers = {"Content-Type": "application/json"}
    try:
        resp = httpx.post(SEND2_INCOMING_URL, json=payload, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else []
        if isinstance(data, dict):
            data = [data]
        return data
    except Exception as e:
        logger.error(f"fetch_incoming_messages failed: {e}")
        return []


def store_incoming_messages(messages):
    stored = 0
    repo = _mongo_repo("incoming_messages")
    for msg in messages:
        msg_id = msg.get("messageid") or msg.get("message_id") or msg.get("id")
        number = msg.get("Number") or msg.get("number") or ""
        message = msg.get("Message") or msg.get("message") or ""
        status = msg.get("status") or "received"
        try:
            if not msg_id or repo.find_one({"message_id": msg_id}):
                continue
            try:
                from shared.tenancy.resolver import resolve_tenant_for_user
                _tenant = resolve_tenant_for_user(number)
            except Exception:
                _tenant = None
            repo.insert({
                "message_id": msg_id,
                "number": number,
                "message": message,
                "status": status,
                "raw_payload": json.dumps(msg),
                "tenant_id": _tenant,
            })
            stored += 1
        except Exception as e:
            logger.error(f"store_incoming_messages insert error: {e}")
    return stored


def download_media(media_id: str, mime_type: str = None) -> str:
    """Download media from send2.digital and extract text via OCR if image."""
    try:
        resp = httpx.get(
            f"{SEND2_MEDIA_URL}/{media_id}",
            auth=_send2_login(),
            timeout=30,
            stream=True,
        )
        if resp.status_code != 200:
            logger.error(f"Media download failed: {resp.status_code} {resp.text[:200]}")
            return ""

        content_type = resp.headers.get("content-type", mime_type or "")

        if "image" in content_type:
            # Save to temp file for OCR
            import tempfile
            import os
            with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tmp:
                for chunk in resp.iter_content(chunk_size=8192):
                    tmp.write(chunk)
                tmp_path = tmp.name
            try:
                import pytesseract
                from PIL import Image
                img = Image.open(tmp_path)
                text = pytesseract.image_to_string(img)
                return text.strip() if text else "[OCR: No text found]"
            except Exception as e:
                logger.error(f"OCR failed: {e}")
                return "[Image received - OCR unavailable]"
            finally:
                try:
                    os.unlink(tmp_path)
                except:
                    # deliberate: temp-file cleanup in a finally block.
                    logger.debug("TEMP_FILE_REMOVE_SKIPPED | path=%s", tmp_path, exc_info=True)

        elif "pdf" in content_type:
            # Save to temp and extract text
            import tempfile
            import os
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                for chunk in resp.iter_content(chunk_size=8192):
                    tmp.write(chunk)
                tmp_path = tmp.name
            try:
                from pypdf import PdfReader
                reader = PdfReader(tmp_path)
                texts = []
                for page in reader.pages:
                    t = page.extract_text()
                    if t:
                        texts.append(t)
                return "\n".join(texts)[:5000]
            except Exception as e:
                logger.error(f"PDF extract failed: {e}")
                return "[PDF received - text extraction unavailable]"
            finally:
                try:
                    os.unlink(tmp_path)
                except:
                    # deliberate: temp-file cleanup in a finally block.
                    logger.debug("TEMP_FILE_REMOVE_SKIPPED | path=%s", tmp_path, exc_info=True)

        return f"[Media received: {content_type}]"

    except Exception as e:
        logger.error(f"download_media failed: {e}")
        return ""


def _fetch_all_categories() -> list:
    """Get all unique categories from products and faq_dataset."""
    from database import list_products
    categories = set()
    for p in list_products(active_only=True, limit=500):
        if p.get("category"):
            categories.add(p["category"])
    for r in _mongo_repo("faq_dataset").find_all({}, limit=None):
        if r.get("category"):
            categories.add(r["category"])
        elif r.get("source_file"):
            categories.add(r["source_file"])
    return sorted(categories)


def _fetch_items_from_category(
    category: str, limit: int = 10, tenant_id: str | None = None,
) -> list:
    """Fetch items from any category across products and faq (tenant-scoped)."""
    from database import list_products
    items = []
    for p in list_products(
        category=category, active_only=True, limit=limit, tenant_id=tenant_id,
    ):
        items.append({
            "id": f"prod_{p.get('id')}",
            "title": p.get("name"),
            "description": (p.get("short_description") or "")[:50],
            "media_url": p.get("media_url"),
            "type": "product",
            "price": p.get("price"),
        })
    faq_flt: dict = {"source_file": category}
    if tenant_id:
        try:
            from db.products import _resolve_tenant_ids
            ids = [str(x) for x in _resolve_tenant_ids(tenant_id) if x is not None and str(x).strip()]
        except Exception:
            ids = [str(tenant_id)]
        if ids:
            faq_flt["tenant_id"] = {"$in": ids}
    faq_rows = _mongo_repo("faq_dataset").find(
        faq_flt, sort=[("id", 1)], limit=limit,
    )
    for r in faq_rows:
        items.append({
            "id": f"faq_{r.get('id')}",
            "title": r.get("source_file") or "FAQ",
            "description": (r.get("content") or "")[:80],
            "answer": r.get("content"),
            "type": "faq",
        })
    return items


def _fetch_faq_by_keyword(keyword: str, limit: int = 5) -> list:
    """Search FAQ dataset for keyword matches."""
    from db.search import search_faq_db
    rows = search_faq_db(keyword, limit=limit)
    results = []
    for r in rows:
        content = r.get("content") or ""
        results.append({
            "id": f"faq_{r.get('id')}",
            "title": r.get("source_file") or "FAQ",
            "description": content[:80],
            "answer": content,
            "type": "faq",
        })
    return results


def _fetch_banner_images(tenant_id: str | None = None) -> list:
    """Get banner images from products with category='banner' (tenant-scoped)."""
    from database import list_products
    banners = []
    for p in list_products(
        category="banner", active_only=True, limit=3, tenant_id=tenant_id,
    ):
        if p.get("media_url"):
            banners.append({
                "id": p.get("id"),
                "name": p.get("name"),
                "url": p.get("media_url"),
                "media_type": p.get("media_type"),
            })
    return banners


def _handle_menu_selection(wa_id: str, selected_id: str, selected_title: str) -> bool:
    """Handle any menu selection universally — product, FAQ, KB article."""
    from kb.database import get_product, list_products as _list_products
    import re

    # New button-based menu IDs
    if selected_id in ("menu_how_to_reach", "how_to_reach") or (
        selected_title and selected_title.strip().lower() in ("how to reach", "directions", "location")
    ):
        try:
            from routing.whatsapp import send_whatsapp_location
            from services.location_sender import brand_location_payload

            meta = brand_location_payload(wa_id=wa_id)
            return bool(
                send_whatsapp_location(
                    wa_id,
                    meta.get("message") or "Here is our location.",
                    tenant_id=meta.get("tenant_id"),
                    latitude=meta.get("latitude"),
                    longitude=meta.get("longitude"),
                    name=meta.get("name") or None,
                    address=meta.get("address") or None,
                )
            )
        except Exception as e:
            logger.error("MENU_LOCATION_SEND_FAILED | to=%s | error=%s", wa_id, e)
            return False
    if selected_id in ("menu_catalogue", "menu_catalog", "menu_brochure"):
        try:
            from shared.tenancy.resolver import resolve_effective_tenant_id
            tid = resolve_effective_tenant_id(wa_id=wa_id)
        except Exception:
            tid = None
        return send_catalogue_pdf(wa_id, tenant_id=tid)
    if selected_id == "menu_browse":
        return send_products_by_category(wa_id)
    if selected_id == "menu_products":
        return send_products_by_category(wa_id)
    if selected_id.startswith("menu_cat_"):
        cat = selected_id.replace("menu_cat_", "")
        return send_category_menu(wa_id, cat)
    if selected_id == "menu_faq":
        faq_items = _fetch_items_from_category("faq", limit=8)
        if not faq_items:
            all_cats = _fetch_all_categories()
            faq_items = []
            for cat in all_cats[:3]:
                faq_items.extend(_fetch_items_from_category(cat, limit=3))
        if faq_items:
            rows = [{"id": f["id"], "title": f["title"], "description": f["description"]} for f in faq_items[:10]]
            return send_interactive_list(
                to=wa_id,
                header_text="FAQ / Help",
                body_text="Choose a topic:",
                button_text="Topics",
                sections=[{"title": "Frequently Asked", "rows": rows}],
            )
        return send_whatsapp_message(wa_id, "Ask me anything and I'll help!")

    # Extract ID from "[ID:xxx]" pattern in text (from interactive replies)
    if not selected_id or not selected_id.startswith(("product_", "cat_prod_", "prod_", "faq_", "kb_")):
        match = re.search(r"\[ID:([^\]]+)\]", selected_title)
        if match:
            selected_id = match.group(1)

    # Plain text menu commands (user typed "products", "faq", etc.)
    text_lower = selected_title.lower().strip()
    if text_lower in ("catalogue", "catalog", "product catalogue", "product catalog", "pdf", "catalogue pdf", "catalog pdf", "brochure", "brochure pdf"):
        try:
            from shared.tenancy.resolver import resolve_effective_tenant_id
            tid = resolve_effective_tenant_id(wa_id=wa_id)
        except Exception:
            tid = None
        return send_catalogue_pdf(wa_id, tenant_id=tid)
    if text_lower in ("products", "product", "browse products", "browse"):
        return send_products_by_category(wa_id)
    if text_lower in ("faq", "help", "faqs"):
        return _handle_menu_selection(wa_id, "menu_faq", "")
    if text_lower in ("menu", "start", "hi", "hello", "hey"):
        return send_menu(wa_id)

    if selected_id.startswith("product_") or selected_id.startswith("cat_prod_") or selected_id.startswith("prod_"):
        try:
            product_id = int(
                selected_id.replace("product_", "").replace("cat_prod_", "").replace("prod_", "")
            )
            product = get_product(product_id)
            if product:
                send_product_with_image(wa_id, product)
                return True
        except ValueError:
            # deliberate: the selection id is not a product id — the caller
            # tries the next selection kind.
            logger.debug("MENU_SELECTION_ID_PARSE_SKIPPED | kind=product id=%s", selected_id, exc_info=True)

    elif selected_id.startswith("faq_"):
        try:
            faq_id = int(selected_id.replace("faq_", ""))
            row = _mongo_repo("faq_dataset").find_one({"id": faq_id})
            if row:
                send_whatsapp_message(
                    wa_id,
                    f"*{row.get('source_file') or 'FAQ'}*\n\n{(row.get('content') or '')[:3500]}",
                )
                return True
        except ValueError:
            # deliberate: the selection id is not a FAQ id — the caller tries
            # the next selection kind.
            logger.debug("MENU_SELECTION_ID_PARSE_SKIPPED | kind=faq id=%s", selected_id, exc_info=True)

    elif selected_id.startswith("kb_"):
        try:
            kb_id = int(selected_id.replace("kb_", ""))
            row = _mongo_repo("knowledge_base").find_one({"id": kb_id})
            if row:
                send_whatsapp_message(
                    wa_id,
                    f"*{row.get('title')}*\n\n{(row.get('content') or '')[:3500]}",
                )
                return True
        except ValueError:
            # deliberate: the selection id is not a KB id — the caller tries
            # the next selection kind.
            logger.debug("MENU_SELECTION_ID_PARSE_SKIPPED | kind=kb id=%s", selected_id, exc_info=True)

    # Keyword search fallback
    keyword = selected_title.lower().strip()
    faq_results = _fetch_faq_by_keyword(keyword, limit=1)
    if faq_results:
        faq = faq_results[0]
        send_whatsapp_message(wa_id, f"*{faq['title']}*\n\n{faq['answer']}")
        return True

    return False


def send_menu(to: str) -> bool:
    from kb.database import list_products as _list_products

    banner_imgs = _fetch_banner_images()
    if banner_imgs and banner_imgs[0].get("url"):
        send_image(to, banner_imgs[0]["url"])

    buttons = []
    categories = _fetch_all_categories()

    has_catalogue = any(
        p.get("media_url")
        for p in _list_products(category="catalogue", limit=5)
    )

    has_products = bool(_list_products(limit=1))

    if has_catalogue:
        buttons.append({"type": "reply", "reply": {"id": "menu_catalogue", "title": "Brochure"}})
    elif has_products:
        buttons.append({"type": "reply", "reply": {"id": "menu_browse", "title": "Browse Products"}})

    other_cats = [c for c in categories if c not in ("products", "catalogue", "general")]
    for cat in other_cats[:1]:
        buttons.append({"type": "reply", "reply": {"id": f"menu_cat_{cat}", "title": cat.title()}})

    buttons.append({"type": "reply", "reply": {"id": "menu_faq", "title": "FAQ / Help"}})

    if not buttons:
        return send_whatsapp_message(to, WELCOME_MESSAGE)

    try:
        from services.menu_service import resolve_menu_header
        header_text = resolve_menu_header(to)
    except Exception:
        header_text = MENU_HEADER
    return send_interactive_buttons(
        to=to,
        header_text=header_text,
        body_text=MENU_BODY,
        buttons=buttons[:3],
        footer_text=MENU_FOOTER,
    )


def send_category_menu(to: str, category: str) -> bool:
    """Send items from a specific category using native WhatsApp interactive list."""
    items = _fetch_items_from_category(category, limit=8)
    if not items:
        return send_whatsapp_message(to, f"No items in '{category}' yet.")

    # Send first image as header visual
    for item in items:
        if item.get("media_url"):
            send_image(to, item["media_url"])
            break

    # Build list sections
    rows = []
    for item in items:
        rows.append({
            "id": item["id"],
            "title": item["title"][:24],
            "description": (item.get("description", "") or "")[:72],
        })

    return send_interactive_list(
        to=to,
        header_text=f"{category.title()}",
        body_text=f"Choose an item from {category}:",
        button_text="View Items",
        sections=[{"title": category.title(), "rows": rows[:10]}],
        footer_text=f"{len(rows)} items available",
    )


def send_products_by_category(to: str, tenant_id: str | None = None) -> bool:
    from kb.database import list_products as _list_products

    tid = _tenant_for_send(tenant_id, to)
    categories = sorted({
        p["category"] for p in _list_products(
            active_only=True, limit=500, tenant_id=tid,
        )
        if p.get("category")
    })

    if not categories:
        return send_whatsapp_message(
            to,
            "No products available yet for this brand. Check back soon!",
            tenant_id=tid,
        )

    banner_imgs = _fetch_banner_images(tenant_id=tid)
    if banner_imgs and banner_imgs[0].get("url"):
        send_image(to, banner_imgs[0]["url"])

    sections = []
    for cat in categories[:5]:
        items = _fetch_items_from_category(cat, limit=10, tenant_id=tid)
        product_items = [i for i in items if i.get("type") == "product"]
        if product_items:
            cat_rows = []
            for item in product_items:
                cat_rows.append({
                    "id": item["id"],
                    "title": item["title"][:24],
                    "description": (item.get("description", "") or "")[:72],
                })
            sections.append({"title": cat.title(), "rows": cat_rows})

    if not sections:
        return send_whatsapp_message(
            to,
            "No products available yet for this brand. Check back soon!",
            tenant_id=tid,
        )

    return send_interactive_list(
        to=to,
        header_text="Our Products",
        body_text="Browse our product range by category:",
        button_text="View Products",
        sections=sections,
        footer_text=f"{len(categories)} categories available",
        tenant_id=tid,
    )


def _get_admin_document(module: str, default_filename: str, tenant_id: str = None) -> dict | None:
    try:
        repo = _mongo_repo("admin_files")
        flt: dict = {"module": module}
        if tenant_id:
            try:
                from db.products import _resolve_tenant_ids

                ids = [str(x) for x in _resolve_tenant_ids(tenant_id) if x is not None and str(x).strip() != ""]
            except Exception:
                ids = [str(tenant_id)]
            raw = str(tenant_id).strip()
            if raw and raw not in ids:
                ids.append(raw)
            if not ids:
                ids = [str(tenant_id)]
            flt["tenant_id"] = {"$in": ids}
        else:
            flt["$or"] = [{"tenant_id": None}, {"tenant_id": ""}]
        rows = repo.find(
            flt,
            sort=[("created_at", -1), ("id", -1)],
            limit=1,
        )
        row = rows[0] if rows else None
        if row:
            name = row.get("name") or default_filename
            url = row.get("url") or ""
            file_path = row.get("file_path") or ""
            if url.startswith(("http://", "https://")):
                return {"url": url, "filename": name}
            if file_path and os.path.isfile(file_path):
                resolved = resolve_public_media_url(file_path)
                if resolved:
                    return {"url": resolved, "filename": name}
    except Exception as e:
        logger.warning(f"admin document lookup failed for {module}: {e}")
    return None


def get_catalogue_doc(tenant_id: str = None) -> dict | None:
    """Resolve the tenant-owned catalogue document without crossing tenants."""
    if tenant_id:
        try:
            from shared.tenancy.loader import get_tenant_profile

            # tenant_id is a tenant key — do not resolve it as a WhatsApp user id.
            profile = get_tenant_profile(tenant_id)
            url = (profile.notifications.brochure_url or "").strip()
            if url:
                return {
                    "url": url,
                    "filename": profile.notifications.brochure_label or "Service Brochure.pdf",
                }
        except Exception as exc:
            logger.warning(f"tenant brochure profile lookup failed for {tenant_id}: {exc}")

    doc = _get_admin_document("catalogue", "Product Brochure.pdf", tenant_id=tenant_id)
    if doc:
        return doc

    # Only the legacy, non-tenant deployment may use the process-global URL.
    if tenant_id:
        return None
    from routing.config import CATALOGUE_PDF_URL, CATALOGUE_PDF_FILENAME
    return {"url": CATALOGUE_PDF_URL, "filename": CATALOGUE_PDF_FILENAME}

def get_new_arrivals_doc() -> dict | None:
    return _get_admin_document("new_arrival", "New Releases.pdf")


def send_catalogue_pdf(to: str, tenant_id: str = None) -> bool:
    """Send the product catalogue PDF as an interactive document + button."""
    doc = get_catalogue_doc(tenant_id=tenant_id)
    if not doc or not doc.get("url"):
        return False
    from routing.config import (
        CATALOGUE_BUTTON_ID,
        CATALOGUE_BUTTON_TITLE,
        CATALOGUE_BODY_TEXT,
    )
    header_media = {
        "type": "document",
        "document": {"link": doc["url"], "filename": doc["filename"]},
    }
    button = build_button(id=CATALOGUE_BUTTON_ID, title=CATALOGUE_BUTTON_TITLE)
    return send_interactive_buttons(
        to=to,
        body_text=CATALOGUE_BODY_TEXT,
        buttons=[button],
        header_media=header_media,
        footer_text=" ",
    )


def send_new_arrivals_pdf(to: str) -> bool:
    doc = get_new_arrivals_doc()
    if not doc:
        return False
    header_media = {
        "type": "document",
        "document": {"link": doc["url"], "filename": doc["filename"]},
    }
    button = build_button(id="main_menu", title="Main Menu")
    return send_interactive_buttons(
        to=to,
        body_text="Here are our latest new releases.",
        buttons=[button],
        header_media=header_media,
        footer_text=" ",
    )


def mark_as_read(to: str, message_id: str) -> bool:
    payload = {
        **_cred_username_pass(wa_id=to),
        "number": to,
        "message_type": "read",
        "message_id": message_id,
        "status": "read",
    }
    logger.info(f"MARK_READ | to={to} | msg_id={message_id}")
    try:
        resp = httpx.post(SEND2_SESSION_MSG_URL, json=payload, timeout=15)
        return resp.status_code == 200
    except Exception as e:
        logger.error(f"mark_as_read failed: {e}")
        return False


def send_typing_indicator(to: str) -> bool:
    payload = {
        **_cred_username_pass(wa_id=to),
        "number": to,
        "message_type": "typing",
    }
    try:
        resp = httpx.post(SEND2_SESSION_MSG_URL, json=payload, timeout=10)
        return resp.status_code == 200
    except Exception as e:
        logger.debug(f"send_typing_indicator failed (non-critical): {e}")
        return False


def transcribe_voice(media_id: str, mime_type: str = "audio/ogg") -> str:
    try:
        resp = httpx.get(
            f"{SEND2_MEDIA_URL}/{media_id}",
            auth=_send2_login(),
            timeout=30,
            stream=True,
        )
        if resp.status_code != 200:
            logger.error(f"Voice download failed: {resp.status_code}")
            return "[Voice message - could not download]"

        import tempfile
        import os
        ext = ".ogg" if "ogg" in mime_type else ".mp3"
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            for chunk in resp.iter_content(chunk_size=8192):
                tmp.write(chunk)
            tmp_path = tmp.name
        try:
            grok_key = os.getenv("GROK_API_KEY")
            if not grok_key:
                return "[Voice message - transcription requires GROK_API_KEY]"

            with open(tmp_path, "rb") as f:
                whisper_resp = httpx.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {grok_key}"},
                    files={"file": (os.path.basename(tmp_path), f, mime_type)},
                    data={"model": "whisper-large-v3-turbo", "response_format": "text"},
                    timeout=60,
                )
            if whisper_resp.status_code == 200:
                text = whisper_resp.text.strip()
                logger.info(f"Voice transcribed: {text[:100]}")
                return text
            else:
                logger.error(f"Whisper failed: {whisper_resp.status_code} {whisper_resp.text[:200]}")
                return "[Voice message - transcription failed]"
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                # deliberate: temp-file cleanup in a finally block.
                logger.debug("TEMP_FILE_REMOVE_SKIPPED | path=%s", tmp_path, exc_info=True)
    except Exception as e:
        logger.error(f"transcribe_voice failed: {e}")
        return "[Voice message - error]"


def send_whatsapp_flow(
    to: str,
    flow_id: str,
    flow_token: str,
    header_text: str = "",
    body_text: str = "",
    footer_text: str = "",
    button_text: str = "Open",
    tenant_id: str = None,
) -> bool:
    interactive = {
        "type": "flow",
        "body": {"text": body_text or "Please fill out this form:"},
        "action": {
            "name": "flow",
            "parameters": {
                "flow_message_version": "3",
                "flow_token": flow_token,
                "flow_id": flow_id,
                "flow_cta": button_text,
                "flow_action": "navigate",
                "flow_action_payload": {"screen": "INITIAL"},
            },
        },
    }
    if header_text:
        interactive["header"] = {"type": "text", "text": header_text}
    if footer_text:
        interactive["footer"] = {"text": footer_text}

    payload = {
        **_cred_username_pass(tenant_id, wa_id=to),
        "number": to,
        "message_type": "interactive",
        "message": interactive,
    }

    logger.info(f"OUTGOING | to={to} | type=flow | flow_id={flow_id}")
    try:
        resp = httpx.post(SEND2_SESSION_MSG_URL, json=payload, timeout=30)
        logger.info(f"OUTGOING_RESULT | to={to} | status={resp.status_code} | resp={resp.text[:200]}")
        return resp.status_code == 200
    except Exception as e:
        logger.error(f"send_whatsapp_flow failed: {e}")
        return False


# ── Standardised API response builder ──
# The router (port 9000) expects "media_url" and "media_type" keys.
# Use this to build your /kb-answer response instead of "media_url".
def make_kb_response(answer: str, media_url: str = None) -> dict:
    result = {"answer": answer}
    if media_url:
        result["media_url"] = media_url
        result["media_type"] = "image"
    return result


def send_document_with_caption(to: str, document_url: str, filename: str, 
                             caption: str = "") -> bool:
    """Send a document with a caption as an interactive message, with direct document fallback."""
    from routing.whatsapp import _resolve_media_url
    resolved_url = resolve_public_media_url(document_url) or _resolve_media_url(document_url)
    header_media = {
        "type": "document",
        "document": {"link": resolved_url, "filename": filename},
    }
    
    # Send with caption and return button
    button = build_button(id="main_menu", title="Main Menu")
    ok = send_interactive_buttons(
        to=to,
        body_text=caption or "Please find the requested brochure attached.",
        buttons=[button],
        header_media=header_media,
        footer_text=" ",
    )
    if not ok:
        logger.info(f"Interactive document send fallback to direct document for {to}")
        sent_doc = send_document(to, resolved_url, filename=filename)
        if caption:
            from backend.app.services.whatsapp.kb_sender import send_text_message
            import asyncio
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    asyncio.create_task(send_text_message(to, caption))
                else:
                    loop.run_until_complete(send_text_message(to, caption))
            except Exception:
                logger.exception("CAPTION_SEND_FAILED | to=%s", to)
        return sent_doc
    return ok
