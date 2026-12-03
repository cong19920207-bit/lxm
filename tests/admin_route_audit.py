"""Shared inventory for the admin HTTP permission audits."""
import inspect

from fastapi import routing


# Reviewed against the published admin HTTP operations. New operations require review.
EXPECTED_METHOD_COUNTS = {"GET": 169, "POST": 100, "PUT": 42, "PATCH": 5, "DELETE": 31}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
EXPORT_PATHS = {
    "/api/admin/operation-logs/export",
    "/api/admin/stats/report/export",
    "/api/admin/system/logs/export",
    "/api/admin/voice/calls/export",
}

# docs/contract/current/realtime-voice/api.md defines these route-level roles.
SUPER = frozenset({"super_admin"})
TECH = SUPER | {"tech_ops"}
CONTENT = SUPER | {"ai_trainer"}
OPS = SUPER | {"ops_admin"}
ALL_ROLES = TECH | CONTENT | OPS | {"observer"}
CALL_READ = OPS | {"observer"}
PROMPT_READ = CONTENT | {"observer"}

VOICE_ROUTE_ROLES = {
    ("GET", "/api/admin/voice/config/{key}"): ALL_ROLES,
    ("GET", "/api/admin/voice/config/{key}/history"): ALL_ROLES,
    ("GET", "/api/admin/voice/config/{key}/history/{version}"): ALL_ROLES,
    ("GET", "/api/admin/voice/capability-evidence/{evidence_report_id}"): ALL_ROLES,
    ("PATCH", "/api/admin/voice/config/config/draft/{section}"): TECH,
    ("PATCH", "/api/admin/voice/config/script/draft/{section}"): CONTENT,
    ("DELETE", "/api/admin/voice/config/config/draft/{section}"): TECH,
    ("DELETE", "/api/admin/voice/config/script/draft/{section}"): CONTENT,
    ("DELETE", "/api/admin/voice/config/config/draft"): TECH,
    ("DELETE", "/api/admin/voice/config/script/draft"): CONTENT,
    ("POST", "/api/admin/voice/config/config/validate"): TECH,
    ("POST", "/api/admin/voice/config/script/validate"): CONTENT,
    ("POST", "/api/admin/voice/config/config/publish"): TECH,
    ("POST", "/api/admin/voice/config/script/publish"): CONTENT,
    ("POST", "/api/admin/voice/config/config/rollback"): TECH,
    ("POST", "/api/admin/voice/config/script/rollback"): CONTENT,
    ("POST", "/api/admin/voice/config/test-connection"): TECH,
    ("POST", "/api/admin/voice/config/test-capability"): TECH,
    # All roles reach the audited decision. Only super_admin can force a test.
    ("POST", "/api/admin/voice/config/capabilities/{capability_key}/force-test"): ALL_ROLES,
    ("GET", "/api/admin/voice/prompt-view"): PROMPT_READ,
    ("GET", "/api/admin/voice/prompt-view/{prompt_key}"): PROMPT_READ,
    ("POST", "/api/admin/voice/config/test-playback"): TECH,
    ("POST", "/api/admin/voice/config/test-playback/{test_id}/ack"): TECH,
    ("POST", "/api/admin/voice/config/test-playback/{test_id}/stop-ack"): TECH,
    ("GET", "/api/admin/voice/master-switch"): ALL_ROLES,
    ("POST", "/api/admin/voice/master-switch/publish"): TECH,
    ("GET", "/api/admin/voice/master-switch/diagnostics"): ALL_ROLES,
    ("POST", "/api/admin/voice/master-switch/diagnostics/probes"): TECH,
    ("GET", "/api/admin/voice/master-switch/diagnostics/probes/{probe_id}"): ALL_ROLES,
    ("GET", "/api/admin/voice/users/{user_id}/quota"): CALL_READ,
    ("POST", "/api/admin/voice/users/{user_id}/quota/extra"): OPS,
    ("GET", "/api/admin/voice/ops/active-calls"): TECH | {"observer"},
    ("POST", "/api/admin/voice/ops/soft-stop"): TECH,
    ("POST", "/api/admin/voice/ops/hard-stop"): TECH,
    ("POST", "/api/admin/voice/calls/{call_id}/force-end"): TECH,
    ("GET", "/api/admin/voice/crisis-records"): SUPER,
    ("GET", "/api/admin/voice/crisis-records/{record_id}"): SUPER,
    ("PUT", "/api/admin/safety-rules/crisis-keywords"): CONTENT,
    ("GET", "/api/admin/safety-rules/crisis-keywords/history"): PROMPT_READ,
    ("POST", "/api/admin/safety-rules/crisis-keywords/rollback"): CONTENT,
    ("GET", "/api/admin/voice/calls"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}/turns"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}/usage"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}/config"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}/audit"): CALL_READ,
    ("GET", "/api/admin/voice/calls/{call_id}/debug"): SUPER,
    ("POST", "/api/admin/voice/calls/export"): OPS,
    ("DELETE", "/api/admin/voice/calls/{call_id}"): SUPER,
    ("GET", "/api/admin/voice/calls/{call_id}/jobs"): CALL_READ | {"tech_ops"},
    ("POST", "/api/admin/voice/jobs/{job_id}/retry"): TECH,
    ("POST", "/api/admin/voice/summary-jobs/{job_id}/retry"): TECH,
    ("GET", "/api/admin/voice/metrics/dictionary"): ALL_ROLES,
    ("GET", "/api/admin/voice/metrics/daily"): ALL_ROLES,
    ("GET", "/api/admin/voice/metrics/observations"): ALL_ROLES,
    ("GET", "/api/admin/voice/metrics/history"): ALL_ROLES,
    ("GET", "/api/admin/voice/metrics/billing-preview"): ALL_ROLES,
}


def admin_routes(app):
    # The same contexts used by FastAPI carry inherited prefixes and dependencies.
    # Earlier versions expose already-flattened routes in app.routes.
    iter_routes = getattr(routing, "iter_route_contexts", iter)
    routes = []
    for route in iter_routes(app.routes):
        path = route.path or ""
        if path == "/api/admin" or path.startswith("/api/admin/"):
            assert getattr(route, "methods", None), f"Unclassified admin route: {path}"
            routes.append((path, route))
    return routes


def dependency_calls(dependant) -> set:
    calls = {dependant.call}
    for child in dependant.dependencies:
        calls.update(dependency_calls(child))
    return calls


def declared_role_sets(dependant) -> set[frozenset[str]]:
    role_sets = set()
    for child in dependant.dependencies:
        call = child.call
        if getattr(call, "__name__", None) == "_role_checker":
            roles = inspect.getclosurevars(call).nonlocals["roles"]
            role_sets.add(frozenset(roles))
        role_sets.update(declared_role_sets(child))
    return role_sets
