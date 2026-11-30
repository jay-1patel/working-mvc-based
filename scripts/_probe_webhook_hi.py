"""Probe /webhook with hi and print response + recent Mongo evidence."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
import ssl
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

for line in (ROOT / "routing" / ".env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, _, v = line.partition("=")
    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from pymongo import MongoClient  # noqa: E402


def post_hi(text: str) -> tuple[str, dict]:
    msg_id = f"wamid.check.hi.{int(time.time() * 1000)}"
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
                    "contacts": [{
                        "profile": {"name": "chat"},
                        "wa_id": "919512777899",
                    }],
                    "messages": [{
                        "from": "919512777899",
                        "id": msg_id,
                        "timestamp": str(int(time.time())),
                        "text": {"body": text},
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
        raw = resp.read().decode()
        return msg_id, {"http": resp.status, "body": json.loads(raw)}


def main() -> None:
    plain = post_hi("hi")
    print("PLAIN_HI", plain[0], plain[1])
    uniq = f"hi probe {int(time.time())}"
    uniq_res = post_hi(uniq)
    print("UNIQ_HI", uniq_res[0], uniq_res[1], "text=", uniq)
    time.sleep(6)

    db = MongoClient(os.environ["MONGODB_URI"])[os.environ["MONGODB_DATABASE"]]
    print("DB", os.environ["MONGODB_DATABASE"])
    rows = list(db.webhook_logs.find().sort([("_id", -1)]).limit(12))
    for r in rows:
        print(
            "LOG",
            r.get("direction"),
            r.get("endpoint"),
            r.get("status_code"),
            (r.get("notes") or "")[:180],
            "wa=",
            r.get("wa_id"),
            "msg=",
            r.get("message_id"),
        )


if __name__ == "__main__":
    main()
