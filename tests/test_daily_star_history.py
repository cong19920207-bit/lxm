from datetime import timedelta

import pytest

from backend.models.daily_star import StarPublicDay, StarPublicVersion
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_schedule
from backend.services.daily_star_public import generate_one
from backend.services.daily_star_publish import publish_task
from backend.services.daily_star_sky import SIGNS
from tests.daily_star_fixtures import (
    DAY,
    auth,
    clock,
    copy_for,
    good_sender,
    star_client,
    star_store,
)
from tests.test_daily_star_schedule import local

pytestmark = pytest.mark.asyncio
BASE = "/api/daily-star"


async def test_window_and_unavailable(star_client, star_store):
    sessions, _ = star_store
    async with sessions.begin() as db:
        for i in range(31):
            day = DAY - timedelta(days=i)
            db.add(
                StarPublicVersion(
                    business_date=day,
                    sign="aries",
                    version=1,
                    kind="formal",
                    state="published",
                    content=copy_for(day, "aries"),
                )
            )
            await db.flush()
            db.add(StarPublicDay(business_date=day, sign="aries", active_version=1, withdrawn=(i == 1)))

    async def listing():
        return (await star_client.get(BASE + "/history?sign=aries&page_size=50")).json()["data"]

    full = await listing()
    assert full["total"] == 30 and [r["date"] for r in full["list"]] == [
        str(DAY - timedelta(days=i)) for i in range(30)
    ]
    assert full["list"][1]["available"] is False and "summary" not in full["list"][1]
    async with sessions.begin() as db:
        await db.delete(await db.get(StarPublicDay, (DAY - timedelta(days=5), "aries")))
    assert (await listing())["total"] == 29
    outside = await star_client.get(BASE + f"/history/{DAY - timedelta(days=30)}?sign=aries")
    assert outside.json()["data"]["available"] is False


async def test_cached_history_replacement_withdrawal_for_all_identities(star_client, star_store):
    sessions, cache = star_store

    async def bad(*_):
        return {"choices": []}

    resource = BASE + f"/history/{DAY}?sign=aries"
    for idx, sender in enumerate((bad, good_sender), 1):
        item = await generate_one(
            sessions, DAY, "aries", send=sender, request_key=str(idx), cache=cache, clock=clock
        )
        await publish_task(sessions, item["task_id"], clock=clock)
        payloads = [
            (await star_client.get(resource, headers=h)).json()["data"] for h in ({}, auth(21), auth(22))
        ]
        assert payloads[0] == payloads[1] == payloads[2] and payloads[0]["version"] == idx
    assert payloads[0]["content"]["greeting"] == copy_for(DAY, "aries")["greeting"]
    async with sessions.begin() as db:
        (await db.get(StarPublicDay, (DAY, "aries"))).withdrawn = True
    assert "content" not in (await star_client.get(resource)).json()["data"]


async def test_milestone_night_to_midnight_to_twelve_today_and_history(star_client, star_store):
    sessions, cache = star_store
    for at in (local(DAY - timedelta(days=1), 22, 0), local(DAY, 0, 0)):
        await daily_star_schedule.tick(sessions, clock=at, cache=cache, send=good_sender)
    for sign in SIGNS:
        today = (await star_client.get(BASE + "/today", params={"sign": sign})).json()["data"]
        detail = (await star_client.get(BASE + f"/history/{DAY}", params={"sign": sign})).json()["data"]
        items = (await star_client.get(BASE + "/history", params={"sign": sign})).json()["data"]["list"]
        assert today["available"] and today["content"] == detail["content"] == copy_for(DAY, sign)
        assert (
            items[0]["id"] == f"{DAY}:{sign}" and items[0]["version"] == today["version"] == detail["version"]
        )
