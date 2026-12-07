"""Acceptance coverage for the three panel extensions.

Dashboard one-user and the errors filter already have contract tests in
test_dashboard_overview.py. This file covers page-data overall mode and
super-admin chat actions.
"""
from __future__ import annotations

import io
import os
import unittest
from unittest.mock import patch

import conftest  # noqa: F401

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from mongo_test_support import MongomockSession

import database
from core.middleware import (
    admin_session_auth_middleware,
    audit_mutations_middleware,
    http_exception_handler,
    super_admin_view_only_middleware,
    validation_exception_handler,
)
from core.send2_auth import encode_send2_username
from db.mongo import Repository
from routes import admin as admin_routes
from routes import auth as auth_routes
from routes import conversations as conversation_routes
from services.credential_master_key import ENV_NAME as MASTER_KEY_ENV


def _master_key() -> str:
    import base64
    return base64.b64encode(b"k" * 32).decode("ascii")


class PanelExtensionTests(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict(
            os.environ,
            {MASTER_KEY_ENV: _master_key(), "SEND2_LOGIN_API_URL": ""},
            clear=False,
        )
        self._env.start()
        self.mongo = MongomockSession().start()
        database.init_db()
        from shared.tenancy import store as tenancy_store

        app = FastAPI()
        app.include_router(admin_routes.router)
        app.include_router(auth_routes.router)
        app.include_router(conversation_routes.flat_router)
        app.middleware("http")(super_admin_view_only_middleware)
        app.middleware("http")(admin_session_auth_middleware)
        app.middleware("http")(audit_mutations_middleware)
        app.add_exception_handler(StarletteHTTPException, http_exception_handler)
        app.add_exception_handler(RequestValidationError, validation_exception_handler)
        self.client = TestClient(app, raise_server_exceptions=False)

        self.cc = {"username": "Customercare", "session_id": "cc-session"}
        database.create_admin(
            encode_send2_username("Customercare"),
            role="super_admin",
            permissions=dict(auth_routes.SUPER_ADMIN_PERMISSIONS),
            session_id="cc-session",
            admin_id=3042,
        )
        for tid, name in (("tenant-a", "Alpha Co"), ("tenant-b", "Beta Co")):
            tenancy_store.ensure_tenant(
                tid, slug=tid, tenant_type="generic", vertical="generic",
                display_name=name, status="active",
            )
        database.create_admin(
            encode_send2_username("alpha-admin"),
            role="admin",
            session_id="alpha-session",
            tenant_id="tenant-a",
            admin_id=91001,
        )
        database.create_admin(
            encode_send2_username("beta-admin"),
            role="admin",
            session_id="beta-session",
            tenant_id="tenant-b",
            admin_id=91002,
        )
        self.admin_headers = {"username": "alpha-admin", "session_id": "alpha-session"}
        Repository("chat_history").insert({
            "wa_id": "919000000001",
            "tenant_id": "tenant-a",
            "sender_name": "Ada",
            "message": "hello a",
            "response": "hi",
            "created_at": "2026-12-07 10:00:00",
        })
        Repository("chat_history").insert({
            "wa_id": "919000000002",
            "tenant_id": "tenant-b",
            "sender_name": "Bea",
            "message": "hello b",
            "response": "hi",
            "created_at": "2026-12-07 10:01:00",
        })

    def tearDown(self):
        self.mongo.stop()
        self._env.stop()

    def _page(self, page, user_id=None, headers=None):
        body = {"page": page}
        if user_id is not None:
            body["user_id"] = user_id
        return self.client.post(
            "/api/admin/page-data",
            headers=headers or self.cc,
            json=body,
        )

    def test_customer_overall_lists_every_company(self):
        res = self._page("customer")
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        rows = data["customers"]
        tenants = {row["tenant_id"] for row in rows}
        names = {row["company_name"] for row in rows}
        self.assertEqual(tenants, {"tenant-a", "tenant-b"})
        self.assertEqual(names, {"Alpha Co", "Beta Co"})
        self.assertIsNone(res.json()["selection"]["user_id"])
        self.assertFalse(res.json()["edit"])

    def test_customer_with_user_id_stays_one_company(self):
        res = self._page("customer", 91001)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["selection"]["tenant_id"], "tenant-a")
        self.assertEqual(body["selection"]["user_id"], 91001)
        self.assertEqual(
            {row.get("wa_id") for row in body["data"]["customers"]},
            {"919000000001"},
        )
        self.assertNotIn("tenant_id", body["data"]["customers"][0])

    def test_setup_chatbot_overall_is_a_list_of_companies(self):
        res = self._page("setup_chatbot")
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        self.assertIsInstance(data, list)
        self.assertEqual(
            {row["tenant_id"] for row in data},
            {"tenant-a", "tenant-b"},
        )
        self.assertTrue(all(row.get("company_name") for row in data))
        one = self._page("setup_chatbot", 91001)
        self.assertIsInstance(one.json()["data"], dict)
        self.assertEqual(one.json()["data"]["tenant_id"], "tenant-a")

    def test_privileges_without_user_id_asks_for_an_admin(self):
        res = self._page("privileges")
        self.assertEqual(res.status_code, 400, res.text)
        self.assertIn("admin", str(res.json()).lower())
        self.assertNotIn("items", res.json())

    def _audit_rows(self, action):
        return [
            row for row in Repository("admin_audit_events").find_all({})
            if row.get("action") == action
        ]

    @patch("routing.whatsapp.send_whatsapp_message", return_value=True)
    def test_super_reply_sends_and_writes_one_audit(self, send):
        res = self.client.post(
            "/api/admin/tenants/inbox/reply",
            headers=self.cc,
            json={"wa_id": "919000000001", "message": "hello from super", "user_id": 91001},
        )
        self.assertEqual(res.status_code, 200, res.text)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], "919000000001")
        self.assertEqual(send.call_args.kwargs.get("tenant_id"), "tenant-a")
        rows = self._audit_rows("POST /api/admin/tenants/inbox/reply")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("tenant_id"), "tenant-a")
        self.assertEqual(rows[0].get("actor_username"), "Customercare")

    @patch("routing.whatsapp.send_whatsapp_message", return_value=True)
    def test_super_attach_sends_file(self, send):
        res = self.client.post(
            "/api/admin/tenants/inbox/attach",
            headers=self.cc,
            data={"user_id": "91001", "wa_id": "919000000001"},
            files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        self.assertEqual(res.status_code, 200, res.text)
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs.get("tenant_id"), "tenant-a")
        rows = self._audit_rows("POST /api/admin/tenants/inbox/attach")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("tenant_id"), "tenant-a")

    @patch("routing.whatsapp.send_whatsapp_message", return_value=True)
    def test_super_refusals(self, send):
        missing = [
            ("/api/admin/tenants/inbox/handover", {"wa_id": "919000000001", "mode": "human"}),
            ("/api/admin/tenants/inbox/resolve", {"wa_id": "919000000001", "reply": False}),
            ("/api/admin/tenants/inbox/reply", {"wa_id": "919000000001", "message": "x"}),
            ("/api/admin/tenants/inbox/menu", {"wa_id": "919000000001"}),
        ]
        for path, body in missing:
            res = self.client.post(path, headers=self.cc, json=body)
            payload = res.json()
            self.assertEqual(payload.get("code"), 403, f"{path} {res.text}")
            self.assertEqual(payload.get("success"), 0, res.text)
        attach = self.client.post(
            "/api/admin/tenants/inbox/attach",
            headers=self.cc,
            data={"wa_id": "919000000001"},
            files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        self.assertEqual(attach.json().get("code"), 403, attach.text)
        wrong = self.client.post(
            "/api/admin/tenants/inbox/reply",
            headers=self.cc,
            json={"wa_id": "919000000002", "message": "nope", "user_id": 91001},
        )
        self.assertEqual(wrong.json().get("code"), 404, wrong.text)
        self.assertEqual(wrong.json().get("success"), 0)
        send.assert_not_called()
        self.assertEqual(self._audit_rows("POST /api/admin/tenants/inbox/reply"), [])

    @patch("routing.whatsapp.send_whatsapp_message", return_value=True)
    def test_tenant_admin_reply_ignores_foreign_user_id(self, send):
        res = self.client.post(
            "/api/admin/tenants/inbox/reply",
            headers=self.admin_headers,
            json={"wa_id": "919000000001", "message": "from admin", "user_id": 91002},
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(send.call_args.kwargs.get("tenant_id"), "tenant-a")

    @patch("routing.whatsapp.send_whatsapp_message", return_value=True)
    @patch("routing.whatsapp.send_whatsapp_list_menu", return_value=True)
    @patch("shared.tenancy.loader.get_tenant_profile")
    def test_tenant_admin_handover_resolve_attach_menu(self, profile, menu_send, send):
        button = type("B", (), {"id": "hi", "title": "Hi", "description": ""})()
        menu = type("M", (), {
            "header": "h", "body": "b", "button_text": "open", "footer": "f",
            "visible_buttons": lambda self, features: [button],
        })()
        profile.return_value = type("P", (), {"menu": menu, "features": {}})()
        headers = self.admin_headers
        handover = self.client.post(
            "/api/admin/tenants/inbox/handover",
            headers=headers,
            json={"wa_id": "919000000001", "mode": "human"},
        )
        self.assertEqual(handover.status_code, 200, handover.text)
        self.assertEqual(handover.json().get("status"), "ok")
        resolve = self.client.post(
            "/api/admin/tenants/inbox/resolve",
            headers=headers,
            json={"wa_id": "919000000001", "reply": False},
        )
        self.assertEqual(resolve.status_code, 200, resolve.text)
        self.assertEqual(resolve.json().get("status"), "ok")
        attach = self.client.post(
            "/api/admin/tenants/inbox/attach",
            headers=headers,
            files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        self.assertEqual(attach.status_code, 200, attach.text)
        self.assertIn("url", attach.json())
        sent_menu = self.client.post(
            "/api/admin/tenants/inbox/menu",
            headers=headers,
            json={"wa_id": "919000000001"},
        )
        self.assertEqual(sent_menu.status_code, 200, sent_menu.text)
        self.assertEqual(sent_menu.json().get("status"), "ok")
        menu_send.assert_called_once()
        self.assertEqual(menu_send.call_args.kwargs.get("tenant_id"), "tenant-a")
        send.assert_not_called()
