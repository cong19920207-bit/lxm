import pytest
from sqlalchemy import func, select

from backend.models.daily_star import StarTaskAttempt
from backend.services.daily_star_public import generate_one
from backend.services.daily_star_publish import publish_task
from tests.daily_star_fixtures import (
    DAY,
    auth,
    clock,
    copy_for,
    good_sender,
    star_client,
    star_store,
)

pytestmark = pytest.mark.asyncio
BASE = "/api/daily-star"


async def test_public_today_identical_authorized_and_guest_in_shared_cache(star_client, star_store):
    sessions, cache = star_store
    item = await generate_one(sessions, DAY, "aries", send=good_sender, cache=cache, clock=clock)
    await publish_task(sessions, item["task_id"], clock=clock)
    observed = [
        (await star_client.get(BASE + "/today?sign=aries", headers=h)).json()["data"]
        for h in ({}, auth(21), auth(22))
    ]
    assert observed[0] == observed[1] == observed[2]
    assert observed[0]["content"] == copy_for(DAY, "aries")
    assert observed[0]["moon_phase"] == "亏凸月" and observed[0]["default_sign"] == "sagittarius"
    keys = [key for key in cache.values if key.startswith("daily_star:public:")]
    assert keys == ["daily_star:public:2026-11-29:aries:1"]
    assert (
        await star_client.get(BASE + "/today", headers={"Authorization": "Bearer invalid"})
    ).status_code == 401
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(StarTaskAttempt)) == 1


async def test_unavailable_then_short_reviewed_fallback(star_client, star_store):
    missing = (await star_client.get(BASE + "/today")).json()["data"]
    assert not missing["available"] and "content" not in missing and missing["sign"] == "sagittarius"

    async def invalid(*_):
        return {"choices": []}

    sessions, cache = star_store
    item = await generate_one(sessions, DAY, "sagittarius", send=invalid, cache=cache, clock=clock)
    await publish_task(sessions, item["task_id"], clock=clock)
    short = (await star_client.get(BASE + "/today")).json()["data"]
    assert short["source_label"] == "今日生活灵感" and short["content"] == {"text": "测试数据·休息片刻"}
    assert short["source"] == "fallback" and short["default_sign"] == "sagittarius"
