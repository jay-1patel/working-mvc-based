"""Signup, menu-privilege credential checks, user-list flag, and menus API.

Covers the review fixes that had no route tests: repeat signup must not 502,
a repeat signup must not rename another admins.id, a body session_id that
disagrees with the headers is rejected, the user dropdown hides flag 0, and
GET/POST /api/auth/menu-privileges/menus returns the active catalog.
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

    def test_repeat_signup_updates_same_account(self):
        first = self._signup("repeat-signup", 89102, password="Signup-Password-1")
        self.assertEqual(first.status_code, 200, first.text)
        first_session = first.json().get("session_id")

        second = self._signup("repeat-signup", 89102, password="Signup-Password-2")
        body = second.json()
        self.assertEqual(second.status_code, 200, body)
        self.assertNotEqual(body.get("code"), 502)
        self.assertNotEqual(body.get("detail"), "Signup failed")
        self.assertEqual(body.get("action"), "updated")
        self.assertEqual(body.get("username"), "repeat-signup")
        self.assertNotEqual(body.get("session_id"), first_session)
        stored = database.get_admin_by_id(89102)
        self.assertEqual(stored.get("username"), "repeat-signup")

    def test_repeat_signup_of_legacy_encoded_username_does_not_look_like_takeover(self):
        database.create_admin(
            encode_send2_username("legacy-owner"),
            role="admin",
            session_id="legacy-session",
            tenant_id="tenant-review",
            admin_id=89103,
        )
        response = self._signup("legacy-owner", 89103)
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual(body.get("action"), "updated")
        self.assertEqual(body.get("username"), "legacy-owner")
        self.assertEqual(database.get_admin_by_id(89103).get("username"), "legacy-owner")

    def test_repeat_signup_cannot_take_over_different_username(self):
        created = self._signup("owned-account", 89104)
        self.assertEqual(created.status_code, 200, created.text)

        takeover = self._signup("attacker-account", 89104)
        body = takeover.json()
        self.assertEqual(takeover.status_code, 400, body)
        self.assertIn("different username", str(body.get("detail") or ""))
        self.assertNotEqual(body.get("code"), 502)
        stored = database.get_admin_by_id(89104)
        self.assertEqual(stored.get("username"), "owned-account")
        self.assertNotEqual(stored.get("username"), "attacker-account")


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


class MenuPrivilegeUsersFlagTests(_ReviewApiCase):
    def _set_flag(self, admin_id: int, flag):
        if flag is _UNSET:
            Repository("admins").collection.update_one({"id": admin_id}, {"$unset": {"flag": ""}})
        else:
            Repository("admins").update({"id": admin_id}, {"flag": flag})

    def test_user_dropdown_hides_flag_zero_and_keeps_missing_flag(self):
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
        hidden_zero = database.create_admin(
            encode_send2_username("flag-zero"),
            role="admin",
            session_id="s-zero",
            admin_id=89203,
        )
        hidden_string = database.create_admin(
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
        self._set_flag(hidden_zero, 0)
        self._set_flag(hidden_string, "0")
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
        names = {user["username"] for user in body["users"]}
        self.assertIn("flag-default", names)
        self.assertIn("flag-missing", names)
        self.assertIn("flag-one", names)
        self.assertIn("priv-target", names)
        self.assertIn("menu-admin", names)
        self.assertNotIn("flag-zero", names)
        self.assertNotIn("flag-string-zero", names)
        self.assertNotIn(self.root_name, names)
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

    def test_menus_get_and_post_for_super_admin_are_all_active(self):
        for method in ("get", "post"):
            kwargs = {"headers": self._root_headers()}
            if method == "post":
                kwargs["json"] = {}
            response = getattr(self.client, method)("/api/auth/menu-privileges/menus", **kwargs)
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
        response = self.client.get(
            "/api/auth/menu-privileges/menus",
            headers={"username": self.admin_name, "session_id": self.admin_session},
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
            response = self.client.get(
                "/api/auth/menu-privileges/menus",
                headers=self._root_headers(),
            )
        body = response.json()
        self.assertEqual(response.status_code, 200, body)
        self.assertEqual([item["key"] for item in body["items"]], ["chats"])
        self.assertEqual(body["count"], 1)
        self.assertTrue(body["items"][0]["active"])


if __name__ == "__main__":
    unittest.main()
