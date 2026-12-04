"""Signup, menu-privilege credential checks, user-list flag, and menus API.

Covers the review fixes that had no route tests: repeat signup must not 502,
repeat signup must reject existing users (no password overwrite), a body session_id that
disagrees with the headers is rejected, the user dropdown marks flag 0 as enabled=false, and
POST /api/auth/menu-privileges/menus returns the active catalog.
"""
from __future__ import annotations

import base64
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from mongo_test_support import MongomockSession

import database
from core.middleware import admin_session_auth_middleware
from core.send2_auth import encode_send2_username
from db.mongo import Repository
from db.privileges import MENU_PRIVILEGE_KEYS, menu_privilege_catalog, set_user_menu_privileges
from routes import auth as auth_routes
from services.credential_master_key import ENV_NAME as MASTER_KEY_ENV

_UNSET = object()


def _master_key() -> str:
    return base64.b64encode(b"k" * 32).decode("ascii")


class _ReviewApiCase(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict(
            os.environ,
            {MASTER_KEY_ENV: _master_key(), "SEND2_LOGIN_API_URL": ""},
            clear=False,
        )
        self._env.start()
        self.mongo = MongomockSession().start()
        database.init_db()
        app = FastAPI()
        app.include_router(auth_routes.router)
        app.middleware("http")(admin_session_auth_middleware)
        self.client = TestClient(app, raise_server_exceptions=False)

        self.root_session = "root-session-review"
        self.root_name = "root-review"
        self.root_id = database.create_admin(
            encode_send2_username(self.root_name),
            role="super_admin",
            permissions=dict(auth_routes.SUPER_ADMIN_PERMISSIONS),
            session_id=self.root_session,
            admin_id=88001,
        )
        self.target_id = database.create_admin(
            encode_send2_username("priv-target"),
            role="admin",
            session_id="target-session",
            tenant_id="tenant-review",
            admin_id=88002,
        )
        self.admin_session = "menu-admin-session"
        self.admin_name = "menu-admin"
        self.admin_id = database.create_admin(
            encode_send2_username(self.admin_name),
            role="admin",
            session_id=self.admin_session,
            tenant_id="tenant-review",
            admin_id=88003,
        )

    def tearDown(self):
        self.mongo.stop()
        self._env.stop()

    def _root_headers(self) -> dict:
        return {"username": self.root_name, "session_id": self.root_session}

    def _signup(self, username: str, admin_id: int, password: str = "Signup-Password-1"):
        return self.client.post(
            "/api/auth/signup",
            json={"username": username, "id": str(admin_id), "password": password},
        )


class SignupRouteTests(_ReviewApiCase):
    def test_first_signup_creates_admin(self):
        response = self._signup("first-signup", 89101)
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body.get("action"), "created")
        self.assertEqual(body.get("id"), 89101)
        self.assertEqual(body.get("username"), "first-signup")
        self.assertNotIn("password", body)
        stored = database.get_admin_by_id(89101)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.get("username"), "first-signup")
        self.assertTrue(stored.get("session_id"))

    def test_repeat_signup_rejects_existing_user_and_does_not_reset_password(self):
        first = self._signup("repeat-signup", 89102, password="Signup-Password-1")
        self.assertEqual(first.status_code, 200, first.text)
        first_body = first.json()
        first_session = first_body.get("session_id")
        stored_before = database.get_admin_by_id(89102)
        password_before = stored_before.get("password_hash")

        second = self._signup("repeat-signup", 89102, password="Signup-Password-2")
        body = second.json()
        self.assertEqual(second.status_code, 400, body)
        self.assertIn("already exists", str(body.get("detail") or "").lower())
        self.assertNotEqual(body.get("code"), 502)
        self.assertNotEqual(body.get("detail"), "Signup failed")
        stored = database.get_admin_by_id(89102)
        self.assertEqual(stored.get("username"), "repeat-signup")
        self.assertEqual(stored.get("session_id"), first_session)
        self.assertEqual(stored.get("password_hash"), password_before)

    def test_repeat_signup_of_legacy_encoded_username_already_exists(self):
        database.create_admin(
            encode_send2_username("legacy-owner"),
            role="admin",
            session_id="legacy-session",
            tenant_id="tenant-review",
            admin_id=89103,
        )
        response = self._signup("legacy-owner", 89103)
        body = response.json()
        self.assertEqual(response.status_code, 400, body)
        self.assertIn("already exists", str(body.get("detail") or "").lower())
        self.assertEqual(
            database.get_admin_by_id(89103).get("username"),
            encode_send2_username("legacy-owner"),
        )

    def test_repeat_signup_cannot_take_over_different_username(self):
        created = self._signup("owned-account", 89104)
        self.assertEqual(created.status_code, 200, created.text)
        password_before = database.get_admin_by_id(89104).get("password_hash")

        takeover = self._signup("attacker-account", 89104)
        body = takeover.json()
        self.assertEqual(takeover.status_code, 400, body)
        self.assertIn("already exists", str(body.get("detail") or "").lower())
        self.assertNotEqual(body.get("code"), 502)
        stored = database.get_admin_by_id(89104)
        self.assertEqual(stored.get("username"), "owned-account")
        self.assertNotEqual(stored.get("username"), "attacker-account")
        self.assertEqual(stored.get("password_hash"), password_before)

    def _complete_setup(
        self,
        username: str,
        session_id: str,
        mobile: str = "+919812345678",
        *,
        tenant_id: str | None = None,
        display_name: str = "Fresh Signup Co",
        extra: dict | None = None,
    ):
        payload = {
            "mobile_number": mobile,
            "snapshot": {
                "display_name": display_name,
                "vertical": "generic",
                "brand": {
                    "name": display_name,
                    "support_email": "fresh-signup@example.com",
                    "support_phone": mobile,
                },
            },
        }
        if tenant_id:
            payload["tenant_id"] = tenant_id
        if extra:
            payload.update(extra)
        return self.client.post(
            "/api/auth/first-login/complete",
            headers={"username": username, "session_id": session_id},
            json=payload,
        )

    def test_fresh_signup_can_complete_setup_and_only_gets_setup_chatbot(self):
        from db.privileges import MENU_PRIVILEGE_KEYS, effective_menu_privileges

        created = self._signup("fresh-setup", 89301)
        body = created.json()
        self.assertEqual(created.status_code, 200, body)
        self.assertEqual(body.get("action"), "created")
        privileges = effective_menu_privileges(
            username=body["username"],
            role="admin",
            admin_id=body["id"],
        )
        self.assertTrue(privileges.get("setup_chatbot"))
        for key in MENU_PRIVILEGE_KEYS:
            if key == "setup_chatbot":
                continue
            self.assertFalse(privileges.get(key), key)

        listed = self.client.post(
            "/api/auth/onboarding-tenants",
            headers={"username": body["username"], "session_id": body["session_id"]},
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json().get("count"), 1)

        completed = self._complete_setup(body["username"], body["session_id"])
        completed_body = completed.json()
        self.assertEqual(completed.status_code, 200, completed_body)
        self.assertTrue(completed_body.get("ok"), completed_body)
        self.assertTrue(completed_body.get("onboarding_approved"))
        self.assertEqual(completed_body.get("username"), "fresh-setup")

    def test_repeat_signup_does_not_grant_setup_chatbot_to_existing_admin(self):
        database.create_admin(
            encode_send2_username("existing-admin"),
            role="admin",
            session_id="existing-session",
            tenant_id="tenant-review",
            admin_id=89302,
        )
        response = self._signup("existing-admin", 89302)
        body = response.json()
        self.assertEqual(response.status_code, 400, body)
        self.assertIn("already exists", str(body.get("detail") or "").lower())
        blocked = self._complete_setup(
            "existing-admin", "existing-session", mobile="+919812345679"
        )
        blocked_body = blocked.json()
        self.assertEqual(blocked.status_code, 403, blocked_body)
        self.assertIn("setup_chatbot", str(blocked_body.get("detail") or ""))

    def test_sub_admin_without_grant_cannot_complete_setup(self):
        database.create_admin(
            encode_send2_username("plain-sub"),
            role="sub_admin",
            session_id="sub-session",
            tenant_id="tenant-review",
            admin_id=89303,
        )
        blocked = self._complete_setup("plain-sub", "sub-session", mobile="+919812345680")
        body = blocked.json()
        self.assertEqual(blocked.status_code, 403, body)
        self.assertNotEqual(body.get("ok"), True)
        with self.assertRaises(auth_routes.HTTPException) as ctx:
            auth_routes._require_setup_chatbot_privilege(
                {"username": "plain-sub", "role": "sub_admin", "id": 89303}
            )
        self.assertEqual(ctx.exception.status_code, 403)

    def test_super_admin_can_complete_and_update_first_login_for_tenant(self):
        created = self._signup("super-setup", 89310)
        body = created.json()
        self.assertEqual(created.status_code, 200, body)
        tenant_id = body.get("tenant_id")
        self.assertTrue(tenant_id)

        # Super admin completes setup for that company tenant.
        completed = self._complete_setup(
            self.root_name,
            self.root_session,
            mobile="+919812345681",
            tenant_id=tenant_id,
            display_name="Super Setup Co",
        )
        completed_body = completed.json()
        self.assertEqual(completed.status_code, 200, completed_body)
        self.assertTrue(completed_body.get("ok"), completed_body)
        self.assertEqual(completed_body.get("tenant_id"), tenant_id)
        self.assertFalse(completed_body.get("updated_existing"))

        # Company admin may re-edit via the same first-login/complete API.
        admin_updated = self._complete_setup(
            body["username"],
            body["session_id"],
            mobile="+919812345681",
            display_name="Admin Re-edit Co",
        )
        admin_updated_body = admin_updated.json()
        self.assertEqual(admin_updated.status_code, 200, admin_updated_body)
        self.assertTrue(admin_updated_body.get("ok"), admin_updated_body)
        self.assertTrue(admin_updated_body.get("updated_existing"))
        self.assertEqual(
            (admin_updated_body.get("tenant") or {}).get("display_name"),
            "Admin Re-edit Co",
        )

        # Super admin may also update details for that tenant.
        updated = self._complete_setup(
            self.root_name,
            self.root_session,
            mobile="+919812345682",
            tenant_id=tenant_id,
            display_name="Super Setup Updated",
        )
        updated_body = updated.json()
        self.assertEqual(updated.status_code, 200, updated_body)
        self.assertTrue(updated_body.get("ok"), updated_body)
        self.assertTrue(updated_body.get("updated_existing"))
        self.assertEqual(
            (updated_body.get("tenant") or {}).get("display_name"),
            "Super Setup Updated",
        )
        # Super admin account must stay unscoped to the company tenant.
        root = database.get_admin_by_id(self.root_id)
        self.assertNotEqual(str(root.get("tenant_id") or "").strip(), tenant_id)

    def test_super_admin_can_upload_first_login_pdf_for_tenant(self):
        created = self._signup("super-upload", 89311)
        body = created.json()
        self.assertEqual(created.status_code, 200, body)
        tenant_id = body.get("tenant_id")
        completed = self._complete_setup(
            self.root_name,
            self.root_session,
            mobile="+919812345683",
            tenant_id=tenant_id,
            display_name="Upload Co",
        )
        self.assertEqual(completed.status_code, 200, completed.text)

        fake_summary = {"status": "configured", "version": 2, "tenant_id": tenant_id}

        def fake_run(**kwargs):
            self.assertEqual(kwargs.get("tid"), tenant_id)
            self.assertEqual(kwargs.get("role"), "super_admin")
            return fake_summary, None

        with patch.object(auth_routes, "_run_first_login_upload", side_effect=fake_run):
            uploaded = self.client.post(
                "/api/auth/first-login/upload",
                headers=self._root_headers(),
                json={
                    "tenant_id": tenant_id,
                    "lane": "kit",
                    "files": [
                        {
                            "filename": "company.pdf",
                            "content": base64.b64encode(b"%PDF-fake").decode(),
                        }
                    ],
                },
            )
        uploaded_body = uploaded.json()
        self.assertEqual(uploaded.status_code, 200, uploaded_body)
        self.assertTrue(uploaded_body.get("ok"), uploaded_body)
        self.assertEqual(uploaded_body.get("tenant_id"), tenant_id)
        self.assertEqual(
            (uploaded_body.get("upload") or {}).get("status"),
            "published",
        )

    def test_super_admin_first_login_requires_tenant_id(self):
        blocked = self._complete_setup(self.root_name, self.root_session)
        body = blocked.json()
        self.assertEqual(blocked.status_code, 400, body)
        self.assertIn("tenant_id", str(body.get("detail") or "").lower())

    def test_company_admin_with_no_grants_still_blocked(self):
        database.create_admin(
            encode_send2_username("ungranted-admin"),
            role="admin",
            session_id="ungranted-session",
            tenant_id="tenant-review",
            admin_id=89304,
        )
        blocked = self._complete_setup(
            "ungranted-admin", "ungranted-session", mobile="+919812345681"
        )
        body = blocked.json()
        self.assertEqual(blocked.status_code, 403, body)
        self.assertIn("setup_chatbot", str(body.get("detail") or ""))


class MenuPrivilegeCredentialTests(_ReviewApiCase):
    def test_save_rejects_mismatched_body_session(self):
        response = self.client.post(
            "/api/auth/menu-privileges/save",
            headers=self._root_headers(),
            json={
                "id": self.target_id,
                "select_all": True,
                "username": self.root_name,
                "session_id": "not-the-header-session",
            },
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body.get("success"), 0)
        self.assertEqual(body.get("code"), 401)
        self.assertEqual(body.get("detail"), "Invalid credentials")
        from db.privileges import menu_ids_for_user

        self.assertEqual(menu_ids_for_user(self.target_id), [])

    def test_save_rejects_body_username_sent_with_session(self):
        response = self.client.post(
            "/api/auth/menu-privileges/save",
            headers=self._root_headers(),
            json={
                "id": self.target_id,
                "privileges": {"chats": True},
                "username": "someone-else",
                "session_id": self.root_session,
            },
        )
        body = response.json()
        self.assertEqual(body.get("success"), 0)
        self.assertEqual(body.get("code"), 401)
        from db.privileges import menu_ids_for_user

        self.assertEqual(menu_ids_for_user(self.target_id), [])

    def test_save_accepts_headers_and_matching_body_credentials(self):
        response = self.client.post(
            "/api/auth/menu-privileges/save",
            headers=self._root_headers(),
            json={
                "id": self.target_id,
                "privileges": {"chats": True},
                "username": self.root_name,
                "session_id": self.root_session,
            },
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(body.get("ok"), body)
        self.assertNotEqual(body.get("success"), 0)
        active = {item["key"]: item["active"] for item in body["items"]}
        self.assertTrue(active["chats"])
        self.assertFalse(active["graphic"])

    def test_save_accepts_header_credentials_when_body_has_no_session(self):
        response = self.client.post(
            "/api/auth/menu-privileges/save",
            headers=self._root_headers(),
            json={"id": self.target_id, "privileges": {"graphic": True}},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(body.get("ok"), body)
        active = {item["key"]: item["active"] for item in body["items"]}
        self.assertTrue(active["graphic"])

    def test_create_admin_keeps_target_username_beside_caller_session(self):
        response = self.client.post(
            "/api/auth/create",
            headers=self._root_headers(),
            json={
                "username": "created-admin",
                "session_id": self.root_session,
                "role": "admin",
                "tenant_id": "tenant-review",
            },
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertNotEqual(body.get("code"), 401)
        self.assertEqual(body.get("username"), "created-admin")
        self.assertEqual(body.get("role"), "admin")

    def test_create_admin_still_rejects_wrong_body_session(self):
        response = self.client.post(
            "/api/auth/create",
            headers=self._root_headers(),
            json={
                "username": "created-admin",
                "session_id": "not-the-header-session",
                "role": "admin",
            },
        )
        body = response.json()
        self.assertEqual(body.get("success"), 0)
        self.assertEqual(body.get("code"), 401)
        self.assertIsNone(database.get_admin_by_username("created-admin"))
        self.assertIsNone(
            database.get_admin_by_username(encode_send2_username("created-admin"))
        )

    def test_save_rejects_mismatched_body_username_without_session(self):
        response = self.client.post(
            "/api/auth/menu-privileges/save",
            headers=self._root_headers(),
            json={
                "id": self.target_id,
                "privileges": {"chats": True},
                "username": "someone-else",
            },
        )
        body = response.json()
        self.assertEqual(body.get("success"), 0)
        self.assertEqual(body.get("code"), 401)
        from db.privileges import menu_ids_for_user

        self.assertEqual(menu_ids_for_user(self.target_id), [])


class WrongCredentialRejectionTests(_ReviewApiCase):
    """Wrong username / session_id / password must fail on protected APIs."""

    ROOT_PASSWORD = "Root-Correct-Password-9"

    def setUp(self):
        super().setUp()
        from services.send2_admin_register import _encrypt_password

        sealed = _encrypt_password(
            self.ROOT_PASSWORD,
            tenant_id="platform",
            admin_id=int(self.root_id),
        )
        database.update_admin(
            encode_send2_username(self.root_name),
            password_hash=sealed,
            salt="",
            tenant_id="platform",
        )

    def _assert_401(self, response):
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body.get("success"), 0, body)
        self.assertEqual(body.get("code"), 401, body)
        self.assertEqual(body.get("detail"), "Invalid credentials", body)

    def test_wrong_header_session_rejected(self):
        for path, payload in (
            ("/api/auth/me", {}),
            ("/api/auth/privileges", {}),
            ("/api/auth/menu-privileges/users", {}),
            ("/api/auth/menu-privileges/menus", {}),
            (
                "/api/auth/menu-privileges/save",
                {"id": self.target_id, "privileges": {"chats": True}},
            ),
        ):
            with self.subTest(path=path):
                response = self.client.post(
                    path,
                    headers={
                        "username": self.root_name,
                        "session_id": "wrong-session",
                    },
                    json=payload,
                )
                self._assert_401(response)

    def test_wrong_header_username_rejected(self):
        response = self.client.post(
            "/api/auth/privileges",
            headers={"username": "no-such-user", "session_id": self.root_session},
            json={},
        )
        self._assert_401(response)

    def test_wrong_body_password_rejected_even_with_valid_headers(self):
        for path, payload in (
            ("/api/auth/me", {}),
            ("/api/auth/privileges", {}),
            (
                "/api/auth/menu-privileges/save",
                {"id": self.target_id, "privileges": {"chats": True}},
            ),
            ("/api/auth/menu-privileges/menus", {}),
        ):
            with self.subTest(path=path):
                response = self.client.post(
                    path,
                    headers=self._root_headers(),
                    json={**payload, "password": "definitely-wrong"},
                )
                self._assert_401(response)

    def test_wrong_header_password_rejected(self):
        response = self.client.post(
            "/api/auth/privileges",
            headers={**self._root_headers(), "password": "definitely-wrong"},
            json={},
        )
        self._assert_401(response)

    def test_matching_password_still_allowed(self):
        response = self.client.post(
            "/api/auth/privileges",
            headers=self._root_headers(),
            json={"password": self.ROOT_PASSWORD},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertNotEqual(body.get("success"), 0, body)
        self.assertEqual(body.get("username"), self.root_name)

    def test_body_only_wrong_session_rejected(self):
        response = self.client.post(
            "/api/auth/privileges",
            json={"username": self.root_name, "session_id": "wrong-session"},
        )
        self._assert_401(response)


class MenuPrivilegeUsersFlagTests(_ReviewApiCase):
    def _set_flag(self, admin_id: int, flag):
        if flag is _UNSET:
            Repository("admins").collection.update_one({"id": admin_id}, {"$unset": {"flag": ""}})
        else:
            Repository("admins").update({"id": admin_id}, {"flag": flag})

    def test_user_dropdown_shows_flag_zero_as_disabled_and_keeps_missing_flag(self):
        visible_default = database.create_admin(
            encode_send2_username("flag-default"),
            role="admin",
            session_id="s-default",
            admin_id=89201,
        )
        visible_missing = database.create_admin(
            encode_send2_username("flag-missing"),
            role="admin",
            session_id="s-missing",
            admin_id=89202,
        )
        disabled_zero = database.create_admin(
            encode_send2_username("flag-zero"),
            role="admin",
            session_id="s-zero",
            admin_id=89203,
        )
        disabled_string = database.create_admin(
            encode_send2_username("flag-string-zero"),
            role="sub_admin",
            session_id="s-string",
            admin_id=89204,
        )
        visible_one = database.create_admin(
            encode_send2_username("flag-one"),
            role="sub_admin",
            session_id="s-one",
            admin_id=89205,
        )
        self._set_flag(visible_missing, _UNSET)
        self._set_flag(disabled_zero, 0)
        self._set_flag(disabled_string, "0")
        self._set_flag(visible_one, 1)
        # Schema default applies on insert; this row is the explicit flag=1 case.
        self.assertEqual(visible_default, 89201)

        response = self.client.post(
            "/api/auth/menu-privileges/users",
            headers=self._root_headers(),
            json={},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(body.get("ok"), body)
        by_name = {user["username"]: user for user in body["users"]}
        self.assertIn("flag-default", by_name)
        self.assertIn("flag-missing", by_name)
        self.assertIn("flag-one", by_name)
        self.assertIn("priv-target", by_name)
        self.assertIn("menu-admin", by_name)
        self.assertIn("flag-zero", by_name)
        self.assertIn("flag-string-zero", by_name)
        self.assertTrue(by_name["flag-default"]["enabled"])
        self.assertTrue(by_name["flag-missing"]["enabled"])
        self.assertTrue(by_name["flag-one"]["enabled"])
        self.assertFalse(by_name["flag-zero"]["enabled"])
        self.assertFalse(by_name["flag-string-zero"]["enabled"])
        self.assertNotIn(self.root_name, by_name)
        self.assertEqual(body["count"], len(body["users"]))

    def test_catalog_preserves_flag_zero(self):
        with patch(
            "db.privileges.list_menu_privileges",
            return_value=[
                {"id": 1, "menu_name": "graphic", "permission": "graphic", "flag": 0},
            ],
        ):
            rows = {row["key"]: row for row in menu_privilege_catalog()}
        self.assertEqual(rows["graphic"]["flag"], 0)
        self.assertEqual(rows["chats"]["flag"], 1)
        self.assertEqual(set(rows), set(MENU_PRIVILEGE_KEYS))


class MenuPrivilegeMenusTests(_ReviewApiCase):
    def test_menus_requires_login(self):
        for method in ("get", "post"):
            response = getattr(self.client, method)("/api/auth/menu-privileges/menus")
            body = response.json()
            self.assertEqual(body.get("success"), 0, body)
            self.assertEqual(body.get("code"), 401, body)

    def test_menus_post_for_super_admin_are_all_active(self):
        response = self.client.post(
            "/api/auth/menu-privileges/menus",
            headers=self._root_headers(),
            json={},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(body.get("ok"), body)
        self.assertEqual(body["count"], len(MENU_PRIVILEGE_KEYS))
        keys = [item["key"] for item in body["items"]]
        self.assertEqual(keys, list(MENU_PRIVILEGE_KEYS))
        for item in body["items"]:
            self.assertEqual(item["flag"], 1)
            self.assertTrue(item["active"])
            self.assertIn("label", item)
            self.assertIn("permission", item)

    def test_menus_for_admin_reflects_grants_only(self):
        set_user_menu_privileges(self.admin_id, ["chats", "menu"])
        response = self.client.post(
            "/api/auth/menu-privileges/menus",
            headers={"username": self.admin_name, "session_id": self.admin_session},
            json={},
        )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertTrue(body.get("ok"), body)
        active = {item["key"]: item["active"] for item in body["items"]}
        self.assertEqual(set(active), set(MENU_PRIVILEGE_KEYS))
        self.assertTrue(active["chats"])
        self.assertTrue(active["menu"])
        self.assertFalse(active["graphic"])
        self.assertFalse(active["profile"])

    def test_menus_allows_non_super_admin(self):
        menus = self.client.post(
            "/api/auth/menu-privileges/menus",
            headers={"username": self.admin_name, "session_id": self.admin_session},
            json={},
        )
        self.assertEqual(menus.status_code, 200, menus.text)
        self.assertTrue(menus.json().get("ok"))

        users = self.client.post(
            "/api/auth/menu-privileges/users",
            headers={"username": self.admin_name, "session_id": self.admin_session},
            json={},
        )
        self.assertEqual(users.status_code, 403, users.text)

    def test_menus_omits_catalog_rows_with_flag_zero(self):
        fake = [
            {
                "id": 1,
                "key": "graphic",
                "menu_name": "graphic",
                "permission": "graphic",
                "label": "Graphic",
                "description": "",
                "flag": 0,
            },
            {
                "id": 2,
                "key": "chats",
                "menu_name": "chats",
                "permission": "chats",
                "label": "Chats",
                "description": "",
                "flag": 1,
            },
        ]
        with patch("db.privileges.menu_privilege_catalog", return_value=fake), patch(
            "db.privileges.ensure_menu_privilege_catalog", return_value=[]
        ):
            response = self.client.post(
                "/api/auth/menu-privileges/menus",
                headers=self._root_headers(),
                json={},
            )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual([item["key"] for item in body["items"]], ["chats"])
        self.assertEqual(body["count"], 1)
        self.assertTrue(body["items"][0]["active"])


class MenuDeleteRouteTests(_ReviewApiCase):
    def setUp(self):
        super().setUp()
        from routes import tenants as tenants_routes

        app = FastAPI()
        app.include_router(tenants_routes.router)
        app.include_router(auth_routes.router)
        app.middleware("http")(admin_session_auth_middleware)
        self.client = TestClient(app, raise_server_exceptions=False)
        self.tenants_routes = tenants_routes

    def test_static_menu_routes_are_registered_before_tenant_paths(self):
        paths = [getattr(route, "path", "") for route in self.tenants_routes.router.routes]
        first_param = next(index for index, path in enumerate(paths) if "{" in path)
        for suffix in ("/menu/list", "/menu/add", "/menu/update", "/menu/delete"):
            path = "/api/admin/tenants" + suffix
            self.assertIn(path, paths)
            self.assertLess(paths.index(path), first_param)

    def test_menu_delete_reaches_menu_delete_for_tenant_admin(self):
        from shared.tenancy import store as tenancy_store

        tenancy_store.ensure_tenant(
            "menu-co",
            slug="menu-co",
            vertical="generic",
            display_name="Menu Co",
            mobile_number="919800011122",
            status="active",
        )
        session = "menu-deleter-session"
        database.create_admin(
            encode_send2_username("menu-deleter"),
            role="admin",
            permissions={},
            session_id=session,
            tenant_id="menu-co",
            admin_id=89401,
        )
        headers = {"username": "menu-deleter", "session_id": session}
        added = self.client.post(
            "/api/admin/tenants/menu/add",
            headers=headers,
            json={"title": "Store hours", "publish": False},
        )
        added_body = added.json()
        self.assertEqual(added.status_code, 200, added_body)
        button_id = next(
            (
                button.get("id")
                for button in (added_body.get("menu") or {}).get("buttons") or []
                if button.get("title") == "Store hours"
            ),
            None,
        )
        self.assertTrue(button_id, added_body)

        deleted = self.client.post(
            "/api/admin/tenants/menu/delete",
            headers=headers,
            json={"id": button_id, "publish": False},
        )
        deleted_body = deleted.json()
        self.assertEqual(deleted.status_code, 200, deleted_body)
        self.assertTrue(deleted_body.get("ok"), deleted_body)
        self.assertNotIn("purged", deleted_body)
        detail = str(deleted_body.get("detail") or "")
        self.assertNotIn("permanently delete", detail.lower())
        buttons = (deleted_body.get("menu") or {}).get("buttons") or []
        self.assertNotIn(button_id, [button.get("id") for button in buttons])
        self.assertNotIn("Store hours", [button.get("title") for button in buttons])


if __name__ == "__main__":
    unittest.main()
