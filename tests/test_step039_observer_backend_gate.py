"""STEP-039 aggregate backend permission gate for the five admin roles."""

from collections import Counter
from pathlib import Path

from backend.main import app
from backend.utils import admin_auth
from backend.utils.admin_auth import (
    _OBSERVER_BLOCKED_METHODS,
    _OBSERVER_SELF_SERVICE_EXCEPTIONS,
    deny_observer_export,
    get_current_admin,
)
from tests.admin_route_audit import (
    EXPECTED_METHOD_COUNTS,
    EXPORT_PATHS,
    VOICE_ROUTE_ROLES,
    WRITE_METHODS,
    admin_routes,
    declared_role_sets,
    dependency_calls,
)


ROOT = Path(__file__).resolve().parents[1]


def test_step039_route_inventory_auth_write_gate_and_exact_exceptions():
    routes = admin_routes(app)
    methods = {
        (method, path)
        for path, route in routes
        for method in route.methods
    }
    assert len(routes) == sum(EXPECTED_METHOD_COUNTS.values())
    assert Counter(method for method, _ in methods) == EXPECTED_METHOD_COUNTS
    assert _OBSERVER_BLOCKED_METHODS == frozenset(WRITE_METHODS)
    assert _OBSERVER_SELF_SERVICE_EXCEPTIONS == frozenset(
        {
            ("POST", "/api/admin/auth/logout"),
            ("POST", "/api/admin/auth/change-password"),
        }
    )
    assert getattr(
        admin_auth,
        "_OBSERVER_AUDITED_DENIAL_EXCEPTIONS",
        None,
    ) == frozenset(
        {
            (
                "POST",
                "/api/admin/voice/config/capabilities/{capability_key}/force-test",
            )
        }
    )

    for path, route in routes:
        calls = dependency_calls(route.dependant)
        for method in route.methods:
            if (method, path) == ("POST", "/api/admin/auth/login"):
                continue
            assert get_current_admin in calls, (method, path)


def test_step039_voice_routes_have_exact_methods_and_role_boundaries():
    actual = {}
    for path, route in admin_routes(app):
        if not (
            path.startswith("/api/admin/voice/")
            or path.startswith("/api/admin/safety-rules/crisis-keywords")
        ):
            continue
        for method in route.methods:
            actual[(method, path)] = declared_role_sets(route.dependant)

    assert set(actual) == set(VOICE_ROUTE_ROLES)
    assert actual == {
        route: {roles}
        for route, roles in VOICE_ROUTE_ROLES.items()
    }


def test_step039_all_and_only_builtin_exports_have_observer_denial():
    marked = set()
    discovered = set()
    for path, route in admin_routes(app):
        calls = dependency_calls(route.dependant)
        if deny_observer_export in calls:
            marked.add(path)
        if any(marker in path.lower() for marker in ("export", "download")):
            discovered.add(path)
    assert discovered == EXPORT_PATHS
    assert marked == EXPORT_PATHS


def test_step039_executable_gate_suite_covers_all_required_boundaries():
    required_evidence = {
        "tests/test_admin_auth.py": (
            "test_observer_write_methods_are_blocked_before_endpoint",
            "test_only_exact_auth_post_paths_are_exempt",
            "test_anonymous_preflight_returns_only_cors_response",
        ),
        "tests/test_step016_four_role_regression.py": (
            "super_admin",
            "ops_admin",
            "ai_trainer",
            "tech_ops",
        ),
        "tests/test_step021_observer_exports.py": (
            "/api/admin/operation-logs/export",
            "/api/admin/stats/report/export",
            "/api/admin/system/logs/export",
        ),
        "tests/test_realtime_voice_step033_records.py": (
            "/api/admin/voice/calls/export",
            "test_r04_real_auth_role_denials_are_audited",
        ),
        "tests/test_step027_observer_credential_status.py": (
            "credential_configured",
            '"enabled": True',
            "USER_KEY_HASH",
        ),
        "tests/test_step030_observer_accounts_guard.py": (
            "test_observer_all_six_account_apis_are_403_without_data_or_mutation",
            "test_super_admin_account_management_lifecycle_remains_available",
        ),
    }
    for relative_path, markers in required_evidence.items():
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        for marker in markers:
            assert marker in source, (relative_path, marker)
