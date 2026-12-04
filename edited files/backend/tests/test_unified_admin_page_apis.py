"""Production tests for POST /api/admin/dropdown and /api/admin/page-data.

Uses exact canonical page names from privileges + frontend route views:
  customer, chats, website_crawler, menu, profile-menu, setup_chatbot,
  audit-history, errors, privileges
"""
from __future__ import annotations

import base64
import os
import unittest
from unittest.mock import patch

import conftest  # noqa: F401 — puts tests/ + backend/ on sys.path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from mongo_test_support import MongomockSession

import database
from core.middleware import (
    admin_session_auth_middleware,
    http_exception_handler,
    validation_exception_handler,
)
from core.send2_auth import encode_send2_username
from routes import admin as admin_routes
from routes import audit as audit_routes
from routes import auth as auth_routes
from routes import tenants as tenants_routes
from routes.admin_super_pages import CANONICAL_PAGE_NAMES
from services.credential_master_key import ENV_NAME as MASTER_KEY_ENV


def _master_key() -> str:
    return base64.b64encode(b"k" * 32).decode("ascii")


CANONICAL_PAGES = sorted(CANONICAL_PAGE_NAMES)


class UnifiedAdminPageApiTests(unittest.TestCase):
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

        self.tenancy_store = tenancy_store

        app = FastAPI()
        app.include_router(admin_routes.router)
        app.include_router(auth_routes.router)
        app.include_router(tenants_routes.router)
        app.include_router(audit_routes.router)
        app.middleware("http")(admin_session_auth_middleware)
        app.add_exception_handler(StarletteHTTPException, http_exception_handler)
        app.add_exception_handler(RequestValidationError, validation_exception_handler)
        self.client = TestClient(app, raise_server_exceptions=False)

        self.cc_session = "cc-unified-session"
        self.cc_name = "Customercare"
        database.create_admin(
            encode_send2_username(self.cc_name),
            role="super_admin",
            permissions=dict(auth_routes.SUPER_ADMIN_PERMISSIONS),
            session_id=self.cc_session,
            admin_id=3042,
        )
        self.cc = {"username": self.cc_name, "session_id": self.cc_session}

        self.tenant_a = "tenant-a"
        self.tenant_b = "tenant-b"
        for tid, name in ((self.tenant_a, "Alpha Co"), (self.tenant_b, "Beta Co")):
            tenancy_store.ensure_tenant(
                tid,
                slug=tid,
                tenant_type="generic",
                vertical="generic",
                display_name=name,
                status="active",
            )

        self.admin_a = 91001
        self.admin_b = 91002
        database.create_admin(
            encode_send2_username("alpha-admin"),
            role="admin",
            session_id="alpha-session",
            tenant_id=self.tenant_a,
            admin_id=self.admin_a,
        )
        database.create_admin(
            encode_send2_username("beta-admin"),
            role="admin",
            session_id="beta-session",
            tenant_id=self.tenant_b,
            admin_id=self.admin_b,
        )
        self.company_headers = {
            "username": "alpha-admin",
            "session_id": "alpha-session",
        }

    def tearDown(self):
        self.mongo.stop()
        self._env.stop()

    def _dropdown(self, page: str, headers=None):
        return self.client.post(
            "/api/admin/dropdown",
            headers=headers or self.cc,
            json={"page": page},
        )

    def _page_data(self, page: str, user_id, headers=None, **extra):
        body = {"page": page, "user_id": user_id}
        body.update(extra)
        return self.client.post(
            "/api/admin/page-data",
            headers=headers or self.cc,
            json=body,
        )

    def test_dropdown_success_every_canonical_page(self):
        for page in CANONICAL_PAGES:
            with self.subTest(page=page):
                res = self._dropdown(page)
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertEqual(body.get("page"), page)
                self.assertIn(body.get("kind"), ("tenants", "admins"))
                self.assertIsInstance(body.get("options"), list)
                self.assertEqual(body.get("count"), len(body["options"]))
                if page == "privileges":
                    self.assertEqual(body["kind"], "admins")
                else:
                    self.assertEqual(body["kind"], "tenants")

    def test_page_data_success_every_canonical_page(self):
        expected_keys = {
            "customer": {"customers", "count"},
            "chats": {"queue", "count", "handoff_count"},
            "website_crawler": {"ok", "tenant_id", "latest", "history", "staged", "schedule"},
            "audit-history": set(),
            "errors": {"count", "total", "offset", "has_more", "errors"},
            "menu": {"ok", "tenant_id", "menu", "count"},
            "profile-menu": {"ok", "tenant_id", "menu", "config"},
            "setup_chatbot": {"tenant_id", "vertical", "tenant_type", "onboarding_complete"},
            "privileges": {"ok", "user_id", "items"},
        }
        for page in CANONICAL_PAGES:
            with self.subTest(page=page):
                res = self._page_data(page, self.admin_a)
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertEqual(body.get("page"), page)
                sel = body.get("selection") or {}
                self.assertEqual(sel.get("user_id"), self.admin_a)
                self.assertEqual(sel.get("tenant_id"), self.tenant_a)
                data = body.get("data")
                self.assertIsInstance(data, dict)
                for key in expected_keys[page]:
                    self.assertIn(key, data, f"{page} missing {key}")

    def test_aliases_normalize_to_canonical(self):
        pairs = [
            ("customers", "customer"),
            ("inbox", "chats"),
            ("chat", "chats"),
            ("error", "errors"),
            ("audit", "audit-history"),
            ("website-crawler", "website_crawler"),
            ("crawler", "website_crawler"),
            ("setup-chatbot", "setup_chatbot"),
            ("menu-edit", "profile-menu"),
            ("users", "privileges"),
        ]
        for alias, canonical in pairs:
            with self.subTest(alias=alias):
                d = self._dropdown(alias)
                self.assertEqual(d.status_code, 200, d.text)
                self.assertEqual(d.json().get("page"), canonical)
                p = self._page_data(alias, self.admin_a)
                self.assertEqual(p.status_code, 200, p.text)
                self.assertEqual(p.json().get("page"), canonical)

    def test_empty_tenant_data_still_valid(self):
        for page in ("customer", "chats", "errors", "website_crawler", "audit-history"):
            with self.subTest(page=page):
                res = self._page_data(page, self.admin_a)
                self.assertEqual(res.status_code, 200, res.text)
                self.assertIsInstance(res.json()["data"], dict)

    def test_invalid_page(self):
        for path, body in (
            ("/api/admin/dropdown", {"page": "not-a-page"}),
            ("/api/admin/page-data", {"page": "tenants", "user_id": self.admin_a}),
            ("/api/admin/page-data", {"page": "menu-setup", "user_id": self.admin_a}),
            ("/api/admin/page-data", {"page": "setupbot", "user_id": self.admin_a}),
            ("/api/admin/dropdown", {"page": ""}),
            ("/api/admin/dropdown", {}),
        ):
            with self.subTest(path=path, body=body):
                res = self.client.post(path, headers=self.cc, json=body)
                self.assertEqual(res.status_code, 400, res.text)
                self.assertEqual(res.json().get("code"), 400)

    def test_missing_user_id(self):
        res = self.client.post(
            "/api/admin/page-data",
            headers=self.cc,
            json={"page": "customer"},
        )
        self.assertEqual(res.status_code, 400, res.text)
        blob = str(res.json().get("detail") or res.json().get("error") or "").lower()
        self.assertIn("user_id", blob)

    def test_invalid_user_id(self):
        res = self._page_data("customer", 99999999)
        self.assertEqual(res.status_code, 404, res.text)
        self.assertEqual(res.json().get("code"), 404)

    def test_platform_admin_user_id_rejected(self):
        res = self._page_data("customer", 3042)
        self.assertEqual(res.status_code, 400, res.text)

    def test_unauthorized_missing_headers(self):
        res = self.client.post("/api/admin/dropdown", json={"page": "customer"})
        self.assertEqual(res.status_code, 401, res.text)
        self.assertEqual(res.json().get("code"), 401)

    def test_unauthorized_bad_session(self):
        res = self.client.post(
            "/api/admin/dropdown",
            headers={"username": self.cc_name, "session_id": "wrong"},
            json={"page": "customer"},
        )
        self.assertEqual(res.status_code, 401, res.text)

    def test_company_admin_forbidden(self):
        res = self._page_data("customer", self.admin_a, headers=self.company_headers)
        self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(res.json().get("code"), 403)
        res2 = self._dropdown("customer", headers=self.company_headers)
        self.assertEqual(res2.status_code, 403, res2.text)

    def test_cross_tenant_isolation(self):
        a = self._page_data("customer", self.admin_a).json()
        b = self._page_data("customer", self.admin_b).json()
        self.assertEqual(a["selection"]["tenant_id"], self.tenant_a)
        self.assertEqual(b["selection"]["tenant_id"], self.tenant_b)
        self.assertNotEqual(a["selection"]["tenant_id"], b["selection"]["tenant_id"])

        audit_a = self._page_data("audit-history", self.admin_a)
        audit_b = self._page_data("audit-history", self.admin_b)
        self.assertEqual(audit_a.status_code, 200, audit_a.text)
        self.assertEqual(audit_b.status_code, 200, audit_b.text)

    def test_audit_history_regression_no_500(self):
        res = self._page_data("audit-history", self.admin_a)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIsInstance(res.json().get("data"), dict)

    def test_chats_regression_inbox_ok(self):
        res = self._page_data("chats", self.admin_a)
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        self.assertIn("queue", data)

    def test_chat_history_helper_accepts_missing_wa_id(self):
        from db.conversations_ops import tenant_chat_history

        out = tenant_chat_history(tenant_id=self.tenant_a, days=7, search=None, limit=10)
        self.assertIn("history", out)
        self.assertIsInstance(out["history"], list)

    def test_crawler_menu_customer_setup_privileges_errors(self):
        for page in (
            "website_crawler",
            "menu",
            "profile-menu",
            "customer",
            "setup_chatbot",
            "privileges",
            "errors",
        ):
            with self.subTest(page=page):
                d = self._dropdown(page)
                self.assertEqual(d.status_code, 200, d.text)
                p = self._page_data(page, self.admin_a)
                self.assertEqual(p.status_code, 200, p.text)

    def test_no_silent_unknown_page_fallback(self):
        res = self._dropdown("random-screen")
        self.assertEqual(res.status_code, 400, res.text)
        self.assertNotEqual((res.json() or {}).get("kind"), "tenants")

    def test_setup_chatbot_is_profile_not_generic_list(self):
        res = self._page_data("setup_chatbot", self.admin_a)
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        self.assertEqual(data.get("tenant_id"), self.tenant_a)
        self.assertIn("onboarding_complete", data)
        self.assertNotIn("options", data)

    def test_disabled_user_still_listed_but_page_data_blocked(self):
        from db.mongo import Repository

        Repository("admins").update({"id": self.admin_a}, {"flag": 0})
        self.tenancy_store.set_tenant_status(self.tenant_a, "disabled")

        dropdown = self._dropdown("audit")
        self.assertEqual(dropdown.status_code, 200, dropdown.text)
        options = dropdown.json().get("options") or []
        by_uid = {opt.get("user_id"): opt for opt in options}
        self.assertIn(self.admin_a, by_uid)
        self.assertFalse(by_uid[self.admin_a].get("enabled"))
        self.assertEqual(by_uid[self.admin_a].get("tenant_status"), "disabled")

        blocked = self._page_data("customer", self.admin_a)
        self.assertEqual(blocked.status_code, 403, blocked.text)
        self.assertEqual(blocked.json().get("code"), 403)

        still_ok = self._page_data("customer", self.admin_b)
        self.assertEqual(still_ok.status_code, 200, still_ok.text)


if __name__ == "__main__":
    unittest.main()
