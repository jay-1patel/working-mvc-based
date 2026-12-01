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
print("outgoing webhook_logs", db.webhook_logs.count_documents({"direction": "outgoing"}))
print("recent outgoing:")
for r in db.webhook_logs.find({"direction": "outgoing"}).sort([("_id", -1)]).limit(8):
    print(
        r.get("endpoint"),
        "|",
        (r.get("notes") or "")[:120],
        "| wa=",
        r.get("wa_id"),
    )
print("recent chat for 919512777899:")
chat_coll = "chat_history" if "chat_history" in db.list_collection_names() else "chats"
if chat_coll not in db.list_collection_names():
    # try common names
    for name in db.list_collection_names():
        if "chat" in name.lower():
            print("candidate", name)
    chat_coll = None
if chat_coll:
    for r in db[chat_coll].find({"wa_id": "919512777899"}).sort([("_id", -1)]).limit(8):
        print(
            "msg=",
            (r.get("message") or "")[:50],
            "| resp=",
            (r.get("response") or "")[:100],
            "| tenant=",
            r.get("tenant_id"),
        )
