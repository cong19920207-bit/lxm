import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from backend.models.admin_config import AdminConfig
from backend.models.daily_star import (
    StarPublicDay,
    StarPublicVersion,
    StarSkySnapshot,
    StarTask,
    StarTaskAttempt,
)
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_schedule as schedule
from backend.services.daily_star_public import generate_one
from backend.services.daily_star_sky import SIGNS
from tests.daily_star_fixtures import DAY, good_sender, star_store

pytestmark = pytest.mark.asyncio


def local(day, hour, minute):
    return lambda: datetime.combine(day, datetime.min.time(), rt.SHANGHAI).replace(hour=hour, minute=minute)


async def set_config(sessions, key, value):
    async with sessions.begin() as db:
        row = await db.scalar(select(AdminConfig).where(AdminConfig.config_key == key))
        row.config_value = json.dumps(value)
        row.version += 1


async def count(db, cls):
    return await db.scalar(select(func.count()).select_from(cls))


async def test_restart_resume_day_key_and_publish(star_store):
    sessions, cache = star_store
    prev = DAY - timedelta(days=1)
    before = local(prev, 22, 0)

    async def fire(at):
        await schedule.tick(sessions, clock=at, cache=cache, send=good_sender)

    # 首两个星座已落库，进程退出，重启后重放相同业务日。
    for sign in SIGNS[:2]:
        await generate_one(sessions, DAY, sign, clock=before, cache=cache, send=good_sender)
    await fire(before)
    await fire(local(prev, 22, 1))
    async with sessions() as db:
        assert await count(db, StarTaskAttempt) == await count(db, StarPublicVersion) == 12
        assert await count(db, StarTask) == 13
        snapshot = await db.scalar(select(StarSkySnapshot))
        assert snapshot.reference_utc == datetime(2026, 11, 29, 4)
        assert set(await db.scalars(select(StarPublicDay.active_version))) == {None}
    await fire(local(DAY, 0, 0))
    await fire(local(DAY, 0, 1))
    async with sessions() as db:
        assert list(await db.scalars(select(StarPublicDay.active_version))) == [1] * 12
        assert await count(db, StarTaskAttempt) == 12


async def test_initial_off_and_reschedule(star_store):
    sessions, cache = star_store
    await set_config(sessions, rt.SWITCH_KEY, {})
    await schedule.tick(sessions, clock=local(DAY, 22, 0), cache=cache, send=good_sender)
    async with sessions() as db:
        assert (
            await count(db, StarTask)
            == await count(db, StarTaskAttempt)
            == await count(db, StarPublicDay)
            == 0
        )
    await set_config(sessions, rt.SWITCH_KEY, {"enabled": True, "zodiac": True})
    await set_config(sessions, rt.SCHEDULE_KEY, {"pregenerate_at": "21:30"})
    async with sessions() as db:
        params = await rt.read_schedule(db)
        assert schedule.next_run(params, local(DAY, 21, 29)) == local(DAY, 21, 30)()
        assert schedule.next_run(params, local(DAY, 21, 30)) == local(DAY + timedelta(days=1), 21, 30)()
    await schedule.tick(sessions, clock=local(DAY, 21, 29), cache=cache, send=good_sender)
    async with sessions() as db:
        assert await count(db, StarTask) == 0
    await schedule.tick(sessions, clock=local(DAY, 21, 30), cache=cache, send=good_sender)
    await set_config(sessions, rt.SCHEDULE_KEY, {"pregenerate_at": "22:00"})
    await schedule.tick(sessions, clock=local(DAY, 22, 0), cache=cache, send=good_sender)
    async with sessions() as db:
        assert await count(db, StarTaskAttempt) == 12
        batch = await db.scalar(select(StarTask).where(StarTask.kind == "public.schedule"))
        assert (batch.business_date, batch.versions["pregenerate_at"]) == (DAY + timedelta(days=1), "21:30")
