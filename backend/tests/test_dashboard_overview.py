"""Contract tests for the consolidated dashboard API."""

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from routes import admin as admin_routes
from routes.api_errors import _scoped_tenant_id, list_api_errors


class DashboardOverviewTests(unittest.TestCase):
    def test_only_consolidated_dashboard_route_is_registered(self):
        methods_by_path = {
            route.path: set(route.methods or set())
            for route in admin_routes.router.routes
        }
        self.assertEqual(
            methods_by_path.get("/api/admin/dashboard/overview"), {"POST"}
        )
        for old_path in (
            "/api/admin/dashboard/stats",
            "/api/admin/analytics/overview",
            "/api/admin/analytics/response-time",
            "/api/admin/analytics/frequent-questions",
        ):
            self.assertNotIn(old_path, methods_by_path)

    @patch.object(admin_routes, "analytics_frequent_questions")
    @patch.object(admin_routes, "analytics_response_time")
    @patch.object(admin_routes, "analytics_overview")
    @patch.object(admin_routes, "load_dashboard_stats")
    @patch.object(admin_routes, "use_mongodb", return_value=False)
    @patch.object(admin_routes, "list_products")
    @patch.object(admin_routes, "list_admin_files")
    def test_tenant_admin_receives_one_merged_tenant_scoped_response(
        self,
        list_files,
        list_products,
        _use_mongodb,
        load_stats,
        analytics_overview,
        response_time,
        frequent_questions,
    ):
        list_files.return_value = [
            {"module": "kb"},
            {"module": "faq"},
        ]
        list_products.return_value = [{"id": 1}]
        load_stats.return_value = {"total_orders": 2, "top_questions": []}
        analytics_overview.return_value = {
            "days": 7,
            "total_messages": 12,
            "route_breakdown": [],
        }
        response_time.return_value = {"days": 7, "data": [{"date": "2026-11-17"}]}
        frequent_questions.return_value = {
            "days": 7,
            "total_unique": 1,
            "questions": [{"query": "Hello", "count": 2}],
        }

        result = admin_routes.dashboard_overview(
            days=7,
            limit=8,
            current_admin={"role": "admin", "tenant_id": "c"},
        )

        list_files.assert_called_once_with(tenant_id="c")
        list_products.assert_called_once_with(limit=10000, tenant_id="c")
        load_stats.assert_called_once_with(
            kb_count=1,
            faq_count=1,
            product_count=1,
            tenant_id="c",
        )
        analytics_overview.assert_called_once_with(days=7, tenant_id="c")
        response_time.assert_called_once_with(days=7, tenant_id="c")
        frequent_questions.assert_called_once_with(days=7, limit=8, tenant_id="c")
        self.assertEqual(result["total_orders"], 2)
        self.assertEqual(result["total_messages"], 12)
        self.assertEqual(result["response_time"], [{"date": "2026-11-17"}])
        self.assertEqual(result["frequent_questions"], [{"query": "Hello", "count": 2}])
        self.assertEqual(result["total_unique_questions"], 1)
        # Nested dashboard cards are always present (empty defaults when section fails)
        for key in (
            "identity",
            "tenants",
            "tenant_detail",
            "inbox",
            "chat_history",
            "crawl",
            "customers",
            "errors",
            "send2_credentials",
            "my_requests",
        ):
            self.assertIn(key, result)
        self.assertEqual(result["tenant_id"], "c")
        self.assertIn("queue", result["inbox"])
        self.assertIn("count", result["inbox"])
        self.assertIn("customers", result["customers"])
        self.assertIn("history", result["chat_history"])
        self.assertIn("configured", result["send2_credentials"])

    @patch.object(admin_routes, "analytics_frequent_questions")
    @patch.object(admin_routes, "analytics_response_time")
    @patch.object(admin_routes, "analytics_overview")
    @patch.object(admin_routes, "load_dashboard_stats")
    @patch.object(admin_routes, "use_mongodb", return_value=False)
    @patch.object(admin_routes, "list_products")
    @patch.object(admin_routes, "list_admin_files")
    def test_super_without_user_id_stays_platform_wide(
        self,
        list_files,
        list_products,
        _use_mongodb,
        load_stats,
        analytics_overview,
        response_time,
        frequent_questions,
    ):
        list_files.return_value = []
        list_products.return_value = []
        load_stats.return_value = {"total_orders": 9, "top_questions": []}
        analytics_overview.return_value = {
            "days": 7,
            "total_messages": 3,
            "route_breakdown": [],
        }
        response_time.return_value = {"days": 7, "data": []}
        frequent_questions.return_value = {
            "days": 7,
            "total_unique": 0,
            "questions": [],
        }

        result = admin_routes.dashboard_overview(
            days=7,
            limit=8,
            body=admin_routes.DashboardOverviewRequest(),
            current_admin={"role": "super_admin", "id": 1, "username": "Customercare"},
        )

        list_files.assert_called_once_with()
        load_stats.assert_called_once_with(
            kb_count=0, faq_count=0, product_count=0, tenant_id=None
        )
        analytics_overview.assert_called_once_with(days=7, tenant_id=None)
        self.assertIsNone(result["tenant_id"])
        self.assertEqual(result["total_orders"], 9)

    @patch.object(admin_routes, "analytics_frequent_questions")
    @patch.object(admin_routes, "analytics_response_time")
    @patch.object(admin_routes, "analytics_overview")
    @patch.object(admin_routes, "load_dashboard_stats")
    @patch.object(admin_routes, "use_mongodb", return_value=False)
    @patch.object(admin_routes, "list_products")
    @patch.object(admin_routes, "list_admin_files")
    @patch.object(
        admin_routes,
        "_resolve_page_target_admin",
        return_value={
            "user_id": 91001,
            "username": "alpha-admin",
            "role": "admin",
            "tenant_id": "tenant-a",
        },
    )
    def test_super_with_user_id_scopes_to_that_tenant(
        self,
        _resolve,
        list_files,
        list_products,
        _use_mongodb,
        load_stats,
        analytics_overview,
        response_time,
        frequent_questions,
    ):
        list_files.return_value = [{"module": "kb"}]
        list_products.return_value = [{"id": 1}]
        load_stats.return_value = {"total_orders": 1, "top_questions": []}
        analytics_overview.return_value = {
            "days": 7,
            "total_messages": 5,
            "route_breakdown": [],
        }
        response_time.return_value = {"days": 7, "data": []}
        frequent_questions.return_value = {
            "days": 7,
            "total_unique": 0,
            "questions": [],
        }

        result = admin_routes.dashboard_overview(
            days=7,
            limit=8,
            body=admin_routes.DashboardOverviewRequest(user_id=91001),
            current_admin={"role": "super_admin", "id": 1, "username": "Customercare"},
        )

        _resolve.assert_called_once_with(91001)
        list_files.assert_called_once_with(tenant_id="tenant-a")
        load_stats.assert_called_once_with(
            kb_count=1, faq_count=0, product_count=1, tenant_id="tenant-a"
        )
        analytics_overview.assert_called_once_with(days=7, tenant_id="tenant-a")
        self.assertEqual(result["tenant_id"], "tenant-a")
        for key in ("identity", "tenants", "inbox", "customers", "errors"):
            self.assertIn(key, result)

    @patch.object(
        admin_routes,
        "_resolve_page_target_admin",
        side_effect=HTTPException(status_code=404, detail="Admin user_id=999 not found"),
    )
    def test_super_unknown_user_id_raises_clean_error(self, _resolve):
        with self.assertRaises(HTTPException) as ctx:
            admin_routes.dashboard_overview(
                days=7,
                limit=8,
                body=admin_routes.DashboardOverviewRequest(user_id=999),
                current_admin={"role": "super_admin", "id": 1},
            )
        self.assertEqual(ctx.exception.status_code, 404)
        _resolve.assert_called_once_with(999)

    @patch(
        "database.get_admin_by_id",
        return_value={"id": 3042, "role": "super_admin", "username": "Customercare", "tenant_id": ""},
    )
    def test_super_platform_user_id_is_clean_error(self, _get):
        with self.assertRaises(HTTPException) as ctx:
            admin_routes._resolve_page_target_admin(3042)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("platform", str(ctx.exception.detail).lower())


class DashboardErrorsScopeTests(unittest.TestCase):
    def test_super_honours_tenant_id_filter(self):
        self.assertEqual(
            _scoped_tenant_id({"role": "super_admin"}, "tenant-a"),
            "tenant-a",
        )
        self.assertIsNone(_scoped_tenant_id({"role": "super_admin"}, None))
        self.assertIsNone(_scoped_tenant_id({"role": "super_admin"}, ""))

    def test_admin_login_wins_over_foreign_tenant_id(self):
        own = _scoped_tenant_id(
            {"role": "admin", "tenant_id": "tenant-a"},
            "tenant-b",
        )
        self.assertEqual(own, "tenant-a")

    @patch("routes.api_errors.count_errors", return_value=1)
    @patch(
        "routes.api_errors.list_recent_errors",
        return_value=[{"id": 1, "tenant_id": "tenant-a"}],
    )
    def test_list_errors_body_tenant_id_for_super(self, list_rows, count_rows):
        from routes.api_errors import ErrorsListRequest

        payload = list_api_errors(
            current_admin={"role": "super_admin"},
            body=ErrorsListRequest(tenant_id="tenant-a", limit=10),
        )
        list_rows.assert_called_once()
        kwargs = list_rows.call_args.kwargs
        self.assertEqual(kwargs.get("tenant_id"), "tenant-a")
        self.assertEqual(payload["count"], 1)

    @patch("routes.api_errors.count_errors", return_value=0)
    @patch("routes.api_errors.list_recent_errors", return_value=[])
    def test_list_errors_admin_ignores_foreign_body_tenant(self, list_rows, count_rows):
        from routes.api_errors import ErrorsListRequest

        list_api_errors(
            current_admin={"role": "admin", "tenant_id": "tenant-a"},
            body=ErrorsListRequest(tenant_id="tenant-b"),
        )
        kwargs = list_rows.call_args.kwargs
        self.assertEqual(kwargs.get("tenant_id"), "tenant-a")


if __name__ == "__main__":
    unittest.main()
