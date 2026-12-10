"""P0: POST /faqs must require authentication and tenant scope."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
for path in (BACKEND_DIR, PROJECT_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)


class FaqsRouteAuthTests(unittest.TestCase):
    def test_faqs_rejects_unauthenticated(self):
        from routes import faqs as faqs_routes

        app = FastAPI()
        app.include_router(faqs_routes.router)
        client = TestClient(app)
        resp = client.post("/faqs")
        self.assertIn(resp.status_code, (401, 403, 422))

    def test_faqs_scoped_to_session_tenant(self):
        from routes import faqs as faqs_routes
        from routes.auth import get_current_admin

        app = FastAPI()
        app.include_router(faqs_routes.router)
        app.dependency_overrides[get_current_admin] = lambda: {
            "id": 1,
            "username": "tenant_admin",
            "role": "admin",
            "tenant_id": "spiritual",
        }
        client = TestClient(app)
        fake_rows = [
            {
                "id": 1,
                "source_file": "a.pdf",
                "content": "hello",
                "content_type": "text",
                "module": "faq",
                "tenant_id": "spiritual",
            }
        ]
        with patch.object(faqs_routes, "use_mongodb", return_value=True), patch(
            "db.mongo.Repository"
        ) as repo_cls:
            repo = MagicMock()
            repo.find_all.return_value = fake_rows
            repo_cls.return_value = repo
            resp = client.post("/faqs")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(len(resp.json().get("faqs") or []), 1)
        self.assertEqual(repo.find_all.call_args.args[0].get("tenant_id"), "spiritual")


if __name__ == "__main__":
    unittest.main()
