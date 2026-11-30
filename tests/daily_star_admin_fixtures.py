import json
from uuid import uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.routers.admin import daily_star as api
from tests.daily_star_admin_http import make_app, seed_roles
from tests.daily_star_fixtures import good_sender, star_store

BASE = "/api/admin/daily-star"


def action(expected=None, target=None, **extra):
    return {
        "operation_id": str(uuid4()),
        "expected": expected,
        "target": target,
        "reason": "content_review",
        "confirmed": True,
        **extra,
    }


@pytest_asyncio.fixture
async def admin_client(star_store, monkeypatch):
    monkeypatch.setenv("ADMIN_JWT_SECRET", "synthetic-browser-role-test-only")
    sessions, cache = star_store
    tokens = await seed_roles(sessions)
    app = make_app(sessions, cache)
    app.dependency_overrides[api.star_sender] = lambda: sample_sender
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://star.test") as client:

        async def call(method, path, body=None, role="ops_admin"):
            return await client.request(
                method, BASE + path, headers={"Authorization": "Bearer " + tokens[role]}, json=body
            )

        yield call, sessions, cache


async def sample_sender(spec, messages, attempt):
    sample = json.loads(messages[-1]["content"])
    if "topic" not in sample:
        return await good_sender(spec, messages, attempt)
    return {
        "model": spec.model,
        "choices": [{"message": {"content": json.dumps({"greeting": "为画画留一点时间吧。"})}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 6},
    }
