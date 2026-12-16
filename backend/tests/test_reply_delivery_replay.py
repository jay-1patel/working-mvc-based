"""Reproduce the clipped replies and legacy user bubble without live traffic."""
import asyncio
import json
import os
from pathlib import Path
import re
from unittest.mock import AsyncMock, patch

from kb.services.reply_text import limit_reply, recover_provider_reply


def read_turns():
    file = os.getenv("WHATSAPP_REPLAY_TRANSCRIPT")
    if not file:
        return {}
    source = Path(file).read_text(encoding="utf-8-sig")
    rows = {}
    for match in re.finditer(r'\{\s*"id"\s*:', source):
        row, _ = json.JSONDecoder().raw_decode(source[match.start():])
        rows[(row["turn_id"], row["role"])] = row
    return rows


def test_captured_arti_and_travel_drafts_finish_cleanly():
    captured = read_turns()
    arti = captured.get((2203, "bot"), {}).get(
        "text", "Schedule\n• 06:00 AM: Morning service\nFor timings, check *Gund"
    ).split("\n\n🙏")[0]
    travel = captured.get((2204, "bot"), {}).get(
        "text", "• *By Road*: Reach the village via A. The buses run to the stand."
    ).split("\n\n🙏")[0]
    expected_stop = "Regular OSRTC buses" if captured else "The buses"
    assert "*Gund" in arti and "via A." in travel
    recovered_arti = recover_provider_reply(arti, "stop")
    recovered_travel = recover_provider_reply(travel, "stop")
    assert "check daily timings at *Gund" not in recovered_arti
    assert recovered_arti.count("*") % 2 == 0 and "06:00 AM" in recovered_arti
    assert recover_provider_reply(arti, "length") == recovered_arti
    assert "via A." not in recovered_travel and expected_stop in recovered_travel
    if captured:
        assert "Free shuttles" in recovered_travel and "By Rail" in recovered_travel


def test_reported_provider_cutoff_and_hard_limit():
    clipped = "The first detail is complete. The next detail is cut midw"
    assert recover_provider_reply(clipped, "length") == "The first detail is complete."
    assert recover_provider_reply('{"answer":"Incomplete', "length") == ""
    assert limit_reply("First sentence. Then more details", 24) == "First sentence."
    assert limit_reply("The booking window", 10) == "The…"
    assert recover_provider_reply("Use route A. The road is open.", "stop") == "Use route A. The road is open."
    assert recover_provider_reply("Ask for pickup via A. Smith.", "stop") == "Ask for pickup via A. Smith."
    assert recover_provider_reply("Options:\n* First\n* Second", "stop").endswith("* Second")


def test_captured_language_thread_keeps_hindi_and_drops_empty_user_bubble():
    from backend.routes.conversations import _format_thread_messages

    captured = read_turns()
    rows = []
    for turn, default_user, default_bot in [
        (2214, "Change Language", "Select your conversation language:"),
        (2215, "Hindi", "भाषा Hindi पर सेट हो गई।"),
        (2216, "[language]", "नमस्ते।"),
    ]:
        user = captured.get((turn, "user"), {}).get("text", default_user)
        bot = captured.get((turn, "bot"), {}).get("text", default_bot)
        rows.append({"id": turn, "message": "[language] " + user if user != "[language]" else "[language] ",
                     "response": bot, "route": "language", "wa_id": "fixture"})
    result = _format_thread_messages(rows)
    assert [(r["turn_id"], r["role"]) for r in result] == [
        (2214, "user"), (2214, "bot"), (2215, "user"), (2215, "bot"), (2216, "bot")
    ]
    assert [r["text"] for r in result if r["role"] == "user"] == ["Change Language", "Hindi"]
    assert result[-1]["text"] == rows[-1]["response"]
    assert all(r["media_url"] == "" for r in result)


def test_long_reply_reaches_existing_whatsapp_transport_in_full():
    from backend.app.services.whatsapp import kb_sender

    body = "Complete sentence. " * 80 + "The final sentence stays visible."
    assert len(body) > 1024
    plain = AsyncMock(return_value=True)
    with patch.object(kb_sender, "_tenant_for_send", return_value="fixture"), \
         patch.object(kb_sender, "format_for_whatsapp", side_effect=lambda text, *_: text), \
         patch.object(kb_sender, "send_text_message", plain):
        # Assert before the sender calls a real credential or transport layer.
        with patch.object(kb_sender, "_cred_user_pass", side_effect=RuntimeError("test transport boundary")):
            try:
                asyncio.run(kb_sender.send_button_message(
                    "fixture", body, [{"type": "reply", "id": "next", "title": "Next"}],
                    tenant_id="fixture",
                ))
            except RuntimeError as exc:
                assert str(exc) == "test transport boundary"
    assert plain.await_args.args[1] == body
