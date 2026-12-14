
"""
Append every chat exchange to a per-tenant, per-day JSON file.

SQLite chat_history remains the primary store.

JSON audit trail:
    exports/logs/<tenant_id>/<YYYY-MM-DD>.json

Each message contains:
    user_message: Actual incoming WhatsApp message
    bot_response: Chatbot response
    route: Extracted processing route
"""

import json
import os
import re
import logging
import threading

from datetime import datetime

logger = logging.getLogger("json_history")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
LOG_ROOT = os.path.join(PROJECT_ROOT, "exports", "logs")

_LOCK = threading.Lock()

_SAFE_TENANT = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_tenant(tenant_id: str | None) -> str:
    """Filesystem-safe tenant folder name."""

    name = _SAFE_TENANT.sub("_", (tenant_id or "").strip()) or "_default"

    # Prevent path traversal.
    name = name.strip(".") or "_default"

    return name


def _file_path(tenant_id: str | None, day: str) -> str:
    """Return tenant-specific daily JSON file path."""

    return os.path.join(
        LOG_ROOT,
        _safe_tenant(tenant_id),
        f"{day}.json"
    )


def _extract_message_and_route(
    message: str | None,
    route: str | None
) -> tuple[str, str]:
    """
    Extract actual user message and route.

    Example:
        Input:  [send2] Nearby Places
        Output: ("Nearby Places", "send2")
    """

    user_message = (message or "").strip()
    extracted_route = route or "faq"

    if user_message.startswith("[") and "]" in user_message:

        prefix, actual_message = user_message.split("]", 1)

        parsed_route = prefix.lstrip("[").strip()

        if parsed_route and extracted_route == "faq":
            extracted_route = parsed_route

        user_message = actual_message.strip()

    return user_message, extracted_route


def append_chat(
    wa_id: str,
    sender_name: str,
    message: str,
    response: str,
    route: str = "faq",
    tenant_id: str | None = None,
    created_at: str | None = None,
) -> None:
    """
    Append one user-bot exchange to the tenant's daily JSON log.

    Logging failures never interrupt WhatsApp message handling.
    """

    try:

        # Generate timestamp.
        created_at = (
            created_at
            or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )

        # Extract date.
        day = created_at[:10]

        # Extract actual user message and route.
        user_message, route = _extract_message_and_route(
            message,
            route
        )

        # Create individual exchange record.
        record = {
            "wa_id": wa_id,
            "sender_name": sender_name or "",
            "user_message": user_message,
            "bot_response": response or "",
            "route": route,
            "tenant_id": tenant_id,
            "created_at": created_at,
        }

        # Generate tenant-specific file path.
        path = _file_path(tenant_id, day)

        with _LOCK:

            os.makedirs(
                os.path.dirname(path),
                exist_ok=True
            )

            # Default JSON structure.
            data = {
                "tenant_id": tenant_id,
                "date": day,
                "updated_at": None,
                "count": 0,
                "messages": []
            }

            # Load existing daily history.
            if os.path.exists(path):

                try:

                    with open(path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)

                    if (
                        isinstance(loaded, dict)
                        and isinstance(loaded.get("messages"), list)
                    ):
                        data = loaded

                    elif isinstance(loaded, list):
                        data["messages"] = loaded

                except (json.JSONDecodeError, OSError):

                    # Preserve corrupt file as backup.
                    try:
                        os.replace(
                            path,
                            path + ".corrupt"
                        )

                    except OSError:
                        logger.debug(
                            "CORRUPT_BACKUP_SKIPPED | path=%s",
                            path,
                            exc_info=True
                        )

            # Normalize existing records for backward compatibility.
            normalized_messages = []

            for old_record in data.get("messages", []):

                if not isinstance(old_record, dict):
                    continue

                old_record = old_record.copy()

                # Support previously stored message field.
                if "user_message" not in old_record:
                    old_record["user_message"] = old_record.pop(
                        "message", ""
                    )

                # Support previously stored response field.
                if "bot_response" not in old_record:
                    old_record["bot_response"] = old_record.pop(
                        "response", ""
                    )

                normalized_messages.append(old_record)

            data["messages"] = normalized_messages

            # Append new exchange.
            data["messages"].append(record)

            # Update metadata.
            data["tenant_id"] = tenant_id
            data["date"] = day
            data["count"] = len(data["messages"])
            data["updated_at"] = datetime.now().isoformat(
                timespec="seconds"
            )

            # Write atomically using a temporary file.
            tmp = path + ".tmp"

            try:

                with open(tmp, "w", encoding="utf-8") as f:

                    json.dump(
                        data,
                        f,
                        ensure_ascii=False,
                        indent=2
                    )

                    f.flush()
                    os.fsync(f.fileno())

                os.replace(tmp, path)

            finally:

                # Clean up leftover temporary file.
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        logger.debug(
                            "TEMP_FILE_CLEANUP_FAILED | path=%s",
                            tmp,
                            exc_info=True
                        )

    except Exception:

        logger.exception(
            "JSON_HISTORY_APPEND_FAILED | wa_id=%s",
            wa_id
        )
