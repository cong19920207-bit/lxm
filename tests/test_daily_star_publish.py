from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from backend.models.admin_config import AdminConfig
from backend.models.admin_user import AdminUser
from backend.models.daily_star import (
    StarAudit,
    StarOperation,
    StarPublicDay,
    StarPublicVersion,
)
from backend.services import daily_star_admin as admin
from backend.services import daily_star_publish as pub
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_public import generate_one
from tests.daily_star_fixtures import DAY, clock, good_sender, star_store

pytestmark = pytest.mark.asyncio
SIGN = "aries"


async def bad_sender(*args):
    return {"choices": []}


async def candidate(store, *, send=good_sender, key="scheduled", at=clock, day=DAY):
    sessions, cache = store
    return await generate_one(sessions, day, SIGN, request_key=key, send=send, cache=cache, clock=at)


async def test_release_boundary_replacement_audit_and_replay(star_store):
    sessions, _ = star_store
    before = lambda: datetime(2026, 11, 28, 15, 59, tzinfo=timezone.utc)
    midnight = lambda: datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    first = await candidate(star_store, send=bad_sender, at=before)
    assert await pub.publish_task(sessions, first["task_id"], clock=before) == "scheduled"
    assert await pub.publish_task(sessions, first["task_id"], clock=midnight) == "published"
    second = await candidate(star_store, key="retry:1")
    assert await pub.publish_task(sessions, second["task_id"], clock=clock) == "replaced"
    assert await pub.publish_task(sessions, second["task_id"], clock=clock) == "active"
    third = await candidate(star_store, key="retry:2")
    assert await pub.publish_task(sessions, third["task_id"], clock=clock) == "unchanged"
    async with sessions() as db:
        row = await db.get(StarPublicDay, (DAY, SIGN))
        assert (row.active_version, row.auto_replaced, row.switched_at) == (
            2,
            True,
            clock().replace(tzinfo=None),
        )
        assert (await db.get(StarPublicVersion, (DAY, SIGN, 1))).state == "superseded"
        records = (await db.scalars(select(StarOperation).order_by(StarOperation.target_version))).all()
        assert [(r.action, r.source_version, r.target_version) for r in records] == [
            ("system.publish", None, "1"),
            ("system.fill", "1", "2"),
        ]
        assert await db.scalar(select(func.count()).select_from(StarAudit)) == 2


@pytest.mark.parametrize(
    "change,expected",
    [
        ("block", "closed"),
        ("withdraw", "closed"),
        ("revision", "stale"),
        ("invalid", "unavailable"),
        ("switch", "closed"),
        ("reopen", "stale"),
    ],
)
async def test_old_candidates_never_slide_past_controls(star_store, change, expected):
    sessions, _ = star_store
    first = await candidate(star_store)
    async with sessions.begin() as db:
        row = await db.get(StarPublicDay, (DAY, SIGN))
        config = await db.scalar(select(AdminConfig).where(AdminConfig.config_key == rt.SWITCH_KEY))
        if change == "block":
            row.blocked = True
        elif change == "withdraw":
            row.withdrawn = True
        elif change == "revision":
            row.revision += 1
        elif change == "invalid":
            (await db.get(StarPublicVersion, (DAY, SIGN, 1))).state = "draft"
        elif change == "switch":
            config.config_value = "{}"
        else:
            config.version += 2
    assert await pub.publish_task(sessions, first["task_id"], clock=clock) == expected
    async with sessions() as db:
        assert (await db.get(StarPublicDay, (DAY, SIGN))).active_version is None


async def test_expired_candidate_requires_historical_repair(star_store):
    sessions, _ = star_store
    first = await candidate(star_store)
    after = lambda: datetime(2026, 11, 29, 16, 1, tzinfo=timezone.utc)
    assert await pub.publish_task(sessions, first["task_id"], clock=after) == "expired"
    async with sessions.begin() as db:
        operator = AdminUser(username="tester", password_hash="test", role="ops_admin")
        db.add(operator)
        await db.flush()
        actor = admin.Actor.admin(operator)
    async with sessions() as db:
        with pytest.raises(admin.StarAdminError):
            await pub.repair_history(
                db,
                actor,
                DAY,
                SIGN,
                1,
                expected_revision=0,
                confirmed=False,
                reason="correction",
                operation_id=str(uuid4()),
                clock=after,
            )
    async with sessions() as db:
        op = await pub.repair_history(
            db,
            actor,
            DAY,
            SIGN,
            1,
            expected_revision=0,
            confirmed=True,
            reason="correction",
            operation_id=str(uuid4()),
            clock=after,
        )
    async with sessions() as db:
        assert (await db.get(StarOperation, op)).business_date == DAY
        assert await db.get(StarPublicDay, (DAY + timedelta(days=1), SIGN)) is None
