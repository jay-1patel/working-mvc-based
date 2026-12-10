"""
Unified orchestrator.

The main entry point for incoming WhatsApp messages. This module acts as a
router: based on the user type (B2B distributor vs B2C customer) it delegates
to the correct modular persona workflow and persists the resulting FSM state.

Shared infrastructure (WhatsApp sender, database context, RAG) is reused —
no duplication here.

This function captures every outgoing message via services.whatsapp_sender.
Callers can request capture-only mode when they own outbound delivery.
"""

import json
import logging
import re

from database import get_db_context, get_user_state, set_user_state
from services.whatsapp_sender import begin_capture, drain_captured, end_capture

logger = logging.getLogger("orchestrator")

_PILGRIM_CTX_KEYS = (
    "preferred_lang",
    "preferred_lang_set",
    "active_submenu_id",
    "submenu_stack",
)


def _keep_pilgrim_context(wa_id: str, tenant_id: str | None) -> tuple[dict, str | None]:
    """Preserve language + nested menu navigation across hi/menu resets."""
    keep_ctx: dict = {}
    keep_lang = None
    try:
        cur = get_user_state(wa_id, tenant_id=tenant_id) or {}
        cur_ctx = cur.get("context_json") if isinstance(cur.get("context_json"), dict) else {}
        for key in _PILGRIM_CTX_KEYS:
            if key in cur_ctx:
                keep_ctx[key] = cur_ctx[key]
        # Prefer menu-selected language over a stale ``lang`` column (often
        # forced to ``en`` by older saves).
        preferred = str(keep_ctx.get("preferred_lang") or "").strip().lower()
        if preferred in ("en", "hi", "bn"):
            keep_lang = preferred
        else:
            col = str(cur.get("lang") or "").strip().lower()
            keep_lang = col if col in ("en", "hi", "bn") else None
    except Exception:
        logger.debug("pilgrim context preserve skipped | wa=%s", wa_id, exc_info=True)
    return keep_ctx, keep_lang


def _merge_pilgrim_context(wa_id: str, tenant_id: str | None, context: dict | None) -> dict:
    """Ensure B2C handlers that return ``context: {}`` do not wipe language/menu stack."""
    merged = dict(context or {})
    keep_ctx, _keep_lang = _keep_pilgrim_context(wa_id, tenant_id)
    for key in _PILGRIM_CTX_KEYS:
        if key not in merged or merged.get(key) in (None, "", [], {}):
            if key in keep_ctx:
                merged[key] = keep_ctx[key]
    return merged


def _lang_column_for_context(context: dict | None, fallback: str | None = None) -> str:
    """Persist ``user_states.lang`` from preferred_lang, not a hardcoded English."""
    preferred = str((context or {}).get("preferred_lang") or "").strip().lower()
    if preferred in ("en", "hi", "bn"):
        return preferred
    fb = str(fallback or "").strip().lower()
    if fb in ("en", "hi", "bn"):
        return fb
    return "en"


async def _send_answer_then_buttons(wa_id: str, answer: str, buttons: list, tenant_id: str = None) -> None:
    """Answer text first (split at the send2 text limit), then buttons as their own message."""
    from routing.whatsapp import _chunk_text
    from services.whatsapp_sender import send_button_message, send_text_message
    for part in _chunk_text(answer) or [answer]:
        await send_text_message(wa_id, part, tenant_id=tenant_id)
    if buttons:
        try:
            from services.conversation_language import get_preferred_lang, ui
            body = ui("choose_option", get_preferred_lang(wa_id, tenant_id) or "en")
        except Exception:
            body = "What would you like help with?"
        await send_button_message(wa_id, body, buttons, tenant_id=tenant_id)


async def process_incoming_message(
    wa_id: str, message: str, *, capture_only: bool = False, tenant_id: str = None
) -> dict:
    """Route a single incoming message through the correct persona workflow.

    Returns a dict describing the outcome:
        {
            "messages": [ {type: text|buttons|list, ...}, ... ],
            "new_state": str | None,
            "human_handover": bool,
            "user_type": "b2b" | "b2c" | None,
            "status": "processed" | "ignored" | "error",
            "error": str | None,
        }
    """
    # Capture every outgoing message produced while processing this message.
    capture_tokens = begin_capture(capture_only=capture_only)

    try:
        return await _process_captured_message(wa_id, message, tenant_id=tenant_id)
    finally:
        end_capture(capture_tokens)


def _is_distributor(wa_id: str) -> bool:
    try:
        from db.distributors_ops import distributor_exists_globally
    except ImportError:
        from backend.db.distributors_ops import distributor_exists_globally
    return distributor_exists_globally(wa_id)


async def _send_b2b_menu(wa_id: str):
    """Send the distributor main menu."""
    from services.whatsapp_sender import send_list_menu
    from bots.distributor_b2b import menus

    await send_list_menu(wa_id, **menus.get_dist_main_menu())


async def _send_b2c_menu(wa_id: str, tenant_id: str = None):
    """Send active tenant's published profile menu using Smart Switch (Buttons <=3, List >3)."""
    from bots.customer_b2c import menus
    from services.whatsapp_sender import send_list_menu, send_button_message

    # Greeting / main menu clears pending offering follow-up context.
    try:
        try:
            from services.offerings_flow import clear_offerings_context
        except ImportError:
            from backend.services.offerings_flow import clear_offerings_context
        clear_offerings_context(wa_id)
    except Exception:
        logger.exception("OFFERINGS_CONTEXT_CLEAR_FAILED | wa=%s", wa_id)

    menu_payload = menus.get_main_menu(wa_id, tenant_id=tenant_id)
    if menu_payload.get("type") == "buttons":
        await send_button_message(
            wa_id,
            body=menu_payload.get("text", "Options"),
            buttons=menu_payload.get("buttons", []),
            tenant_id=tenant_id,
        )
    else:
        await send_list_menu(
            wa_id,
            header=menu_payload.get("header", ""),
            body=menu_payload.get("body", "What would you like to explore today?"),
            button_text=menu_payload.get("button_text", "Show Options"),
            sections=menu_payload.get("sections", []),
            tenant_id=tenant_id,
        )


async def _process_captured_message(wa_id: str, message: str, tenant_id: str = None) -> dict:
    # 1. Human handover must run before tenant routing. Otherwise a missing
    # tenant short-circuits with "ignored" and typing *hi* never resumes the bot.
    st = get_user_state(wa_id)
    user_state = (
        st.get("state"),
        json.dumps(st.get("context_json") or {}),
        st.get("human_handover") or 0,
    )

    if user_state and user_state[2] == 1:  # human_handover is True
        try:
            from shared.handover import HANDOVER_BOT_RESUME, wants_bot_resume
        except ImportError:  # pragma: no cover
            from handover import HANDOVER_BOT_RESUME, wants_bot_resume  # type: ignore

        if wants_bot_resume(message):
            try:
                from database import set_human_handover
                set_human_handover(wa_id, False)
            except Exception as exc:
                logger.error(f"Failed to clear handover for {wa_id}: {exc}")
            try:
                from services.whatsapp_sender import send_text_message
                await send_text_message(wa_id, HANDOVER_BOT_RESUME, tenant_id=tenant_id)
            except Exception as exc:
                logger.debug(f"Could not send handover resume ack: {exc}")
            logger.info(f"HANDOVER_RESUMED | {wa_id} | user requested bot resume")
            # Fall through to normal bot processing below.
        else:
            # Waiting for a human agent — stay silent (save happens at webhook).
            return {
                "messages": [],
                "new_state": None,
                "human_handover": True,
                "user_type": None,
                "status": "ignored",
                "error": None,
            }

    # Customer directory: whoever talks to the bot gets a record on their very
    # first message, whichever channel delivered it (Meta webhook, send2 push,
    # or the send2 poller). Keyed on (tenant_id, wa_id) so nobody is duplicated
    # and later messages only refresh the row.
    try:
        from shared.tenancy.resolver import resolve_effective_tenant_id

        # Active Test Tenant from the admin Tenants page always wins over a
        # phone-bound hint from the poller/webhook. That is what makes
        # "Activate on WhatsApp" switch the live bot immediately.
        effective_tenant = resolve_effective_tenant_id(
            wa_id,
            tenant_id,
            allow_test_override=True,
        )
    except Exception as exc:
        logger.exception("ORCH_TENANT_RESOLUTION_FAILED | wa_id=%s", wa_id)
        return {
            "messages": [],
            "new_state": None,
            "human_handover": False,
            "user_type": None,
            "status": "error",
            "error": f"Tenant resolution failed: {exc}",
        }

    if not effective_tenant:
        logger.warning("ORCH_UNROUTED | wa_id=%s | no active tenant", wa_id)
        return {
            "messages": [],
            "new_state": None,
            "human_handover": False,
            "user_type": None,
            "status": "ignored",
            "error": "No active tenant is assigned to this WhatsApp number.",
        }

    tenant_id = effective_tenant
    try:
        from database import set_request_tenant, set_request_waba_phone, touch_customer

        set_request_tenant(effective_tenant)
        tenant_id = effective_tenant
        # Prefer already-set inbound display_phone_number; else tenant DB binding.
        try:
            from database import get_request_waba_phone
            if not (get_request_waba_phone() or "").strip():
                from shared.tenancy import store as tenancy_store
                row = tenancy_store.get_tenant(effective_tenant) or {}
                set_request_waba_phone(row.get("waba_phone_id") or "")
        except Exception:
            logger.debug("ORCH_WABA_PHONE_SKIP | tenant=%s", effective_tenant, exc_info=True)
        touch_customer(effective_tenant, wa_id, "")
        try:
            from shared.tenancy.resolver import active_test_tenant_id
            _active = active_test_tenant_id()
        except Exception:
            _active = None
        if _active and _active == effective_tenant:
            logger.info(
                "ORCH_TENANT | wa_id=%s | tenant=%s | source=active_test_tenant",
                wa_id, effective_tenant,
            )
        else:
            logger.info("ORCH_TENANT | wa_id=%s | tenant=%s", wa_id, effective_tenant)
        try:
            from backend.services import state_manager as sm
            # Stamp this WhatsApp user to the activated tenant so FAQ/KB
            # never fall back to another brand mid-conversation.
            sm.set_tenant(wa_id, effective_tenant)
        except Exception:
            try:
                from services import state_manager as sm
                sm.set_tenant(wa_id, effective_tenant)
            except Exception:
                logger.exception("SET_TENANT_FALLBACK_FAILED | wa=%s tenant=%s", wa_id, effective_tenant)
    except Exception as exc:
        logger.debug(f"Could not touch customer {wa_id}: {exc}")

    # A new inbound message reopens a conversation that was previously resolved,
    # so it reappears in the live inbox instead of staying hidden forever.
    try:
        from database import reopen_conversation_on_inbound
        reopen_conversation_on_inbound(wa_id, effective_tenant)
    except Exception as exc:
        logger.warning("Could not reopen conversation for %s: %s", wa_id, exc)

    # 1b. Check Tenant Profile Intents, Flows, and Services
    try:
        from shared.tenancy.resolver import resolve_effective_tenant_id, resolve_tenant_for_user
        try:
            from services import intent_answers, flow_runner, service_answers
        except ImportError:
            from backend.services import intent_answers, flow_runner, service_answers
        from services.whatsapp_sender import send_text_message
        from database import set_request_tenant

        tenant_id = resolve_effective_tenant_id(wa_id, tenant_id)
        set_request_tenant(tenant_id)

        # 0. Check Main Menu & Cancel triggers
        clean_btn = (message or "").strip().lower()
        clean_btn = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", clean_btn).strip()
        is_menu_cmd = (
            clean_btn in ("main menu", "menu", "show options", "options", "start", "hi", "hello", "hey", "restart", "start over")
            or message in ("main_menu", "menu_main", "menu_start")
        )
        is_cancel_cmd = clean_btn in (
            "cancel", "stop", "exit", "quit", "abort", "back", "home", "leave", "close", "nevermind", "never mind"
        )

        # Resolve persona before hi/menu shortcuts so distributors never get B2C menus.
        is_b2b = _is_distributor(wa_id)
        menu_state = "B2B_MAIN_MENU" if is_b2b else "B2C_MAIN_MENU"
        menu_user_type = "b2b" if is_b2b else "b2c"

        if is_menu_cmd or is_cancel_cmd:
            flow_runner.clear_flow(wa_id)
            keep_ctx, keep_lang = _keep_pilgrim_context(wa_id, tenant_id)
            set_user_state(
                wa_id, menu_state, keep_ctx, lang=keep_lang, tenant_id=tenant_id,
            )
            if is_cancel_cmd:
                await send_text_message(
                    wa_id,
                    "Okay, I've cancelled that. Type *menu* anytime to see options, or feel free to ask any question! 🙏",
                    tenant_id=tenant_id,
                )
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": menu_state,
                    "human_handover": False,
                    "user_type": menu_user_type,
                    "error": None,
                }
            if is_b2b:
                await _send_b2b_menu(wa_id)
            else:
                await _send_b2c_menu(wa_id, tenant_id=tenant_id)
            return {
                "status": "processed",
                "messages": drain_captured(),
                "new_state": menu_state,
                "human_handover": False,
                "user_type": menu_user_type,
                "error": None,
            }

        # If user clicked a menu or action button, clear any stale flow & state first.
        # Keep preferred_lang — wiping it made nested menus fall back to English
        # after Hindi/Bengali was chosen (Send2 often returns menu_* ids on tap).
        if message and (message.startswith(("menu_", "b2c_", "flow:", "flow_")) or clean_btn.startswith("menu_")):
            flow_runner.clear_flow(wa_id)
            keep_ctx, keep_lang = _keep_pilgrim_context(wa_id, tenant_id)
            set_user_state(
                wa_id, menu_state, keep_ctx, lang=keep_lang, tenant_id=tenant_id,
            )
            user_state = (menu_state, json.dumps(keep_ctx))

        # 1. If user is currently running a flow, advance the flow with their reply
        if flow_runner.is_running(wa_id):
            outcome = flow_runner.handle_reply(wa_id, message, tenant_id=tenant_id)
            if outcome and outcome.get("handled"):
                if outcome.get("messages"):
                    from services.whatsapp_sender import send_button_message
                    for msg in outcome["messages"]:
                        if isinstance(msg, dict) and msg.get("type") == "buttons":
                            await send_button_message(wa_id, msg.get("text", ""), msg.get("buttons", []), tenant_id=tenant_id)
                        else:
                            await send_text_message(wa_id, msg, tenant_id=tenant_id)
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": user_state[0] if user_state else None,
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
            # Greeting reset or topic switch: clear form and fall through once.
            # Greeting already maps to is_menu_cmd above on the next path —
            # here we only clear leftover flow state.
            if outcome and not outcome.get("handled"):
                flow_runner.clear_flow(wa_id)
                keep_ctx, keep_lang = _keep_pilgrim_context(wa_id, tenant_id)
                set_user_state(
                    wa_id, "B2C_MAIN_MENU", keep_ctx, lang=keep_lang, tenant_id=tenant_id,
                )
                user_state = ("B2C_MAIN_MENU", json.dumps(keep_ctx))
                if outcome.get("greeting_reset"):
                    await _send_b2c_menu(wa_id, tenant_id=tenant_id)
                    return {
                        "status": "processed",
                        "messages": drain_captured(),
                        "new_state": "B2C_MAIN_MENU",
                        "human_handover": False,
                        "user_type": "b2c",
                        "error": None,
                    }

        # 1b. Brochure / PDF ask — only files uploaded as brochure (admin_files /
        # profile brochure_url). Never product image cards or extracted media.
        try:
            try:
                from services.brochure_service import is_brochure_ask, send_relevant_brochure
            except ImportError:
                from backend.services.brochure_service import is_brochure_ask, send_relevant_brochure
            if is_brochure_ask(message, tenant_id=tenant_id):
                pressed = message if (message or "").startswith("menu_") else None
                sent = send_relevant_brochure(
                    wa_id,
                    query=message,
                    tenant_id=tenant_id,
                    button_id=pressed,
                )
                if not sent:
                    await send_text_message(
                        wa_id,
                        "Sorry, I don't have a brochure PDF available right now. "
                        "Please type *hi* for the menu, or ask our team.",
                        tenant_id=tenant_id,
                    )
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.warning("brochure request failed for %s: %s", wa_id, exc, exc_info=True)

        # 1b2. Stale WhatsApp list rows from a previous brand / old menu publish.
        # Must run *before* offerings browse — otherwise a foreign \"Our Services\"
        # tap still opens the active tenant catalogue (feels like multi-reply).
        try:
            from bots.customer_b2c.workflows import _is_stale_foreign_menu_tap
            if _is_stale_foreign_menu_tap(message, tenant_id):
                logger.info(
                    "STALE_FOREIGN_MENU_TAP | wa_id=%s | tenant=%s | q=%r",
                    wa_id, tenant_id, (message or "")[:80],
                )
                from bots.customer_b2c.workflows import _send_main_menu
                await _send_main_menu(
                    wa_id,
                    tenant_id=tenant_id,
                    body_prefix=(
                        "That option was from a previous brand menu. "
                        "Here is the *current* menu:\n\n"
                    ),
                )
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.debug(f"stale foreign menu check failed for {wa_id}: {exc}")

        # 1b3. Conversation language picker (EN / HI / BN) — sets preferred
        # language then re-sends the tenant main/content menu.
        try:
            try:
                from services import conversation_language
            except ImportError:
                from backend.services import conversation_language
            lang_result = await conversation_language.handle_language_action(
                wa_id, message, tenant_id=tenant_id, pressed_id="",
            )
            if lang_result and lang_result.get("handled"):
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.debug("language handling failed for %s: %s", wa_id, exc)

        # 1b3b. Require language before Melas / FAQ when language_menu is on.
        try:
            try:
                from services import conversation_language
            except ImportError:
                from backend.services import conversation_language
            need_lang = await conversation_language.prompt_language_if_needed(
                wa_id, tenant_id=tenant_id,
            )
            if need_lang and need_lang.get("handled"):
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.debug("language gate failed for %s: %s", wa_id, exc)

        # 1b3c. Send2 list taps often arrive as localized titles ("मेले"),
        # not row ids (menu_melas). Rewrite to the stable id for all handlers.
        try:
            try:
                from services import menu_hierarchy
            except ImportError:
                from backend.services import menu_hierarchy
            resolved_id = menu_hierarchy.resolve_button_id(
                tenant_id, message, wa_id=wa_id,
            )
            if resolved_id:
                if resolved_id != message:
                    logger.info(
                        "MENU_TITLE_RESOLVED | wa_id=%s | from=%r | to=%s | submenu=%s",
                        wa_id,
                        (message or "")[:40],
                        resolved_id,
                        menu_hierarchy.get_active_submenu(wa_id, tenant_id) or "-",
                    )
                message = resolved_id
                # Title→id resolve can surface menu_change_language / lang_* after
                # the earlier title-only language pass missed (e.g. old _norm bug).
                try:
                    from services import conversation_language
                except ImportError:
                    from backend.services import conversation_language
                if conversation_language.is_language_button_id(resolved_id):
                    lang_result = await conversation_language.handle_language_action(
                        wa_id, message, tenant_id=tenant_id, pressed_id=resolved_id,
                    )
                    if lang_result and lang_result.get("handled"):
                        return {
                            "status": "processed",
                            "messages": drain_captured(),
                            "new_state": "B2C_MAIN_MENU",
                            "human_handover": False,
                            "user_type": "b2c",
                            "error": None,
                        }
        except Exception as exc:
            logger.debug("menu title resolve failed for %s: %s", wa_id, exc)

        # 1b4. Nested profile submenus (e.g. Melas → Gangasagar → topics).
        #     Also handles the "Back to Menu" follow-up (menu_back), which
        #     re-opens the last submenu via menu_hierarchy.
        try:
            try:
                from services import menu_hierarchy
            except ImportError:
                from backend.services import menu_hierarchy
            # Only pass a real menu_/lang_ id as pressed_id. Free-text questions
            # must not be treated as button ids (that reopened wrong submenus).
            pressed = message if str(message or "").startswith(("menu_", "lang_")) else ""
            sub_result = await menu_hierarchy.handle_submenu_action(
                wa_id, message, tenant_id=tenant_id, pressed_id=pressed,
            )
            if sub_result and sub_result.get("handled"):
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.debug("submenu handling failed for %s: %s", wa_id, exc)

        # 1c. Tour package browsing: the package catalogue (list menu), a
        # package card with its booking button, and the booking enquiry.
        # Runs after the running flow (a live form keeps the reply) but
        # before the flow trigger, so a package name never starts an
        # unrelated flow.
        try:
            try:
                from services import offerings_flow
            except ImportError:
                from backend.services import offerings_flow
            offerings_result = await offerings_flow.handle_offerings_action(
                wa_id, message, tenant_id=tenant_id,
            )
            if offerings_result and offerings_result.get("handled"):
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
        except Exception as exc:
            logger.debug(f"offerings browsing failed for {wa_id}: {exc}")

        # 2. Check flow trigger for button ID or typed text (e.g. 'book a callback', 'schedule meeting')
        flow_name = (
            flow_runner.flow_for_button(wa_id, message, tenant_id=tenant_id)
            or flow_runner.flow_for_text(wa_id, message, tenant_id=tenant_id)
        )
        if flow_name:
            seed = (
                {"_trigger_text": message}
                if flow_name in ("book_callback", "callback_request")
                else None
            )
            outcome = flow_runner.start_flow(
                wa_id, flow_name, tenant_id=tenant_id, seed=seed,
            )
            if outcome.get("handled") and outcome.get("messages"):
                from services.whatsapp_sender import send_button_message
                for msg in outcome["messages"]:
                    if isinstance(msg, dict) and msg.get("type") == "buttons":
                        await send_button_message(wa_id, msg.get("text", ""), msg.get("buttons", []), tenant_id=tenant_id)
                    else:
                        await send_text_message(wa_id, msg, tenant_id=tenant_id)
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": outcome.get("new_state", "B2C_MAIN_MENU"),
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }

        # 3. Check intent by button ID, menu row title, or typed text (Careers, Technologies, Projects, Benefits, etc.)
        # Resolve the raw answer (intent or button) and synthesize it via the LLM
        intent_reply = (
            intent_answers.answer_for_button(wa_id, message, tenant_id=tenant_id)
            or intent_answers.answer_for_menu_title(wa_id, message, tenant_id=tenant_id)
            or intent_answers.answer_for_intent(wa_id, message, tenant_id=tenant_id)
            or intent_answers.answer_for_text(wa_id, message, tenant_id=tenant_id)
        )
        # Free-text questions must not keep leaf "Ask your question…" stubs —
        # fall through to grounded FAQ/KB for whatever entity/tenant is active.
        if intent_reply:
            try:
                from services.intent_answers import _is_prompt_stub
                from services.menu_hierarchy import is_question_like
            except ImportError:
                from backend.services.intent_answers import _is_prompt_stub
                from backend.services.menu_hierarchy import is_question_like
            if is_question_like(message) and _is_prompt_stub(intent_reply):
                intent_reply = None
        # How to Reach / location menu: send Send2 location pin first, then text.
        location_sent = False
        try:
            from services.location_sender import maybe_send_location
            location_sent = await maybe_send_location(
                wa_id, message, tenant_id=tenant_id, message=intent_reply,
            )
        except Exception as loc_exc:
            logger.debug("location pin send skipped for %s: %s", wa_id, loc_exc)
        if intent_reply:
            from faq.service import synthesize_intent_answer
            # Prefer stable menu/intent ids over title-only send2 taps
            # ("Senior Help") so Jyotirlinga KB lookup can resolve the temple.
            intent_key = message
            try:
                from services.menu_hierarchy import resolve_button_id
                resolved_id = resolve_button_id(tenant_id, message, wa_id=wa_id)
                if resolved_id:
                    intent_key = resolved_id
            except Exception:
                pass
            synthesized = await synthesize_intent_answer(
                raw_content=intent_reply,
                intent_name=intent_key,
                user_query=message,
                tenant_id=tenant_id,
                wa_id=wa_id,
            )
            from routing.button_actions import get_contextual_buttons
            buttons = get_contextual_buttons(message, tenant_id=tenant_id, wa_id=wa_id, limit=3)
            await _send_answer_then_buttons(wa_id, synthesized, buttons, tenant_id=tenant_id)
            return {
                "status": "processed",
                "messages": drain_captured(),
                "new_state": "B2C_MAIN_MENU",
                "human_handover": False,
                "user_type": "b2c",
                "error": None,
            }
        if location_sent:
            return {
                "status": "processed",
                "messages": drain_captured(),
                "new_state": "B2C_MAIN_MENU",
                "human_handover": False,
                "user_type": "b2c",
                "error": None,
            }

        # Check service query
        if service_answers.is_service_query(message):
            service_reply = service_answers.answer_for_text(wa_id, message, tenant_id=tenant_id)
            if service_reply:
                from faq.service import synthesize_intent_answer
                synthesized = await synthesize_intent_answer(
                    raw_content=service_reply,
                    intent_name="Services",
                    user_query=message,
                    tenant_id=tenant_id,
                    wa_id=wa_id,
                )
                from routing.button_actions import get_contextual_buttons
                buttons = get_contextual_buttons("services", tenant_id=tenant_id, wa_id=wa_id, limit=3)
                await _send_answer_then_buttons(wa_id, synthesized, buttons, tenant_id=tenant_id)
                return {
                    "status": "processed",
                    "messages": drain_captured(),
                    "new_state": "B2C_MAIN_MENU",
                    "human_handover": False,
                    "user_type": "b2c",
                    "error": None,
                }
    except Exception as exc:
        logger.debug(f"Tenant profile intent routing fallback for {wa_id}: {exc}")

    # 2. Determine User Type (B2B vs B2C) — same check as early menu routing.
    is_distributor = _is_distributor(wa_id)

    current_state = user_state[0] if user_state else None
    try:
        context = json.loads(user_state[1]) if user_state and user_state[1] else {}
    except (json.JSONDecodeError, TypeError):
        context = {}

    # 3. Route to correct modular workflow
    if is_distributor:
        from bots.distributor_b2b.workflows import handle_b2b_message
        result = await handle_b2b_message(wa_id, message, current_state, context)
        new_state_prefix = "B2B_"
        user_type = "b2b"
    else:
        from bots.customer_b2c.workflows import handle_b2c_message
        try:
            result = await handle_b2c_message(wa_id, message, current_state, context, tenant_id=tenant_id)
        except TypeError:
            result = await handle_b2c_message(wa_id, message, current_state, context)
        new_state_prefix = "B2C_"
        user_type = "b2c"

    # 4. Update State in DB (real schema uses context_json)
    new_state = current_state
    updated_context = context
    if result and "new_state" in result:
        updated_context = result.get("context", context)
        new_state = result["new_state"]
        if not new_state or not new_state.startswith(new_state_prefix):
            new_state = f"{new_state_prefix}{new_state}" if new_state else current_state

        # UPSERT — webhook + poller can both create the row; plain INSERT races
        # and drops the reply after WhatsApp already got it.
        #
        # Many B2C paths return ``context: {}`` after an answer. Merging pilgrim
        # keys here keeps Hindi/Bengali + submenu stack across turns. Never
        # hardcode lang="en" — that forced English after a Hindi menu pick.
        tid = (tenant_id or "").strip()
        if not tid:
            try:
                from shared.tenancy.resolver import resolve_tenant_for_user
                tid = resolve_tenant_for_user(wa_id) or "default"
            except Exception:
                tid = "default"
        updated_context = _merge_pilgrim_context(wa_id, tid or tenant_id, updated_context)
        reply_lang = _lang_column_for_context(updated_context)
        set_user_state(
            wa_id, new_state, updated_context, lang=reply_lang, tenant_id=tid,
        )

    messages = drain_captured()

    handover = bool(
        (result or {}).get("status") == "human_handover"
        or any(m.get("type") == "text" and "human" in (m.get("text") or "").lower() for m in messages)
    )

    return {
        "messages": messages,
        "new_state": new_state,
        "human_handover": handover,
        "user_type": user_type,
        "status": "processed",
        "error": None,
    }
