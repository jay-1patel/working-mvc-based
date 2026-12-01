import os
import sys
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

db = MongoClient(os.environ["MONGODB_URI"])[os.environ["MONGODB_DATABASE"]]
WA = "919512777899"

print("=== latest chat rows ===")
for r in db.chat_history.find({"wa_id": WA}).sort([("_id", -1)]).limit(3):
    print(
        {
            "route": r.get("route"),
            "message": (r.get("message") or "")[:80],
            "response": (r.get("response") or "")[:160],
            "tenant_id": r.get("tenant_id"),
            "created_at": str(r.get("created_at") or r.get("timestamp") or ""),
            "id": str(r.get("_id")),
        }
    )

print("=== latest outgoing webhook_logs ===")
for r in db.webhook_logs.find({"direction": "outgoing", "wa_id": WA}).sort([("_id", -1)]).limit(5):
    print(
        {
            "endpoint": r.get("endpoint"),
            "notes": (r.get("notes") or "")[:160],
            "message_id": r.get("message_id"),
            "tenant_id": r.get("tenant_id"),
            "created_at": str(r.get("created_at") or r.get("timestamp") or ""),
            "payload": str(r.get("payload") or r.get("response") or "")[:200],
        }
    )

print("=== latest incoming for hi ===")
for r in db.webhook_logs.find({"direction": "incoming", "wa_id": WA}).sort([("_id", -1)]).limit(3):
    print(
        {
            "endpoint": r.get("endpoint"),
            "notes": (r.get("notes") or "")[:120],
            "message_id": r.get("message_id"),
            "created_at": str(r.get("created_at") or ""),
        }
    )
