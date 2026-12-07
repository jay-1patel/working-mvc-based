"""
Shared WhatsApp sender.

This is the single shared WhatsApp client used by the bot workflows
(``bots.distributor_b2b`` and ``bots.customer_b2c``) and the orchestrator.

It exposes exactly:

    send_text_message(wa_id, text)
    send_image_message(wa_id, media_url, caption)
    send_button_message(wa_id, body, buttons)
    send_list_menu(wa_id, header, body, button_text, sections)

Senders record outgoing messages during capture. By default they also deliver
messages live; callers can request capture-only mode and send the captured
messages themselves (``begin_capture(capture_only=True)`` / ``drain_captured()``).
"""

import logging
from contextvars import ContextVar

logger = logging.getLogger("whatsapp_sender")

# Outgoing-message capture buffer shared by all personas during a single
# orchestrator invocation.
_captured: ContextVar[list | None] = ContextVar("whatsapp_capture", default=None)
_capture_only: ContextVar[bool] = ContextVar("whatsapp_capture_only", default=False)


def begin_capture(capture_only: bool = False):
    """Start request-local capture; optionally suppress live delivery."""
    capture_token = _captured.set([])
    live_token = _capture_only.set(capture_only)
    return capture_token, live_token


def end_capture(tokens) -> None:
    """Restore the previous request-local capture state."""
    capture_token, live_token = tokens
    _captured.reset(capture_token)
    _capture_only.reset(live_token)


def drain_captured() -> list:
    """Return captured outgoing messages and clear the current buffer."""
    items = _captured.get()
    if items is None:
        return []
    result = list(items)
    items.clear()
    return result


def _record(payload: dict) -> None:
    items = _captured.get()
    if items is not None:
        items.append(payload)


def _live_sender(kind: str, tenant_id: str = None):
    """Lazily import the concrete send2.digital sender for a message kind.

    Returns a callable ``(wa_id, *args) -> bool`` that performs a real send, or
    ``None`` if delivery is suppressed or unavailable.
    """
    if _capture_only.get():
        return None
    try:
        if kind == "text":
            from kb.services.whatsapp import send_whatsapp_message
            return lambda wa_id, text: send_whatsapp_message(
                wa_id, text, "text", tenant_id=tenant_id,
            )
        if kind == "image":
            from kb.services.whatsapp import send_whatsapp_message, resolve_public_media_url
            def _img(wa_id, media_url, caption=""):
                url = media_url
                try:
                    resolved = resolve_public_media_url(media_url)
                    if resolved:
                        url = resolved
                except Exception as e:
                    logger.warning(f"image url resolve failed: {e}")
                return send_whatsapp_message(wa_id, url, "image", tenant_id=tenant_id)
            return _img
        if kind == "document":
            from kb.services.whatsapp import send_document
            return lambda wa_id, doc_url, filename=None: send_document(
                wa_id, doc_url, filename, tenant_id=tenant_id,
            )
        if kind == "buttons":
            from routing.whatsapp import send_whatsapp_list_menu, normalize_reply_buttons
            def _btns(wa_id, body, buttons, header_media=None):
                # When using Send2, quick-reply buttons return Message: null on click in incoming-report.
                # Sending options via list menu guarantees Send2 captures and returns the option title.
                api_buttons = normalize_reply_buttons(buttons)
                try:
                    from services.credential_vault import resolve_send2_username_password
                    resolve_send2_username_password(tenant_id)
                except Exception as exc:
                    logger.error(
                        "SEND2_CREDENTIALS_UNAVAILABLE | tenant=%s | to=%s | error=%s",
                        tenant_id or "(unresolved)", wa_id, type(exc).__name__,
                    )
                    return False
                # Prefer Cloud reply buttons first. Converting everything to a
                # list menu used to help Send2 click-id capture, but list sends
                # often fail with Meta #131009 — leaving submenu taps silent.
                from routing.whatsapp import send_whatsapp_interactive, send_whatsapp_list_menu
                if send_whatsapp_interactive(
                    wa_id, body, api_buttons, tenant_id=tenant_id,
                ):
                    return True
                rows = []
                for b in api_buttons:
                    r = b.get("reply", {})
                    bid = r.get("id", "")
                    btitle = r.get("title", "")[:24]
                    if bid and btitle:
                        rows.append({"id": bid, "title": btitle, "description": ""})
                if rows:
                    try:
                        from services.menu_service import resolve_menu_header
                        header_title = resolve_menu_header(wa_id, tenant_id)
                    except Exception:
                        # deliberate: brand lookup is cosmetic — fall back
                        # to the generic "Options" header title.
                        logger.debug("BRAND_HEADER_LOOKUP_SKIPPED | wa=%s", wa_id, exc_info=True)
                        header_title = "Options"
                    if send_whatsapp_list_menu(
                        to=wa_id,
                        header_text=header_title,
                        body_text=body,
                        button_text="Select Option",
                        sections=[{"title": "Options", "rows": rows}],
                        tenant_id=tenant_id,
                    ):
                        return True
                from kb.services.whatsapp import send_interactive_buttons
                return send_interactive_buttons(
                    to=wa_id, body_text=body, buttons=buttons,
                    header_media=header_media, footer_text=None,
                    tenant_id=tenant_id,
                )
            return _btns
        if kind == "list":
            from routing.whatsapp import send_whatsapp_list_menu
            return lambda wa_id, header, body, button_text, sections: send_whatsapp_list_menu(
                to=wa_id,
                header_text=header,
                body_text=body,
                button_text=button_text,
                sections=sections,
                tenant_id=tenant_id,
            )
        if kind == "cta_url":
            from routing.whatsapp import send_whatsapp_cta_url
            def _cta(wa_id, body, cta_url, display_text="Learn More", image_url=None, footer_text=None):
                return send_whatsapp_cta_url(
                    to=wa_id,
                    body_text=body,
                    cta_url=cta_url,
                    display_text=display_text,
                    image_url=image_url,
                    footer_text=footer_text,
                    tenant_id=tenant_id,
                )
            return _cta
    except Exception as e:  # pragma: no cover - depends on app runtime
        logger.warning(f"live sender import failed for {kind}: {e}")
    return None


async def _localize_text(wa_id: str, text: str, tenant_id: str | None) -> str:
    """Selected-language gate for outbound free text (no-op when EN / unset)."""
    try:
        try:
            from services.conversation_language import localize_outbound_text
        except ImportError:
            from backend.services.conversation_language import localize_outbound_text
        return await localize_outbound_text(wa_id, text or "", tenant_id=tenant_id)
    except Exception:
        logger.debug("outbound text localize skipped | wa=%s", wa_id, exc_info=True)
        return text or ""


def _localize_buttons(wa_id: str, buttons: list, tenant_id: str | None) -> list:
    try:
        try:
            from services.conversation_language import localize_interactive_buttons
        except ImportError:
            from backend.services.conversation_language import localize_interactive_buttons
        return localize_interactive_buttons(wa_id, buttons or [], tenant_id=tenant_id)
    except Exception:
        logger.debug("outbound buttons localize skipped | wa=%s", wa_id, exc_info=True)
        return list(buttons or [])


def _localize_sections(wa_id: str, sections: list, tenant_id: str | None) -> list:
    try:
        try:
            from services.conversation_language import localize_list_sections
        except ImportError:
            from backend.services.conversation_language import localize_list_sections
        return localize_list_sections(wa_id, sections or [], tenant_id=tenant_id)
    except Exception:
        logger.debug("outbound list localize skipped | wa=%s", wa_id, exc_info=True)
        return list(sections or [])


async def send_text_message(
    wa_id: str, text: str, tenant_id: str | None = None,
) -> bool:
    """Send (or capture) a plain text message in the selected conversation language."""
    text = await _localize_text(wa_id, text or "", tenant_id)
    logger.info(f"SEND_TEXT | to={wa_id} | chars={len(text or '')}")
    sender = _live_sender("text", tenant_id)
    if sender is None:
        _record({"type": "text", "text": text or "", "sent_live": False})
        return True  # capture-only fallback (e.g. simulator)
    try:
        sent = bool(sender(wa_id, text or ""))
        _record({"type": "text", "text": text or "", "sent_live": sent})
        return sent
    except Exception as e:
        logger.error(f"SEND_TEXT_FAILED | to={wa_id} | error={e}")
        _record({"type": "text", "text": text or "", "sent_live": False})
        return False


async def send_image_message(
    wa_id: str, media_url: str, caption: str = "", tenant_id: str | None = None,
) -> bool:
    """Send (or capture) an image message with an optional caption.

    Send2 image payload has no caption field, so after a successful image send
    we deliver the caption as a follow-up text message when present.
    """
    _record({"type": "image", "media_url": media_url or "", "caption": caption or ""})
    logger.info(f"SEND_IMAGE | to={wa_id} | url_len={len(media_url or '')} | caption_len={len(caption or '')}")
    sender = _live_sender("image", tenant_id)
    if sender is None:
        return True
    try:
        ok = bool(sender(wa_id, media_url or "", caption or ""))
        if ok and (caption or "").strip():
            try:
                await send_text_message(wa_id, caption.strip(), tenant_id=tenant_id)
            except Exception as cap_err:
                logger.warning("SEND_IMAGE_CAPTION_FAILED | to=%s | error=%s", wa_id, cap_err)
        return ok
    except Exception as e:
        logger.error(f"SEND_IMAGE_FAILED | to={wa_id} | error={e}")
        return False


async def send_document_message(
    wa_id: str, doc_url: str, filename: str = None, tenant_id: str | None = None,
) -> bool:
    """Send (or capture) a document (e.g. PDF) message."""
    _record({"type": "document", "media_url": doc_url or "", "filename": filename or ""})
    logger.info(f"SEND_DOCUMENT | to={wa_id} | url_len={len(doc_url or '')} | name={filename}")
    sender = _live_sender("document", tenant_id)
    if sender is None:
        return True
    try:
        return bool(sender(wa_id, doc_url or "", filename))
    except Exception as e:
        logger.error(f"SEND_DOCUMENT_FAILED | to={wa_id} | error={e}")
        return False


async def send_location_message(
    wa_id: str,
    message: str = "",
    *,
    tenant_id: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    name: str | None = None,
    address: str | None = None,
) -> bool:
    """Send (or capture) a WhatsApp location pin via Send2 location attachment API."""
    _record({
        "type": "location",
        "text": message or "",
        "latitude": latitude,
        "longitude": longitude,
        "name": name or "",
        "address": address or "",
        "tenant_id": tenant_id,
    })
    logger.info(
        "SEND_LOCATION | to=%s | lat=%s | lng=%s | name=%s",
        wa_id, latitude, longitude, name,
    )
    if _capture_only.get():
        return True
    try:
        from routing.whatsapp import send_whatsapp_location
        return bool(
            send_whatsapp_location(
                wa_id,
                message or "",
                tenant_id=tenant_id,
                latitude=latitude,
                longitude=longitude,
                name=name,
                address=address,
            )
        )
    except Exception as e:
        logger.error("SEND_LOCATION_FAILED | to=%s | error=%s", wa_id, e)
        return False


async def send_catalogue_message(wa_id: str, tenant_id: str | None = None) -> bool:
    """Send (or capture) the product catalogue PDF as an interactive document
    with a single reply button (send2.digital "interactive" type=button body).

    This is the one and only way the catalogue is delivered: the PDF is sent
    directly from a permanent public URL (see routing/config.py) — catalogue
    PDFs are never imported into the products table. The PDF is resolved
    dynamically (get_catalogue_doc) so a newly uploaded catalogue replaces
    the old one without code/env changes.
    """
    from kb.services.whatsapp import get_catalogue_doc
    from routing.config import (
        CATALOGUE_BUTTON_ID,
        CATALOGUE_BUTTON_TITLE,
        CATALOGUE_BODY_TEXT,
    )
    tid = tenant_id
    if not tid:
        try:
            from shared.tenancy.resolver import resolve_effective_tenant_id
            tid = resolve_effective_tenant_id(wa_id=wa_id)
        except Exception:
            tid = None
    doc = get_catalogue_doc(tenant_id=tid)
    if not doc or not doc.get("url"):
        logger.warning("SEND_CATALOGUE_SKIPPED | to=%s | tenant=%s | no catalogue doc", wa_id, tid)
        return False
    header_media = {
        "type": "document",
        "document": {"link": doc["url"], "filename": doc["filename"]},
    }
    buttons = [
        {"type": "reply", "reply": {"id": CATALOGUE_BUTTON_ID, "title": CATALOGUE_BUTTON_TITLE}}
    ]
    _record({
        "type": "buttons",
        "text": CATALOGUE_BODY_TEXT or "",
        "buttons": buttons,
        "header_media": header_media,
    })
    logger.info(f"SEND_CATALOGUE | to={wa_id} | pdf={doc['url']}")
    sender = _live_sender("buttons")
    if sender is None:
        return True
    try:
        return bool(sender(wa_id, CATALOGUE_BODY_TEXT or "Choose an option:", buttons, header_media))
    except Exception as e:
        logger.error(f"SEND_CATALOGUE_FAILED | to={wa_id} | error={e}")
        return False


async def send_new_arrivals_message(wa_id: str) -> bool:
    """Send or capture the new releases PDF as an interactive document."""
    from kb.services.whatsapp import get_new_arrivals_doc

    doc = get_new_arrivals_doc()
    if not doc:
        return False
    buttons = [
        {"type": "reply", "reply": {"id": "main_menu", "title": "Main Menu"}}
    ]
    header_media = {
        "type": "document",
        "document": {"link": doc["url"], "filename": doc["filename"]},
    }
    body = "Here are our latest new releases."
    _record({
        "type": "buttons",
        "text": body,
        "buttons": buttons,
        "header_media": header_media,
    })
    logger.info(f"SEND_NEW_ARRIVALS | to={wa_id}")
    sender = _live_sender("buttons")
    if sender is None:
        return True
    try:
        return bool(sender(wa_id, body, buttons, header_media))
    except Exception as e:
        logger.error(f"SEND_NEW_ARRIVALS_FAILED | to={wa_id} | error={e}")
        return False


async def send_button_message(wa_id: str, body: str, buttons: list,
                              header_media: dict = None, tenant_id: str = None) -> bool:
    """Send (or capture) an interactive button message.

    header_media: optional dict like {"type": "image", "image": {"link": "https://..."}}
    to attach media as the message header in the SAME API call (no separate
    media message needed).

    Button titles and body always follow the user's selected conversation language.
    """
    body = await _localize_text(wa_id, body or "", tenant_id)
    buttons = _localize_buttons(wa_id, buttons or [], tenant_id)
    logger.info(f"SEND_BUTTONS | to={wa_id} | buttons={len(buttons or [])} | header={'yes' if header_media else 'no'}")
    sender = _live_sender("buttons", tenant_id)
    if sender is None:
        _record({
            "type": "buttons", "text": body or "", "buttons": buttons or [],
            "header_media": header_media or None, "sent_live": False,
        })
        return True
    try:
        sent = bool(sender(wa_id, body or "", buttons or [], header_media))
        _record({
            "type": "buttons", "text": body or "", "buttons": buttons or [],
            "header_media": header_media or None, "sent_live": sent,
        })
        return sent
    except Exception as e:
        logger.error(f"SEND_BUTTONS_FAILED | to={wa_id} | error={e}")
        _record({
            "type": "buttons", "text": body or "", "buttons": buttons or [],
            "header_media": header_media or None, "sent_live": False,
        })
        return False


async def send_cta_url_message(
    wa_id: str,
    body: str,
    cta_url: str,
    display_text: str = "Learn More",
    image_url: str = None,
    footer_text: str = None,
    tenant_id: str = None,
) -> bool:
    """Send (or capture) an interactive CTA URL card with optional image header.

    Must not be mixed with reply buttons in the same payload (send2 rule).
    """
    logger.info(
        "SEND_CTA_URL | to=%s | has_image=%s | display=%r | url_len=%s",
        wa_id, bool(image_url), display_text, len(cta_url or ""),
    )
    sender = _live_sender("cta_url", tenant_id)
    if sender is None:
        _record({
            "type": "cta_url",
            "text": body or "",
            "cta_url": cta_url or "",
            "display_text": display_text or "",
            "image_url": image_url or "",
            "footer_text": footer_text or "",
            "sent_live": False,
        })
        return True
    try:
        sent = bool(sender(
            wa_id,
            body or "",
            cta_url or "",
            display_text or "Learn More",
            image_url,
            footer_text,
        ))
        _record({
            "type": "cta_url",
            "text": body or "",
            "cta_url": cta_url or "",
            "display_text": display_text or "",
            "image_url": image_url or "",
            "footer_text": footer_text or "",
            "sent_live": sent,
        })
        return sent
    except Exception as e:
        logger.error(f"SEND_CTA_URL_FAILED | to={wa_id} | error={e}")
        _record({
            "type": "cta_url",
            "text": body or "",
            "cta_url": cta_url or "",
            "display_text": display_text or "",
            "image_url": image_url or "",
            "footer_text": footer_text or "",
            "sent_live": False,
        })
        return False


def _localize_menu_chrome(wa_id: str, text: str, tenant_id: str | None = None) -> str:
    """Map known menu chrome labels (Options / Show Options) — never LLM-translate.

    Brand headers and already-localized menu bodies must stay intact. Running
    them through the outbound LLM translator mangled HI/BN main menus into
    nonsense bullets and dropped the numbered option list.
    """
    raw = str(text or "")
    if not raw.strip():
        return raw
    try:
        try:
            from services.conversation_language import (
                get_preferred_lang,
                localize_chrome_label,
            )
        except ImportError:
            from backend.services.conversation_language import (
                get_preferred_lang,
                localize_chrome_label,
            )
        lang = get_preferred_lang(wa_id, tenant_id)
        if not lang:
            return raw
        mapped = localize_chrome_label(raw, lang)
        return mapped if mapped else raw
    except Exception:
        logger.debug("menu chrome localize skipped | wa=%s", wa_id, exc_info=True)
        return raw


async def send_list_menu(
    wa_id: str,
    header: str,
    body: str,
    button_text: str,
    sections: list,
    tenant_id: str = None,
) -> bool:
    """Send (or capture) a list menu with localized row titles.

    Do **not** LLM-translate header/body: callers already pass ``ui()`` copy and
    brand headers. Only chrome labels + row titles are remapped deterministically
    so Hindi/Bengali keep the same numbered-options flow as English.
    """
    # Keep brand header verbatim (proper noun). Chrome-map button label only.
    header = header or ""
    body = body or ""
    button_text = _localize_menu_chrome(wa_id, button_text or "", tenant_id)
    sections = _localize_sections(wa_id, sections or [], tenant_id)
    logger.info(f"SEND_LIST | to={wa_id} | sections={len(sections or [])}")
    sender = _live_sender("list", tenant_id)
    if sender is None:
        _record(
            {
                "type": "list",
                "header": header or "",
                "body": body or "",
                "button_text": button_text or "",
                "sections": sections or [],
                "sent_live": False,
            }
        )
        return True
    try:
        sent = bool(sender(wa_id, header or "", body or "", button_text or "", sections or []))
        _record(
            {
                "type": "list",
                "header": header or "",
                "body": body or "",
                "button_text": button_text or "",
                "sections": sections or [],
                "sent_live": sent,
            }
        )
        return sent
    except Exception as e:
        logger.error(f"SEND_LIST_FAILED | to={wa_id} | error={e}")
        _record(
            {
                "type": "list",
                "header": header or "",
                "body": body or "",
                "button_text": button_text or "",
                "sections": sections or [],
                "sent_live": False,
            }
        )
        return False
