import json
import hashlib
import hmac
import logging
import os
import re
import time
from fastapi import APIRouter, Request, HTTPException, Query, BackgroundTasks
from fastapi.responses import PlainTextResponse
import routing.config as config
from routing.database import (
    log_webhook, save_chat, set_request_tenant, set_request_waba_phone,
    set_request_waba_phone_id,
)
from routing.whatsapp import (
    send_whatsapp_message,
    send_whatsapp_interactive,
    send_whatsapp_list_menu,
    send_whatsapp_typing,
    format_list_menu_as_text,
    _resolve_media_url,
    _normalize_msg_type,
)
from routing.message import (
    process_message, DOCUMENT_BUTTON_ID, is_direct_media_query,
    build_catalog_text_fallback,
)
from routing.classifier import classify_query
from routing.button_actions import get_action, BUTTON_REGISTRY
from backend.integrations.company_api import log_incoming_message, log_outgoing_message

logger = logging.getLogger("chiki_webhook")
router = APIRouter()


def _send2_ready(tenant_id: str | None = None) -> bool:
    """True when Send2 username/password can be resolved (admins/vault, not .env)."""
    try:
        try:
            from services.credential_vault import resolve_send2_username_password
        except ImportError:
            from backend.services.credential_vault import resolve_send2_username_password
        user, password = resolve_send2_username_password(tenant_id)
        return bool(user and password)
    except Exception as exc:
        logger.warning(
            "SEND2_NOT_READY | tenant=%s | error=%s | detail=%s",
            tenant_id or "(request/default)",
            type(exc).__name__,
            str(exc)[:200],
        )
        return False

# Phrases that trigger human handover
# Campaign consent (WhatsApp policy): STOP unsubscribes from broadcasts,
# START resubscribes. Every audience count excludes opted-out contacts.
OPT_OUT_PHRASES = {"stop", "unsubscribe", "opt out", "optout", "stop messages"}
OPT_IN_PHRASES = {"start", "subscribe", "resubscribe"}
OPT_OUT_CONFIRMATION = (
    "You have been unsubscribed from campaign messages. "
    "You will not receive any more broadcasts.\n\n"
    "Type *start* anytime to subscribe again."
)
OPT_IN_CONFIRMATION = "Welcome back! You will receive campaign messages again. \U0001f64f"

# Only EXPLICIT requests for a person hand the chat over. Generic support
# wording ("customer support", a bare "agent"/"human", "connect to") is a
# question the bot must answer itself; the menu's "Talk to Human" row is the
# other allowed trigger and routes through the handoff intent, not this list.
HUMAN_HANDOVER_PHRASES = [
    "human handover", "handover to human", "hand over to human",
    "talk to human", "talk to a human", "talk to the human",
    "speak to human", "speak to a human", "speak to the human",
    "talk to agent", "talk to an agent", "talk to the agent",
    "speak to agent", "speak to an agent",
    "talk to someone", "speak to someone",
    "talk to a person", "speak to a person",
    "real person", "real human", "live person", "live agent",
    "human agent",
]

try:
    from shared.handover import HANDOVER_BOT_RESUME, HANDOVER_CONFIRMATION, wants_bot_resume
except ImportError:  # pragma: no cover - path when routing/ is cwd
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    from shared.handover import HANDOVER_BOT_RESUME, HANDOVER_CONFIRMATION, wants_bot_resume

_PENDING_DOC_EXPIRY_SECONDS = 30 * 60
_pending_docs = {}


def _handle_campaign_opt_out(user_text: str, wa_id: str, sender_name: str, tenant_id) -> bool:
    """STOP/START handling for campaign broadcasts (WhatsApp opt-in policy).

    Returns True when the message was consumed, so the bot does not also reply.
    Opt-outs live in campaign_opt_outs; every audience count excludes them.
    """
    text = (user_text or "").strip().lower()
    if text not in OPT_OUT_PHRASES and text not in OPT_IN_PHRASES:
        return False

    tid = tenant_id or "default"
    try:
        from db.mongo import Repository

        repo = Repository("campaign_opt_outs")
        if text in OPT_OUT_PHRASES:
            if repo.find_one({"tenant_id": tid, "wa_id": wa_id}) is None:
                repo.insert({"tenant_id": tid, "wa_id": wa_id})
            reply = OPT_OUT_CONFIRMATION
            event = "stop"
        else:
            repo.delete_many({"tenant_id": tid, "wa_id": wa_id})
            reply = OPT_IN_CONFIRMATION
            event = "start"
    except Exception as exc:
        logger.error(f"Campaign opt-out handling failed for {wa_id}: {exc}")
        return False

    save_chat(wa_id, sender_name, user_text, reply, "campaign_opt_out")
    send_whatsapp_message(wa_id, reply, tenant_id=tenant_id)
    logger.info(f"CAMPAIGN_CONSENT | {event} | tenant={tid} | wa_id={wa_id}")
    return True


def _is_doc_button_reply(message) -> bool:
    if not isinstance(message, dict):
        return False
    if message.get("type") != "interactive":
        return False
    interactive = message.get("interactive", {})
    if interactive.get("type") != "button_reply":
        return False
    return interactive.get("button_reply", {}).get("id") == DOCUMENT_BUTTON_ID


def _wants_human_agent(text: str) -> bool:
    """Return True if the user message requests a human agent."""
    lowered = (text or "").lower()
    return any(phrase in lowered for phrase in HUMAN_HANDOVER_PHRASES)


def _set_human_handover(wa_id: str, enabled: bool = True) -> None:
    """Set or clear the human_handover flag for a user."""
    try:
        from database import set_human_handover
        set_human_handover(wa_id, enabled)
        logger.info(f"HANDOVER {'ENABLED' if enabled else 'DISABLED'} for {wa_id}")
    except Exception as e:
        logger.error(f"Failed to set handover for {wa_id}: {e}")


def _is_handover_active(wa_id: str) -> bool:
    """Check if human_handover is currently active for a user."""
    try:
        from db.state import get_user_state
        return int(get_user_state(wa_id).get("human_handover") or 0) == 1
    except Exception:
        return False


def _pop_pending_doc(wa_id):
    doc = _pending_docs.pop(wa_id, None)
    if not doc:
        return None
    if time.time() - doc.get("created_at", 0) > _PENDING_DOC_EXPIRY_SECONDS:
        return None
    return doc


def _extract_button_press(message) -> tuple[str, str]:
    """Return (button_id, button_title) from an interactive button_reply, or ('', '')."""
    if not isinstance(message, dict) or message.get("type") != "interactive":
        return "", ""
    interactive = message.get("interactive", {})
    if interactive.get("type") != "button_reply":
        return "", ""
    reply = interactive.get("button_reply", {})
    return (reply.get("id", "") or "", reply.get("title", "") or "")


def _extract_pressed_id(message) -> str:
    """Machine id of ANY interactive tap — quick-reply button or list row.

    Used only by the profile-flow dispatch (Phase 3): list taps previously
    flowed through as title text, and the registry dispatch below must keep
    seeing only button_reply ids so legacy behaviour is untouched.
    """
    if not isinstance(message, dict) or message.get("type") != "interactive":
        return ""
    interactive = message.get("interactive", {})
    if interactive.get("type") == "button_reply":
        return (interactive.get("button_reply", {}) or {}).get("id", "") or ""
    if interactive.get("type") == "list_reply":
        return (interactive.get("list_reply", {}) or {}).get("id", "") or ""
    return ""


def _reply_button_header(media_url, media_type):
    """Header for one reply-button message, or None when there is no media.

    Resolution matches the button-failure media fallback (``_resolve_media_url``).
    Only image, video, and document can be an interactive header.
    """
    if not media_url or not media_type:
        return None
    kind = _normalize_msg_type(media_type)
    if kind not in ("image", "video", "document"):
        return None
    link = _resolve_media_url(media_url)
    if not link:
        return None
    return {"type": kind, kind: {"link": link}}


def _resolve_public(url: str) -> str:
    """Resolve a stored/local media URL to a public HTTPS URL."""
    if not url:
        return url
    if url.startswith(("http://", "https://")):
        return url
    try:
        from kb.services.whatsapp import resolve_public_media_url
        resolved = resolve_public_media_url(url)
        if resolved:
            return resolved
    except Exception:
        # deliberate: the KB resolver is an optional enhancement — any
        # failure falls back to the standard media resolver below.
        logger.debug("PUBLIC_MEDIA_RESOLVE_FALLBACK | kb resolver failed for %r — using standard resolver", url, exc_info=True)
    return _resolve_media_url(url)


def _find_doc_by_source(source_stem: str):
    """Find an uploaded FAQ/KB document whose filename contains the source stem."""
    import os
    if not source_stem:
        return None
    upload_root = config.UPLOAD_DIR
    for sub in ("faq", "kb", ""):
        folder = os.path.normpath(os.path.join(upload_root, sub))
        if not os.path.isdir(folder):
            continue
        for fname in os.listdir(folder):
            stem, ext = os.path.splitext(fname)
            if source_stem.lower() in stem.lower() and ext.lower() in (".txt", ".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg"):
                return os.path.join(folder, fname)
    return None


def _handover_blocked(wa_id: str):
    """Refusal payload when this user's tenant has human_handover switched off.

    Returns None when the feature is on (or tenancy is unavailable), so the
    legacy single-tenant behaviour is untouched.
    """
    try:
        from shared.tenancy.gating import guard_result
        return guard_result(wa_id, "human_handover")
    except Exception as exc:
        logger.debug(f"handover gate unavailable: {exc}")
        return None


async def _handle_registry_button(
    wa_id: str, sender_name: str, action: dict, start_time: float,
    tenant_id: str | None = None,
) -> bool:
    """Execute a registry button action directly. Returns True if handled."""
    kind = action.get("kind")
    payload = action.get("payload", "")

    if kind == "handover":
        blocked = _handover_blocked(wa_id)
        if blocked:
            save_chat(wa_id, sender_name, action["title"], blocked["message"], "refusal")
            if _send2_ready(tenant_id):
                send_whatsapp_message(wa_id, blocked["message"], tenant_id=tenant_id)
            logger.info(f"HANDOVER_BLOCKED | {wa_id} | human_handover off for tenant")
            return True
        _set_human_handover(wa_id, enabled=True)
        save_chat(wa_id, sender_name, action["title"], HANDOVER_CONFIRMATION, "human_handover")
        if _send2_ready(tenant_id):
            send_whatsapp_message(wa_id, HANDOVER_CONFIRMATION, tenant_id=tenant_id)
        logger.info(f"HANDOVER_TRIGGERED | {wa_id} | via button {action['id']}")
        return True

    if kind == "document":
        # Document delivery is disabled — answer via the FAQ pipeline as text.
        query = payload or action.get("title") or ""
        response = await process_message(query, wa_id, tenant_id=tenant_id)
        response_text = response.get("answer", "") or (
            "Please ask your question and I'll answer it right here. 🙏"
        )
        save_chat(wa_id, sender_name, action["title"], response_text, "faq")
        if _send2_ready(tenant_id):
            send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
        logger.info(f"BUTTON_DOC_DISABLED_AS_TEXT | {wa_id} | action={action['id']}")
        return True

    if kind == "question" and payload:
        # Re-run the pipeline with the action's payload as the query.
        response = await process_message(payload, wa_id, tenant_id=tenant_id)
        response_text = response.get("answer", "")
        media_url = response.get("media_url")
        media_type = response.get("media_type")
        save_chat(wa_id, sender_name, action["title"], response_text, response.get("query_type", "faq"))
        if _send2_ready(tenant_id):
            interactive = response.get("interactive")
            if interactive and interactive.get("type") == "button" and interactive.get("buttons"):
                header_media = _reply_button_header(media_url, media_type)
                sent = send_whatsapp_interactive(
                    wa_id, response_text, interactive["buttons"], tenant_id=tenant_id,
                    header_media=header_media,
                )
                if sent and media_url and any(
                    b.get("reply", {}).get("id") == DOCUMENT_BUTTON_ID for b in interactive["buttons"]
                ):
                    _pending_docs[wa_id] = {
                        "url": media_url, "type": media_type or "document", "created_at": time.time(),
                    }
                if not sent:
                    if media_url and media_type:
                        media_url = _resolve_media_url(media_url)
                        media_type = _normalize_msg_type(media_type)
                        if not send_whatsapp_message(wa_id, media_url, media_type, tenant_id=tenant_id):
                            send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                    else:
                        send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
            else:
                if media_url and media_type and config.SEND_MEDIA:
                    media_url = _resolve_public(media_url)
                    if not send_whatsapp_message(wa_id, media_url, _normalize_msg_type(media_type), tenant_id=tenant_id):
                        send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                else:
                    send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
            await log_outgoing_message(wa_id, response_text, "text")
        logger.info(f"BUTTON_QUESTION | {wa_id} | action={action['id']} | payload={payload[:60]}")
        return True

    return False


def _is_duplicate(msg_id: str, wa_id: str) -> bool:
    from backend.services.dedup import is_duplicate
    return is_duplicate(msg_id, wa_id)


async def _process_and_reply(
    wa_id, sender_name, user_text, msg_type, message, msg_id, tenant_id=None,
    waba_phone: str = "", waba_phone_id: str = "",
):
    start_time = time.time()
    # Active Test Tenant from the admin console wins for single-number testing.
    try:
        from shared.tenancy.resolver import resolve_effective_tenant_id
        tenant_id = resolve_effective_tenant_id(wa_id, tenant_id, allow_test_override=True)
    except Exception as exc:
        logger.error("Could not resolve active tenant for %s; dropping message: %s", wa_id, exc)
        return
    if not tenant_id:
        logger.warning("No active tenant for inbound message from %s; dropping message", wa_id)
        return
    set_request_tenant(tenant_id)
    # Reply must leave from the same business line as webhook display_phone_number
    # (else tenants.waba_phone_id for this tenant). Also keep Meta phone_number_id
    # — Send2 often routes Cloud sends by that id, not the display digits.
    from_phone = re.sub(r"\D", "", str(waba_phone or ""))
    from_phone_id = re.sub(r"\D", "", str(waba_phone_id or ""))
    if len(from_phone) < 10:
        try:
            from shared.tenancy import store as tenancy_store
            row = tenancy_store.get_tenant(tenant_id) or {}
            from_phone = re.sub(r"\D", "", str(row.get("waba_phone_id") or ""))
        except Exception:
            logger.debug("WABA_PHONE_DB_LOOKUP_SKIP | tenant=%s", tenant_id, exc_info=True)
    if len(from_phone_id) < 10:
        from_phone_id = from_phone
    set_request_waba_phone(from_phone)
    set_request_waba_phone_id(from_phone_id)
    logger.info(
        "BACKGROUND_REPLY_START | customer=%s | tenant=%s | received_on=%s | "
        "reply_from=%s | phone_number_id=%s | text=%r",
        wa_id,
        tenant_id,
        waba_phone or "(none)",
        from_phone or "(none)",
        from_phone_id or "(none)",
        (user_text or "")[:80],
    )
    logger.info(
        "NUMBER_CHECK | msg_received_on=%s | reply_will_come_from=%s | phone_number_id=%s | "
        "customer=%s | tenant=%s | same=%s",
        waba_phone or "(none)",
        from_phone or "(none)",
        from_phone_id or "(none)",
        wa_id,
        tenant_id,
        "YES" if (re.sub(r"\D", "", str(waba_phone or "")) == from_phone and from_phone) else "NO",
    )
    logger.info(
        "OUTBOUND_REPLY_LINE | wa_id=%s | tenant=%s | from_number=%s | phone_number_id=%s",
        wa_id, tenant_id, from_phone or "(none)", from_phone_id or "(none)",
    )
    # D7: exactly ONE incoming-entry log per inbound message, here at the
    # top. receive_webhook's dedupe checks run before dispatch, so every
    # call into _process_and_reply is a genuine, non-duplicate message.
    await log_incoming_message(wa_id, user_text, msg_type, tenant_id=tenant_id)
    try:
        from backend.services import state_manager as sm
        sm.set_tenant(wa_id, tenant_id)
    except Exception as exc:
        logger.debug(f"Could not stamp tenant {tenant_id} on {wa_id}: {exc}")
    # Live Chats inbox hides rows with handover_resolved_at. Reopen here so
    # greeting / intent / flow paths (which never hit the B2B orchestrator)
    # still put the conversation back in the queue after a resolve.
    try:
        from database import reopen_conversation_on_inbound
        reopen_conversation_on_inbound(wa_id, tenant_id)
        from services.inbox_events import publish_inbox_event
        publish_inbox_event(tenant_id, wa_id, "inbound")
    except Exception as exc:
        logger.warning("Could not reopen conversation for %s: %s", wa_id, exc)
    # Customer directory: everyone who messages gets a record — the first
    # message creates it, every later message refreshes it (never duplicates).
    try:
        from routing.database import touch_customer
        touch_customer(tenant_id, wa_id, sender_name)
    except Exception as exc:
        logger.debug(f"Could not touch customer {wa_id}: {exc}")

    # Send typing indicator to acknowledge receipt immediately
    try:
        send_whatsapp_typing(wa_id, tenant_id=tenant_id)
    except Exception:
        # deliberate: the typing indicator is cosmetic — it must never
        # affect message processing.
        logger.debug("TYPING_INDICATOR_SKIPPED | wa=%s tenant=%s", wa_id, tenant_id, exc_info=True)

    # ── CHECK SESSION TIMEOUT ──────────────────────────────────────────
    # If a user has been idle in a flow for >30 minutes, auto-reset to main menu
    try:
        from backend.services import flow_runner, state_manager as sm
        if flow_runner.is_running(wa_id):
            convo = sm.read_conversation(wa_id)
            if convo and convo.get("active_flow"):
                # Check if last update was >30 minutes ago
                last_updated = convo.get("updated_at")
                if last_updated:
                    from datetime import datetime, timedelta
                    if isinstance(last_updated, str):
                        try:
                            last_updated_dt = datetime.fromisoformat(last_updated.replace('Z', '+00:00'))
                        except ValueError:
                            last_updated_dt = datetime.fromtimestamp(float(last_updated))
                    else:
                        last_updated_dt = last_updated
                    
                    if datetime.now() - last_updated_dt > timedelta(minutes=30):
                        flow_runner.clear_flow(wa_id)
                        logger.info(f"SESSION_TIMEOUT | {wa_id} | cleared stale flow after 30min idle")
    except Exception as e:
        logger.debug(f"Session timeout check failed for {wa_id}: {e}")
    try:
        # ── CHECK HUMAN HANDOVER ────────────────────────────────────────
        # While a human agent is handling the conversation, save the message
        # for the agent inbox but do NOT let the bot answer. The user asked for
        # a human, so the bot must stay silent until resumed.
        # Resume keywords: "bot", "resume bot", "hi", "hello", "menu" allow the user to exit handover mode.
        if _is_handover_active(wa_id):
            if wants_bot_resume(user_text):
                # User wants to resume bot mode (even if an agent has not connected yet)
                _set_human_handover(wa_id, enabled=False)
                save_chat(wa_id, sender_name, user_text, HANDOVER_BOT_RESUME, "human_handover")
                if _send2_ready(tenant_id):
                    send_whatsapp_message(wa_id, HANDOVER_BOT_RESUME, tenant_id=tenant_id)
                logger.info(f"HANDOVER_RESUMED | {wa_id} | user requested bot resume")
                # Continue with bot processing below
            else:
                # Still in handover mode - save for agent but don't let bot answer
                logger.info(f"HANDOVER_ACTIVE | {wa_id} | saving for agent, bot silent")
                save_chat(wa_id, sender_name, user_text, "", "human_handover")
                return

        # ── CHECK IF USER WANTS A HUMAN AGENT ───────────────────────────
        if _wants_human_agent(user_text):
            blocked = _handover_blocked(wa_id)
            if blocked:
                # The tenant switched human handover off: refuse politely and
                # let the bot keep the conversation.
                save_chat(wa_id, sender_name, user_text, blocked["message"], "refusal")
                if _send2_ready(tenant_id):
                    send_whatsapp_message(wa_id, blocked["message"], tenant_id=tenant_id)
                logger.info(f"HANDOVER_BLOCKED | {wa_id} | human_handover off for tenant")
                return
            _set_human_handover(wa_id, enabled=True)
            save_chat(wa_id, sender_name, user_text, HANDOVER_CONFIRMATION, "human_handover")
            if _send2_ready(tenant_id):
                send_whatsapp_message(wa_id, HANDOVER_CONFIRMATION, tenant_id=tenant_id)
            logger.info(f"HANDOVER_TRIGGERED | {wa_id} | user requested human agent")
            return

        # ── PROFILE FLOW (multi-step form in progress, Phase 3) ────────
        # A running profile-defined flow consumes the reply directly (no LLM
        # / FAQ pipeline involvement). Only consumes when a flow is actually
        # running; otherwise this hook is invisible.
        try:
            from backend.services import flow_runner
            if flow_runner.is_running(wa_id):
                outcome = flow_runner.handle_reply(wa_id, user_text, tenant_id=tenant_id)
                if outcome and outcome.get("handled"):
                    for msg in outcome.get("messages", []):
                        if _send2_ready(tenant_id):
                            send_whatsapp_message(wa_id, flow_runner.message_to_text(msg), tenant_id=tenant_id)
                    reply_text = flow_runner.messages_text(outcome.get("messages", []))
                    save_chat(wa_id, sender_name, user_text, reply_text, "flow")
                    await log_outgoing_message(wa_id, reply_text, "text")
                    logger.info(f"FLOW_REPLY | {wa_id} | flow={outcome.get('flow')} | "
                                f"finished={outcome.get('finished')}")
                    return
                elif outcome and not outcome.get("handled"):
                    flow_runner.clear_flow(wa_id)
                    # Greeting resets already cleared the form — do NOT send a
                    # "Got it…" bubble or "hi" produces transition + menu (+ poller).
                    if outcome.get("greeting_reset"):
                        logger.info(
                            f"FLOW_GREETING_RESET | {wa_id} | flow={outcome.get('flow')} "
                            f"| falling through to greeting menu"
                        )
                    else:
                        transition_msg = "Got it! Let me answer that for you... 🙏"
                        save_chat(wa_id, sender_name, user_text, transition_msg, "flow_break")
                        if _send2_ready(tenant_id):
                            send_whatsapp_message(wa_id, transition_msg, tenant_id=tenant_id)
                        logger.info(
                            f"FLOW_BREAK | {wa_id} | flow={outcome.get('flow')} "
                            f"exited on user query/topic-switch: {user_text[:50]}"
                        )
        except Exception as e:
            logger.error(f"Profile flow reply handling failed (continuing): {e}")

        # (incoming-entry logging happens once, at the top of this function — D7)

        if _is_doc_button_reply(message):
            # Document delivery is disabled — never send files to customers.
            _pop_pending_doc(wa_id)
            note = (
                "I no longer share documents in this chat, but I'd be happy to "
                "answer your question right here. Go ahead and ask! 🙏"
            )
            if _send2_ready(tenant_id):
                send_whatsapp_message(wa_id, note, tenant_id=tenant_id)
                await log_outgoing_message(wa_id, note, "text")
            save_chat(wa_id, sender_name, user_text, note, "faq")
            send_status = "document_delivery_disabled"
            response_time_ms = int((time.time() - start_time) * 1000)
            log_webhook("outgoing", "/webhook/reply", json.dumps({
                "to": wa_id, "response": note
            }), 200, f"Reply {send_status} to {sender_name}", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
            return

        # ── PROFILE-DEFINED FLOW START (Phase 3) ───────────────────────
        # A tapped menu row/button whose profile entry names a flow starts the
        # runner. Only a SUCCESSFUL start consumes the tap — a refused flow
        # (feature off, unknown) falls through to the pipeline below unchanged.
        pressed_id = _extract_pressed_id(message)
        if pressed_id and pressed_id.startswith("menu_"):
            try:
                from backend.services.menu_catalog import profile_button_status
                exists, available = profile_button_status(
                    pressed_id, wa_id=wa_id, tenant_id=tenant_id
                )
                if exists and not available:
                    note = "That menu option is no longer available. Please choose another option or ask our team for help."
                    if _send2_ready(tenant_id):
                        send_whatsapp_message(wa_id, note, tenant_id=tenant_id)
                    save_chat(wa_id, sender_name, user_text, note, "menu_unavailable")
                    await log_outgoing_message(wa_id, note, "text")
                    return
                # Runtime chrome / legacy aliases are not profile rows. Rejecting
                # them here made spiritual "Back to Menu" (menu_back) return
                # menu_unavailable before menu_hierarchy could reopen the submenu.
                _MENU_GATE_ALLOW_MISSING = frozenset({
                    "menu_faq", "menu_human", "menu_view_cart", "menu_new_arrivals",
                    "menu_back", "menu_back_parent", "main_menu",
                })
                if (
                    not exists
                    and pressed_id.startswith("menu_")
                    and pressed_id not in _MENU_GATE_ALLOW_MISSING
                ):
                    note = "That menu option is no longer available. Please type your question or ask our team for help."
                    if _send2_ready(tenant_id):
                        send_whatsapp_message(wa_id, note, tenant_id=tenant_id)
                    save_chat(wa_id, sender_name, user_text, note, "menu_unavailable")
                    await log_outgoing_message(wa_id, note, "text")
                    return
            except Exception as e:
                logger.warning(f"Could not validate menu option {pressed_id}: {e}")

            try:
                from backend.services import flow_runner
                flow_name = flow_runner.flow_for_button(wa_id, pressed_id, tenant_id=tenant_id)
                if flow_name:
                    seed = (
                        {"_trigger_text": pressed_id or user_text}
                        if flow_name in ("book_callback", "callback_request")
                        else None
                    )
                    outcome = flow_runner.start_flow(
                        wa_id, flow_name, tenant_id=tenant_id, seed=seed,
                    )
                    if outcome.get("handled") and outcome.get("messages"):
                        for msg in outcome["messages"]:
                            if _send2_ready(tenant_id):
                                send_whatsapp_message(wa_id, flow_runner.message_to_text(msg), tenant_id=tenant_id)
                        reply_text = flow_runner.messages_text(outcome["messages"])
                        save_chat(wa_id, sender_name, user_text, reply_text, "flow")
                        await log_outgoing_message(wa_id, reply_text, "text")
                        logger.info(f"FLOW_STARTED | {wa_id} | button={pressed_id} | "
                                    f"flow={outcome.get('flow')}")
                        response_time_ms = int((time.time() - start_time) * 1000)
                        log_webhook("outgoing", "/webhook/flow", json.dumps({
                            "to": wa_id, "button_id": pressed_id, "flow": outcome.get("flow")
                        }), 200, f"Flow {outcome.get('flow')} started",
                            response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
                        return
            except Exception as e:
                logger.error(f"Profile flow start failed for button {pressed_id}: {e}")

        # ── CONVERSATION LANGUAGE (EN / HI / BN) ────────────────────────
        try:
            from backend.services import conversation_language
            lang_result = await conversation_language.handle_language_action(
                wa_id,
                user_text,
                tenant_id=tenant_id,
                pressed_id=pressed_id or "",
            )
            if lang_result and lang_result.get("handled"):
                action = lang_result.get("action")
                # language_set sends confirm + menu as two WhatsApp messages —
                # persist each as its own history row (user text only on first).
                parts = [
                    str(p).strip()
                    for p in (lang_result.get("sent_messages") or [])
                    if str(p or "").strip()
                ]
                if not parts:
                    fallback = lang_result.get("sent_text") or f"[language] {action}"
                    if str(fallback).strip():
                        parts = [str(fallback).strip()]
                for idx, part in enumerate(parts):
                    save_chat(
                        wa_id,
                        sender_name,
                        user_text if idx == 0 else "",
                        part,
                        "language",
                    )
                logger.info(
                    "LANGUAGE_ACTION | %s | action=%s | lang=%s | parts=%s",
                    wa_id, action, lang_result.get("lang"), len(parts),
                )
                response_time_ms = int((time.time() - start_time) * 1000)
                log_webhook(
                    "outgoing", "/webhook/language",
                    json.dumps({"to": wa_id, "action": action}),
                    200, f"Language {action}",
                    response_time_ms=response_time_ms, wa_id=wa_id,
                    tenant_id=tenant_id, message_id=msg_id,
                )
                return
        except Exception as e:
            logger.error("Language handling failed for %r: %s", user_text, e)

        # ── REQUIRE LANGUAGE BEFORE CONTENT (spiritual language_menu) ──
        try:
            from backend.services import conversation_language
            need_lang = await conversation_language.prompt_language_if_needed(
                wa_id, tenant_id=tenant_id,
            )
            if need_lang and need_lang.get("handled"):
                save_chat(
                    wa_id, sender_name, user_text,
                    need_lang.get("sent_text") or "[language] required",
                    "language",
                )
                response_time_ms = int((time.time() - start_time) * 1000)
                log_webhook(
                    "outgoing", "/webhook/language",
                    json.dumps({"to": wa_id, "action": "language_required"}),
                    200, "Language required",
                    response_time_ms=response_time_ms, wa_id=wa_id,
                    tenant_id=tenant_id, message_id=msg_id,
                )
                return
        except Exception as e:
            logger.error("Language gate failed for %r: %s", user_text, e)

        # ── NESTED PROFILE SUBMENUS (Melas → Kumbh → topics, …) ────────
        try:
            from backend.services import menu_hierarchy
            try:
                from services import whatsapp_sender as _wa_sender
            except ImportError:
                from backend.services import whatsapp_sender as _wa_sender
            _capture = _wa_sender.begin_capture(capture_only=False)
            try:
                sub_result = await menu_hierarchy.handle_submenu_action(
                    wa_id,
                    user_text,
                    tenant_id=tenant_id,
                    pressed_id=pressed_id or "",
                )
                _submenu_sent = _wa_sender.drain_captured()
            finally:
                _wa_sender.end_capture(_capture)
            if sub_result and sub_result.get("handled"):
                action = sub_result.get("action")
                submenu_id = sub_result.get("submenu_id")
                from routing.message import _menu_as_stored_text
                sent_text = "\n\n".join(
                    part for part in (
                        str(m.get("text") or "").strip() if m.get("type") == "text"
                        else _menu_as_stored_text(m)
                        for m in _submenu_sent
                    ) if part
                ).strip()
                save_chat(
                    wa_id, sender_name, user_text,
                    sent_text, "submenu",
                )
                logger.info(
                    "SUBMENU_ACTION | %s | submenu=%s | trigger=%s",
                    wa_id, submenu_id, sub_result.get("trigger"),
                )
                response_time_ms = int((time.time() - start_time) * 1000)
                log_webhook(
                    "outgoing", "/webhook/submenu",
                    json.dumps({"to": wa_id, "submenu_id": submenu_id}),
                    200, f"Submenu {submenu_id}",
                    response_time_ms=response_time_ms, wa_id=wa_id,
                    tenant_id=tenant_id, message_id=msg_id,
                )
                return
        except Exception as e:
            logger.error("Submenu handling failed for %r: %s", user_text, e)

        # ── TOUR PACKAGE BROWSING ───────────────────────────────────────
        # The package catalogue is an interactive list menu, not a text
        # answer: a tapped row shows the package card and a booking button.
        # Handled before the informational panels so the catalogue is never
        # answered from the LLM.
        try:
            from backend.services import package_flow
            package_result = await package_flow.handle_package_action(
                wa_id, user_text, tenant_id=tenant_id, pressed_id=pressed_id or "",
            )
            if package_result and package_result.get("handled"):
                action = package_result.get("action")
                save_chat(
                    wa_id, sender_name, user_text,
                    package_result.get("sent_text") or "",
                    "package",
                )
                logger.info("PACKAGE_ACTION | %s | action=%s | package=%s", wa_id, action,
                            package_result.get("package", ""))
                response_time_ms = int((time.time() - start_time) * 1000)
                log_webhook("outgoing", "/webhook/package", json.dumps({
                    "to": wa_id, "action": action
                }), 200, f"Package {action}", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
                return
        except Exception as e:
            logger.error(f"Package browsing failed for {user_text!r}: {e}")

        # ── PROFILE-DEFINED INFORMATIONAL PANELS (Phase 3) ────────────
        # A tapped menu row whose profile entry names an intent (Technologies,
        # Portfolio, Careers, Benefits...) answers from the tenant's own
        # configured text. Only a found answer consumes the tap — everything
        # else falls through to the pipeline below unchanged.
        if pressed_id:
            try:
                from backend.services import intent_answers
                # Menu rows resolve via the profile button's intent field;
                # registry buttons carry the intent name as their id directly.
                panel_answer = (intent_answers.answer_for_button(wa_id, pressed_id, tenant_id)
                                or intent_answers.answer_for_intent(wa_id, pressed_id, tenant_id))
                if panel_answer:
                    from faq.service import synthesize_intent_answer
                    panel_answer = await synthesize_intent_answer(
                        raw_content=panel_answer,
                        intent_name=pressed_id,
                        user_query=user_text,
                        tenant_id=tenant_id,
                        wa_id=wa_id,
                    )
                    if _send2_ready(tenant_id):
                        send_whatsapp_message(wa_id, panel_answer, tenant_id=tenant_id)
                    save_chat(wa_id, sender_name, user_text, panel_answer, "intent")
                    await log_outgoing_message(wa_id, panel_answer, "text")
                    logger.info(f"PANEL_REPLY | {wa_id} | button={pressed_id}")
                    response_time_ms = int((time.time() - start_time) * 1000)
                    log_webhook("outgoing", "/webhook/panel", json.dumps({
                        "to": wa_id, "button_id": pressed_id
                    }), 200, f"Panel {pressed_id} answered",
                        response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
                    return
            except Exception as e:
                logger.error(f"Panel answer failed for button {pressed_id}: {e}")

        # ── ROUTE REGISTRY BUTTON PRESSES BY ID ─────────────────────────
        # Buttons generated from the button registry carry a machine id that
        # maps to an implemented action; execute it directly (no LLM).
        button_id, button_title = _extract_button_press(message)
        if button_id and button_id in BUTTON_REGISTRY:
            action = get_action(button_id)
            if action and await _handle_registry_button(
                wa_id, sender_name, action, start_time, tenant_id=tenant_id,
            ):
                response_time_ms = int((time.time() - start_time) * 1000)
                log_webhook("outgoing", "/webhook/button", json.dumps({
                    "to": wa_id, "button_id": button_id
                }), 200, f"Button {button_id} handled", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
                return

        # (incoming-entry logging happens once, at the top of this function — D7)

        # ── FLOW TRIGGER BY TEXT OR BUTTON (Complaints, Callbacks, Quotes) ────
        try:
            from backend.services import flow_runner
            flow_name = (
                flow_runner.flow_for_button(wa_id, pressed_id or button_id or "", tenant_id=tenant_id)
                or flow_runner.flow_for_text(wa_id, user_text, tenant_id=tenant_id)
            )
            if flow_name:
                seed = (
                    {"_trigger_text": user_text or pressed_id or button_id or ""}
                    if flow_name in ("book_callback", "callback_request")
                    else None
                )
                outcome = flow_runner.start_flow(
                    wa_id, flow_name, tenant_id=tenant_id, seed=seed,
                )
                if outcome.get("handled") and outcome.get("messages"):
                    for msg in outcome["messages"]:
                        if _send2_ready(tenant_id):
                            send_whatsapp_message(wa_id, flow_runner.message_to_text(msg), tenant_id=tenant_id)
                    reply_text = flow_runner.messages_text(outcome["messages"])
                    save_chat(wa_id, sender_name, user_text, reply_text, "flow")
                    await log_outgoing_message(wa_id, reply_text, "text")
                    logger.info(f"FLOW_STARTED | {wa_id} | flow={outcome.get('flow')}")
                    response_time_ms = int((time.time() - start_time) * 1000)
                    log_webhook("outgoing", "/webhook/flow", json.dumps({
                        "to": wa_id, "flow": outcome.get("flow")
                    }), 200, f"Flow {outcome.get('flow')} started", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
                    return
        except Exception as e:
            logger.error(f"Flow trigger check failed for {user_text!r}: {e}")

        response = await process_message(user_text, wa_id, raw_message=message, tenant_id=tenant_id)
        response_text = response.get("answer", "")
        media_url = response.get("media_url")
        media_type = response.get("media_type")
        whatsapp_sent = response.get("whatsapp_sent", False)
        route = response.get("query_type", "faq")
        interactive = response.get("interactive")
        # Persist the exact WhatsApp-visible copy for greeting/menu replies.
        # Do NOT overwrite a real answer that only attaches fallback menu buttons.
        if isinstance(interactive, dict) and (
            not str(response_text or "").strip()
            or str(route or "").strip().lower() in ("greeting", "menu")
        ):
            try:
                from routing.message import _menu_as_stored_text
                stored = _menu_as_stored_text(interactive)
            except Exception:
                stored = ""
            if not stored:
                body = (interactive.get("body") or interactive.get("text") or "").strip()
                sections = interactive.get("sections") or []
                if sections:
                    stored = format_list_menu_as_text(
                        body, sections, interactive.get("footer")
                    )
                    header = (interactive.get("header") or "").strip()
                    if header and header.lower() not in stored.lower():
                        stored = f"*{header}*\n\n{stored}".strip()
                else:
                    stored = body
            if stored:
                response_text = stored
        if str(route or "").strip().lower() in ("greeting", "menu") and not str(response_text or "").strip():
            try:
                from services.menu_service import get_greeting_menu
                from routing.message import _menu_as_stored_text
                response_text = _menu_as_stored_text(
                    get_greeting_menu(wa_id, tenant_id=tenant_id) or {}
                ) or response_text
            except Exception as grex:
                logger.error(
                    "GREETING_RESPONSE_EMPTY | wa=%s | tenant=%s | interactive=%s | err=%s",
                    wa_id, tenant_id, bool(interactive), grex,
                )
            if not str(response_text or "").strip():
                logger.error(
                    "GREETING_RESPONSE_EMPTY | wa=%s | tenant=%s | interactive=%s",
                    wa_id, tenant_id, bool(interactive),
                )
        # Log outgoing response to company API
        await log_outgoing_message(wa_id, response_text, msg_type)
        logger.info(
            "process_message returned: media_url=%s, media_type=%s, whatsapp_sent=%s, "
            "route=%s, response_len=%s",
            media_url, media_type, whatsapp_sent, route, len(str(response_text or "")),
        )
        save_chat(
            wa_id, sender_name, user_text, response_text, route, tenant_id=tenant_id
        )

        # Prefer sending the file when media_url is present. Drop the redundant
        # "View/Download Document" button only when we will send the media
        # ourselves (avoids a second tap that re-fetches the same file).
        if (
            media_url
            and media_type
            and isinstance(interactive, dict)
            and interactive.get("buttons")
        ):
            kept = [
                b for b in interactive["buttons"]
                if (b.get("reply") or {}).get("id") != DOCUMENT_BUTTON_ID
            ]
            interactive = {"type": "button", "buttons": kept} if kept else None

        send_status = "skipped"
        if whatsapp_sent:
            send_status = "sent_by_kb_bot"
            logger.info(f"KB bot already sent interactive reply to {wa_id}")
        elif _send2_ready(tenant_id):
            is_direct = is_direct_media_query(user_text)

            if is_direct and config.SEND_MEDIA:
                # Catalogue / new-arrival / product-list query.
                # Prefer delivering the catalogue PDF/media when present, then
                # fall through to list/summary UI so the user still gets choices.
                if media_url and media_type:
                    resolved = _resolve_public(media_url) or _resolve_media_url(media_url)
                    media_type_n = _normalize_msg_type(media_type)
                    if response_text:
                        send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                    media_sent = send_whatsapp_message(wa_id, resolved, media_type_n, tenant_id=tenant_id)
                    send_status = "sent_catalog_media" if media_sent else "failed_catalog_media"
                    logger.info(f"CATALOG_MEDIA_SENT | {wa_id} | ok={media_sent} | type={media_type_n}")
                elif interactive and interactive.get("type") == "list" and interactive.get("sections"):
                    menu_body = interactive.get("body", "")
                    if not menu_body:
                        if response_text:
                            send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                        menu_body = "Please select an option below:"
                    list_header = interactive.get("header") or ""
                    if not str(list_header).strip():
                        try:
                            from services.menu_service import resolve_menu_header
                            list_header = resolve_menu_header(wa_id, tenant_id)
                        except Exception:
                            list_header = ""
                    list_sent = send_whatsapp_list_menu(
                        wa_id,
                        list_header,
                        menu_body,
                        interactive.get("button_text") or interactive.get("button", "Menu"),
                        interactive.get("sections", []),
                        interactive.get("footer", ""),
                        tenant_id=tenant_id,
                    )
                    send_status = "sent_list" if list_sent else "failed_list"
                    logger.info(f"CATALOG_LIST_SENT | {wa_id} | ok={list_sent}")
                    if not list_sent:
                        fallback = format_list_menu_as_text(
                            menu_body or response_text,
                            interactive.get("sections") or [],
                            interactive.get("footer"),
                        )
                        if fallback:
                            send_whatsapp_message(wa_id, fallback, tenant_id=tenant_id)
                            send_status = "sent_list_text_fallback"
                else:
                    summary = build_catalog_text_fallback(user_text)
                    if summary:
                        sent = send_whatsapp_interactive(
                            wa_id, summary["text"], summary["buttons"], tenant_id=tenant_id,
                        )
                        send_status = "sent_catalog_summary" if sent else "sent_catalog_summary_failed"
                        logger.info(f"CATALOG_SUMMARY_SENT | {wa_id}")
                        if not sent and summary.get("text"):
                            send_whatsapp_message(wa_id, summary["text"], tenant_id=tenant_id)
                            send_status = "sent_catalog_summary_text"
                    elif response_text:
                        send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                        send_status = "sent"
            elif interactive and interactive.get("type") == "button" and interactive.get("buttons"):
                buttons = interactive["buttons"]
                # Image (or video/document) + buttons: one bubble. Buttons
                # alone, or media with no buttons, stay on today's branches.
                header_media = _reply_button_header(media_url, media_type)
                sent = send_whatsapp_interactive(
                    wa_id, response_text, buttons, tenant_id=tenant_id,
                    header_media=header_media,
                )
                send_status = "sent_interactive" if sent else "failed_interactive"
                logger.info(f"Interactive button reply {'sent' if sent else 'failed'} to {wa_id}")
                if not sent:
                    if media_url and media_type:
                        media_url = _resolve_media_url(media_url)
                        media_type = _normalize_msg_type(media_type)
                        media_sent = send_whatsapp_message(wa_id, media_url, media_type, tenant_id=tenant_id)
                        if media_sent:
                            send_status = "sent_media_fallback"
                        else:
                            send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                            send_status = "sent_text_fallback"
                    else:
                        send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                        send_status = "sent_text_fallback"
                    logger.info(f"Fallback after interactive fail: {send_status} to {wa_id}")
            elif interactive and interactive.get("type") == "list" and interactive.get("sections"):
                # List body already carries the greeting/menu copy. Sending
                # response_text first produced a second, different WhatsApp bubble.
                menu_body = interactive.get("body", "") or response_text or "Please select an option below:"
                list_header = interactive.get("header") or ""
                if not str(list_header).strip():
                    try:
                        from services.menu_service import resolve_menu_header
                        list_header = resolve_menu_header(wa_id, tenant_id)
                    except Exception:
                        list_header = ""
                list_sent = send_whatsapp_list_menu(
                    wa_id,
                    list_header,
                    menu_body,
                    interactive.get("button_text") or interactive.get("button", "Menu"),
                    interactive.get("sections", []),
                    interactive.get("footer", ""),
                    tenant_id=tenant_id,
                )
                send_status = "sent_list" if list_sent else "failed_list"
                logger.info(f"Interactive list reply {'sent' if list_sent else 'failed'} to {wa_id}")
                if not list_sent:
                    fallback = format_list_menu_as_text(
                        menu_body or response_text,
                        interactive.get("sections") or [],
                        interactive.get("footer"),
                    )
                    if fallback:
                        send_whatsapp_message(wa_id, fallback, tenant_id=tenant_id)
                        send_status = "sent_list_text_fallback"
                        logger.info(f"Fallback after list fail: numbered text to {wa_id}")
            elif media_url and media_type:
                # Deliver attached FAQ/KB media when present (backend PUBLIC_BASE_URL).
                media_url = _resolve_public(media_url) or _resolve_media_url(media_url)
                media_type = _normalize_msg_type(media_type)
                send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                media_sent = send_whatsapp_message(wa_id, media_url, media_type, tenant_id=tenant_id)
                send_status = "sent_media" if media_sent else "failed_media"
            else:
                send_whatsapp_message(wa_id, response_text, tenant_id=tenant_id)
                send_status = "sent"
        else:
            logger.info(
                "SEND2 credentials unresolved - reply skipped "
                "(tenant=%s; check admins/vault in DB, not .env)",
                tenant_id or "(none)",
            )

        response_time_ms = int((time.time() - start_time) * 1000)
        log_webhook("outgoing", "/webhook/reply", json.dumps({
            "to": wa_id, "response": response_text
        }), 200, f"Reply {send_status} to {sender_name}", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
    except Exception as e:
        logger.error(f"Webhook processing error: {e}", exc_info=True)
        response_time_ms = int((time.time() - start_time) * 1000)
        log_webhook("incoming", "/webhook", json.dumps({"message_id": msg_id, "error": str(e)}), 500, f"Error: {e}", response_time_ms=response_time_ms, wa_id=wa_id, tenant_id=tenant_id, message_id=msg_id)
    finally:
        # A second notification is emitted after bot/flow processing has
        # completed, so the selected transcript also refreshes after the
        # outbound response is persisted.
        try:
            from services.inbox_events import publish_inbox_event
            publish_inbox_event(tenant_id, wa_id, "inbound_processed")
        except Exception as exc:
            logger.debug("Could not publish processed inbox event for %s: %s", wa_id, exc)


@router.get("")
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    logger.info(f"Webhook verification request: mode={hub_mode}, token={hub_verify_token}")
    log_webhook("incoming", "/webhook/verify", json.dumps({
        "hub_mode": hub_mode, "hub_verify_token": hub_verify_token, "hub_challenge": hub_challenge
    }), None, "Meta verification ping")

    if hub_mode == "subscribe" and hub_verify_token == config.WHATSAPP_VERIFY_TOKEN:
        logger.info("Webhook verified successfully")
        log_webhook("outgoing", "/webhook/verify", hub_challenge, 200, "Verification OK - returned challenge")
        return PlainTextResponse(content=str(hub_challenge))

    logger.warning(f"Webhook verification FAILED: mode={hub_mode}, token={hub_verify_token}")
    log_webhook("outgoing", "/webhook/verify", "Verification failed", 403, "Token mismatch")
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.body()
    raw_payload = body.decode("utf-8", errors="replace")
    app_secret = os.getenv("META_APP_SECRET") or os.getenv("WHATSAPP_APP_SECRET")
    headers = getattr(request, "headers", None) or {}
    try:
        signature = headers.get("x-hub-signature-256", "")
    except Exception:
        signature = ""
    if app_secret:
        expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        if not signature or not hmac.compare_digest(expected, signature):
            logger.warning("Rejected WhatsApp webhook with invalid signature")
            raise HTTPException(status_code=403, detail="Invalid webhook signature")
    elif os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "development")).lower() in {"prod", "production"}:
        logger.error("META_APP_SECRET is required in production")
        raise HTTPException(status_code=503, detail="Webhook signature verification is not configured")
    else:
        logger.warning("META_APP_SECRET is not configured; webhook signature verification is disabled")
    logger.info("Incoming webhook payload (%s bytes)", len(raw_payload))

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as e:
        logger.error(f"Invalid JSON payload: {e}")
        log_webhook("incoming", "/webhook", raw_payload[:2000], 400, f"JSON decode error: {e}")
        raise HTTPException(status_code=400, detail="Invalid JSON")

    if payload.get("object") != "whatsapp_business_account":
        # Hookdeck tee/outbound echoes often land here with object=None — they
        # are not inbound customer messages and must not trigger a bot reply.
        logger.info(
            "WEBHOOK_IGNORED_NON_WABA | object=%r | bytes=%d",
            payload.get("object"), len(raw_payload),
        )
        log_webhook("incoming", "/webhook", raw_payload[:2000], 200, f"Ignored non-WABA object: {payload.get('object')}")
        return {"status": "ignored", "object": payload.get("object")}

    entry = payload.get("entry") or [{}]
    changes = (entry[0].get("changes") or [{}])[0]
    value = changes.get("value") or {}
    meta = value.get("metadata") or {}
    business_display = str(meta.get("display_phone_number") or "")
    business_phone_id = str(meta.get("phone_number_id") or "")
    entry_id = str((entry[0] or {}).get("id") or "")
    # Which business WhatsApp line this webhook hit (matched to tenants.waba_phone_id).
    logger.info(
        "WEBHOOK_BUSINESS_NUMBER | display_phone_number=%s | phone_number_id=%s | entry_id=%s | "
        "has_messages=%s | has_statuses=%s | payload_preview=%s",
        business_display or "(none)",
        business_phone_id or "(none)",
        entry_id or "(none)",
        "messages" in value,
        "statuses" in value,
        raw_payload[:1500],
    )

    if "statuses" in value:
        status = value["statuses"][0]
        logger.info(
            "STATUS_CALLBACK | msg_id=%s | status=%s | sent_from_display=%s | "
            "sent_from_phone_number_id=%s | customer=%s",
            status.get("id"),
            status.get("status"),
            business_display or "(none)",
            business_phone_id or "(none)",
            status.get("recipient_id") or "?",
        )
        logger.info(f"Status callback: id={status.get('id')} status={status.get('status')} "
                    f"timestamp={status.get('timestamp')}")
        log_webhook("incoming", "/webhook/status", json.dumps(status), 200,
                    f"Status: {status.get('status')} for msg_id: {status.get('id')} "
                    f"from_display={business_display}",
                    wa_id=status.get("recipient_id"), message_id=status.get("id"))
        return {"status": "ok", "type": "status"}

    if "messages" not in value:
        log_webhook("incoming", "/webhook", raw_payload[:3000], 200, "No messages or statuses in payload")
        return {"status": "no_messages"}

    # Hybrid inbound: Meta webhook (auto) + Send2 poller (spiritual / other
    # CPaaS logins). Do not drop webhook traffic when poller is on — message-id
    # dedup prevents double replies if both paths see the same chat.
    try:
        from services.incoming_listener import read_poller_enabled
        poller_on = read_poller_enabled()
    except Exception:
        try:
            from backend.services.incoming_listener import read_poller_enabled
            poller_on = read_poller_enabled()
        except Exception:
            poller_on = os.getenv("SEND2_POLLER_ENABLED", "1").strip().lower() not in (
                "0", "false", "no", "off",
            )
    if poller_on:
        msg0 = (value.get("messages") or [{}])[0] or {}
        logger.debug(
            "WEBHOOK_WITH_POLLER | msg_id=%s | type=%s — handling webhook; "
            "poller will skip duplicates",
            msg0.get("id", ""), msg0.get("type", ""),
        )

    message = value["messages"][0]
    contact = (value.get("contacts") or [{}])[0]

    wa_id = contact.get("wa_id", "")
    sender_name = (contact.get("profile") or {}).get("name", "Unknown")
    msg_type = message.get("type", "")
    msg_id = message.get("id", "")

    if msg_type == "text":
        user_text = message["text"]["body"]
    elif msg_type == "interactive":
        interactive = message.get("interactive", {})
        interactive_type = interactive.get("type", "")
        if interactive_type == "button_reply":
            user_text = interactive.get("button_reply", {}).get("title", "[Button]")
        elif interactive_type == "list_reply":
            user_text = interactive.get("list_reply", {}).get("title", "[List item]")
        else:
            user_text = f"[{msg_type}:{interactive_type}]"
        logger.info(f"Interactive reply: type={interactive_type} text={user_text[:100]}")
    elif msg_type == "location":
        loc = message.get("location") or {}
        user_text = (
            f"[location {loc.get('latitude')},{loc.get('longitude')}"
            f" {loc.get('name') or loc.get('address') or ''}]".strip()
        )
    else:
        user_text = f"[{msg_type} message]"

    logger.info(f"Incoming message from {sender_name} ({wa_id}): {user_text[:100]}")
    logger.info(
        "MSG_IN | received_on=%s | phone_number_id=%s | customer=%s | type=%s | text=%s",
        business_display or "(none)",
        business_phone_id or "(none)",
        wa_id or "?",
        msg_type or "?",
        (user_text or "")[:120],
    )
    log_webhook("incoming", "/webhook/message", json.dumps({
        "wa_id": wa_id, "sender_name": sender_name, "type": msg_type,
        "message": user_text, "message_id": msg_id
    }), 200, f"Message from {sender_name}", wa_id=wa_id, message_id=msg_id)

    if _is_duplicate(msg_id, wa_id):
        logger.info(
            "NO_REPLY | reason=duplicate_message_id | msg_id=%s | customer=%s | "
            "received_on=%s — reuse a NEW wamid.id for manual tests",
            msg_id, wa_id, business_display or "(none)",
        )
        return {"status": "ok", "type": "duplicate"}

    # Content fingerprint only matters when Meta webhook + send2 poller can both
    # deliver the same "hi" with different ids. With poller off, message-id dedup
    # is enough — otherwise retests of "Hi"/"menu" get silenced with no reply.
    try:
        from services.incoming_listener import read_poller_enabled
        _poller_for_dedup = read_poller_enabled()
    except Exception:
        try:
            from backend.services.incoming_listener import read_poller_enabled
            _poller_for_dedup = read_poller_enabled()
        except Exception:
            _poller_for_dedup = os.getenv("SEND2_POLLER_ENABLED", "1").strip().lower() not in (
                "0", "false", "no", "off",
            )
    if _poller_for_dedup:
        try:
            from backend.services.dedup import is_duplicate_content
            if is_duplicate_content(
                wa_id, user_text, business_number=business_display or business_phone_id or "",
            ):
                logger.info(
                    "NO_REPLY | reason=duplicate_content | customer=%s | received_on=%s | text=%r",
                    wa_id, business_display or "(none)", (user_text or "")[:40],
                )
                return {"status": "ok", "type": "duplicate_content"}
        except Exception as exc:
            logger.debug(f"content dedup unavailable: {exc}")
    else:
        logger.info(
            "CONTENT_DEDUP_SKIP | poller_off | customer=%s | received_on=%s | text=%r",
            wa_id, business_display or "(none)", (user_text or "")[:40],
        )

    # Resolve the owning tenant from the inbound WABA phone-id before the
    # background task, so chat history and state are stamped with it.
    try:
        from shared.tenancy.resolver import resolve_tenant_from_payload
        tenant_id = resolve_tenant_from_payload(payload)
    except Exception as exc:
        logger.error("Tenant resolution failed; dropping inbound message: %s", exc)
        tenant_id = None

    logger.info(
        "WEBHOOK_ROUTE | wa_id=%s | msg_id=%s | display_phone_number=%s | phone_number_id=%s | "
        "resolved_tenant=%s",
        wa_id or "?",
        msg_id or "?",
        business_display or "(none)",
        business_phone_id or "(none)",
        tenant_id or "(unrouted)",
    )

    if not tenant_id:
        logger.warning(
            "WEBHOOK_UNROUTED | wa_id=%s | msg_id=%s | no active tenant is bound to the WABA phone id",
            wa_id or "?",
            msg_id or "?",
        )
        log_webhook(
            "incoming",
            "/webhook/message",
            json.dumps({"wa_id": wa_id, "message_id": msg_id}),
            200,
            "Ignored: no active tenant bound to WABA phone id",
            wa_id=wa_id, message_id=msg_id,
        )
        return {"status": "ignored", "type": "unbound_tenant"}

    # Campaign consent wins over everything else: a STOP must unsubscribe even
    # mid-flow, and the contact must not get a marketing reply afterwards.
    if _handle_campaign_opt_out(user_text, wa_id, sender_name, tenant_id):
        return {"status": "ok", "type": "campaign_consent"}

    waba_phone = re.sub(r"\D", "", business_display or "")
    waba_phone_id = re.sub(r"\D", "", business_phone_id or "")
    if not waba_phone:
        waba_phone = waba_phone_id
    background_tasks.add_task(
        _process_and_reply,
        wa_id, sender_name, user_text, msg_type, message, msg_id, tenant_id,
        waba_phone, waba_phone_id,
    )
    return {"status": "ok", "type": "accepted"}
