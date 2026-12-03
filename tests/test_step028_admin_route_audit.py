# -*- coding: utf-8 -*-
"""STEP-028：全量 Admin 路由鉴权、写总闸与 GET 副作用静态门禁。"""

import ast
import inspect
import textwrap
from collections import Counter

from fastapi import APIRouter, Depends, FastAPI

from backend.main import app
from backend.utils.admin_auth import deny_observer_export, get_current_admin
from tests.admin_route_audit import (
    EXPECTED_METHOD_COUNTS,
    EXPORT_PATHS,
    VOICE_ROUTE_ROLES,
    WRITE_METHODS,
    admin_routes,
    declared_role_sets,
    dependency_calls,
)


ANONYMOUS_ADMIN_ROUTES = {("POST", "/api/admin/auth/login")}
FORBIDDEN_GET_CALLS = {
    "publish_config",
    "save_draft",
    "discard_draft",
    "rollback_config",
    "create_entry",
    "update_entry",
    "delete_entry",
    "upsert_api_key",
    "_do_test_connection",
    "add_task",
    "generate",
    "retry",
    "reset",
}
FORBIDDEN_DB_METHODS = {"add", "add_all", "delete", "commit", "flush", "merge"}
DIRECT_CACHE_WRITE_ALLOWLIST = {
    ("GET", "/api/admin/system/status"),
    ("GET", "/api/admin/third-party/status"),
}


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def test_inventory_includes_direct_and_hidden_nested_routes_with_inherited_dependencies():
    application = FastAPI()
    section = APIRouter()
    reports = APIRouter()

    @application.get("/api/admin/status", dependencies=[Depends(get_current_admin)])
    @reports.get("/snapshot", include_in_schema=False)
    async def read_status():
        return {}

    section.include_router(reports, prefix="/reports")
    application.include_router(section, prefix="/api/admin", dependencies=[Depends(get_current_admin)])
    application.include_router(section, prefix="/public")

    routes = admin_routes(application)
    assert {path for path, _ in routes} == {"/api/admin/status", "/api/admin/reports/snapshot"}
    for path, route in routes:
        assert get_current_admin in dependency_calls(route.dependant), path


def test_all_admin_routes_except_login_have_complete_admin_authentication():
    routes = admin_routes(app)
    methods = {
        (method, path)
        for path, route in routes
        for method in route.methods
    }
    assert len(routes) == sum(EXPECTED_METHOD_COUNTS.values())
    assert Counter(method for method, _ in methods) == EXPECTED_METHOD_COUNTS
    assert ANONYMOUS_ADMIN_ROUTES <= methods
    published = {
        (method, route.path_format)
        for _, route in routes if route.include_in_schema
        for method in route.methods
    }
    assert published == {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path == "/api/admin" or path.startswith("/api/admin/")
        for method in operations
    }

    seen = set()
    for path, route in routes:
        for method in route.methods:
            key = (method, path)
            assert key not in seen, key
            seen.add(key)
            calls = dependency_calls(route.dependant)
            if key in ANONYMOUS_ADMIN_ROUTES:
                assert get_current_admin not in calls
            else:
                assert get_current_admin in calls, key


def test_voice_and_crisis_routes_have_exact_methods_and_roles():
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


def test_every_admin_write_uses_the_observer_method_gate_and_exports_are_marked():
    marked_exports = set()
    routes = admin_routes(app)
    for path, route in routes:
        calls = dependency_calls(route.dependant)
        for method in route.methods & WRITE_METHODS:
            if (method, path) in ANONYMOUS_ADMIN_ROUTES:
                continue
            assert get_current_admin in calls, (method, path)
        if deny_observer_export in calls:
            marked_exports.update((method, path) for method in route.methods)

    expected_exports = {("POST", path) for path in EXPORT_PATHS}
    assert marked_exports == expected_exports
    discovered_exports = {
        (method, path)
        for path, route in routes
        if any(marker in path.lower() for marker in ("export", "download"))
        for method in route.methods
    }
    assert discovered_exports == expected_exports


def test_all_admin_get_head_handlers_have_no_forbidden_business_side_effects():
    audited = set()
    direct_cache_writers = set()
    for path, route in admin_routes(app):
        for method in route.methods & {"GET", "HEAD"}:
            source = textwrap.dedent(inspect.getsource(route.endpoint))
            tree = ast.parse(source)
            audited.add((method, path))

            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    call_name = _call_name(node)
                    if call_name == "_set_cached":
                        direct_cache_writers.add((method, path))
                        continue
                    assert call_name not in FORBIDDEN_GET_CALLS, (
                        method,
                        path,
                        call_name,
                    )
                    if (
                        isinstance(node.func, ast.Attribute)
                        and call_name in FORBIDDEN_DB_METHODS
                        and isinstance(node.func.value, ast.Name)
                    ):
                        assert node.func.value.id not in {"db", "session"}, (
                            method,
                            path,
                            ast.unparse(node.func),
                        )
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    assert not any(isinstance(target, ast.Attribute) for target in targets), (
                        method,
                        path,
                        "attribute assignment",
                    )

    assert len(audited) == sum(EXPECTED_METHOD_COUNTS.get(m, 0) for m in ("GET", "HEAD"))
    assert direct_cache_writers == DIRECT_CACHE_WRITE_ALLOWLIST
