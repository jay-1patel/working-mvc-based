"""Clear human_handover for the test user, then probe webhook hi."""
from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
for line in (ROOT / "routing" / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, _, v = line.partition("=")
    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from pymongo import MongoClient
from database import init_db, get_user_state, set_human_handover

WA = "919512777899"
init_db()
before = get_user_state(WA) or {}
print("BEFORE handover=", before.get("human_handover"), "tenant=", before.get("tenant_id"), "state=", before.get("state"))
set_human_handover(WA, False)
after = get_user_state(WA) or {}
print("AFTER handover=", after.get("human_handover"), "tenant=", after.get("tenant_id"))

# Clear content dedup cache rows for this wa so plain hi can pass on old servers too
db = MongoClient(os.environ["MONGODB_URI"])[os.environ["MONGODB_DATABASE"]]
deleted = db.webhook_dedup.delete_many({"wa_id": WA, "message_id": {"$regex": "^c:"}})
print("cleared content dedup rows=", deleted.deleted_count)

msg_id = f"wamid.check.hi.clear.{int(time.time() * 1000)}"
payload = {
    "object": "whatsapp_business_account",
    "entry": [{
        "id": "1673790440667184",
        "changes": [{
            "value": {
                "messaging_product": "whatsapp",
                "metadata": {
                    "display_phone_number": "15558072955",
                    "phone_number_id": "15558072955",
                },
                "contacts": [{"profile": {"name": "chat"}, "wa_id": WA}],
                "messages": [{
                    "from": WA,
                    "id": msg_id,
                    "timestamp": str(int(time.time())),
                    "text": {"body": "hi"},
                    "type": "text",
                }],
            },
            "field": "messages",
        }],
    }],
}
body = json.dumps(payload).encode()
req = urllib.request.Request(
    "https://leewaybook.in/webhook",
    data=body,
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req, context=ssl.create_default_context(), timeout=45) as resp:
    print("WEBHOOK", resp.status, resp.read().decode())

time.sleep(10)
print("recent chat:")
for r in db.chat_history.find({"wa_id": WA}).sort([("_id", -1)]).limit(5):
    print(
        "route=", r.get("route") or r.get("query_type"),
        "| msg=", (r.get("message") or "")[:60],
        "| resp=", (r.get("response") or "")[:120],
        "| tenant=", r.get("tenant_id"),
    )
print("recent outgoing logs:")
for r in db.webhook_logs.find({"direction": "outgoing", "wa_id": WA}).sort([("_id", -1)]).limit(5):
    print(r.get("endpoint"), "|", (r.get("notes") or "")[:140])
