"""The generated third-party contract must describe every operation without changing its JSON."""
from collections import Counter
import json
import re

import pytest
from httpx import ASGITransport, AsyncClient

from backend.database import get_db
from backend.main import app
from scripts.export_openapi_v1 import export_v1


def test_open_responses_are_typed_and_authenticated():
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    operations = set()
    counts = Counter()
    for route, verbs in spec["paths"].items():
        if not route.startswith("/api/open/v1/"):
            continue
        for method, op in verbs.items():
            assert op["operationId"] not in operations
            operations.add(op["operationId"])
            counts[route.split("/")[4]] += 1
            assert op["security"] == [{"HTTPBearer": []}]
            responses = op["responses"]
            assert {"401", "503"} <= responses.keys(), (route, method)
            content = responses["200"]["content"]
            if route.endswith("/feed/events"):
                assert set(content) == {"text/event-stream"}
                continue
            if "/daily-star/assets/" in route:
                assert set(content) == {"image/webp"}
                continue
            ref = content["application/json"]["schema"]["$ref"]
            fields = schemas[ref.rsplit("/", 1)[1]]["properties"]
            assert {"code", "message", "data"} <= fields.keys(), route
            data = fields["data"]
            assert {"anyOf", "$ref", "type"}.intersection(data), route
            if data.get("type") == "null":
                assert method == "post" and route.endswith("/read")
    assert counts == {
        "chat": 7, "agent": 3, "pet": 10, "diary": 2, "feed": 12, "bgm": 1, "memory": 1, "daily-star": 17,
        "relationship": 4, "voice": 6,
    }


def test_export_contains_only_external_operations_and_resolvable_models():
    exported = export_v1()
    assert set(exported["paths"]) == {
        p for p in app.openapi()["paths"] if p.startswith("/api/open/v1/")
    }
    assert not any("/cleanup" in path for path in exported["paths"])
    assert all(
        op["summary"] and op["summary"] != "Successful Response"
        for verbs in exported["paths"].values() for op in verbs.values()
    )
    encoded = json.dumps(exported)
    assert set(re.findall(r'#/components/schemas/([^"]+)', encoded)) == set(exported["components"]["schemas"])
    assert "AdminUser" not in encoded and "StarAccountFence" not in encoded


def test_voice_cursor_round_trips_as_a_string_in_generated_clients():
    exported = export_v1()
    operation = exported["paths"]["/api/open/v1/voice/calls"]["get"]
    cursor = next(p for p in operation["parameters"] if p["name"] == "cursor")
    assert cursor["in"] == "query" and cursor["required"] is False
    next_cursor = exported["components"]["schemas"]["CallPage"]["properties"]["next_cursor"]
    for schema in (cursor["schema"], next_cursor):
        assert {item["type"] for item in schema["anyOf"]} == {"string", "null"}


@pytest.mark.asyncio
async def test_every_external_operation_rejects_missing_key_before_business_logic(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as client:
        for path, methods in export_v1()["paths"].items():
            url = path.replace("{operation}", "send").replace("{request_id}", "b64.").replace("{source}", "assistant")
            url = re.sub(r"{\w+}", "1", url)
            for method in methods:
                response = await client.request(method, url)
                assert response.status_code == 401, (method, path)
                assert response.json() == {"detail": "未提供 API Key"}
