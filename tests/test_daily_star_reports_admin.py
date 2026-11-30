from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from backend.models.daily_star import (
    StarPublicDay,
    StarPublicVersion,
    StarTask,
    StarTaskAttempt,
)
from backend.models.daily_star_private import (
    StarActivityCount,
    StarPersonalMessage,
    StarWish,
    StarWishDayCount,
)
from backend.models.user import User
from backend.models.visitor import VisitorActivation, VisitorEvent
from backend.services import daily_star_pricing as pricing
from backend.services import daily_star_retention
from tests.daily_star_admin_fixtures import admin_client, star_store
from tests.daily_star_fixtures import DAY, clock

D = DAY - timedelta(days=7)


async def seed(db):
    start = datetime.combine(D, time(1))
    if not await db.get(VisitorActivation,1):
        db.add(VisitorActivation(id=1, enabled_at=start - timedelta(days=1)))
    for offset, members in ((0, ("21", "22", "23", "24", "guest")), (1, ("21", "22")), (7, ("22",))):
        for n, uid in enumerate(members):
            now = start + timedelta(days=offset)
            db.add(
                VisitorEvent(
                    event_id=str(uuid4()),
                    visitor_id=f"00000000-0000-4000-8000-{n:012d}",
                    day=now.date(),
                    kind=["navigate", "open", "return", "open", "open"][n],
                    entry="main/home" if uid == "24" else "main/xingyu",
                    occurred_at=now,
                    received_at=now,
                    identity=uid,
                    identity_source="request",
                )
            )
    for n in range(21,25):
        if not await db.get(User,n):db.add(User(id=n, username=f"source{n}", password_hash="fixture"))
    db.add(StarActivityCount(business_date=D, kind="draw", events=2, members=2))
    db.add(StarWishDayCount(business_date=D, event_type="create", event_count=10, participant_count=3))
    await db.flush()
    db.add_all(
        StarWish(user_id=21, request_id=str(uuid4()), body="私人哨兵", status="pending", archived=i == 8)
        for i in range(9)
    )
    for sign, kind, state in (
        ("leo", "formal", False),
        ("gemini", "fallback", False),
        ("taurus", "formal", True),
    ):
        db.add(
            StarPublicVersion(
                business_date=D,
                sign=sign,
                version=1,
                kind=kind,
                state="published",
                content={"text": "公开样例"},
            )
        )
        await db.flush()
        db.add(StarPublicDay(business_date=D, sign=sign, active_version=1, withdrawn=state))
    tasks = []
    for kind, status, trial in (
        ("personal", "success", False),
        ("personal", "failed", False),
        ("public", "success", True),
    ):
        t = StarTask(
            task_key=str(uuid4()),
            kind=kind,
            business_date=D,
            status=status,
            error_code="私人哨兵" if status == "failed" else None,
            versions={
                "model": {"model": "deepseek-flash", "prompt_version": "pub-1"},
                "trial": trial,
                "fallback": status == "failed",
            },
        )
        db.add(t)
        await db.flush()
        tasks.append(t.id)
        for i in range(2 if status == "success" and not trial else 1):
            db.add(
                StarTaskAttempt(
                    task_id=t.id,
                    attempt=i + 1,
                    status="success",
                    started_at=start,
                    finished_at=start,
                    elapsed_ms=15,
                    input_tokens=None if status == "failed" else 10,
                    output_tokens=5,
                )
            )
    db.add(
        StarPersonalMessage(
            user_id=21, business_date=D, status="generated", body="私人哨兵", attempt_id=tasks[0]
        )
    )
    return tasks


@pytest.mark.asyncio
async def test_cohort_usage_retention_coverage_current_vs_historical_and_privacy(admin_client):
    api, sessions, _ = admin_client
    async with sessions.begin() as db:
        tasks = await seed(db)

    async def summary():
        return (await api("GET", "/runs/summary?day=" + str(D))).json()["data"]

    result = await summary()
    for key, expected in {
        "visit": (3, 4),
        "participation": (2, 3),
        "return_d1": (2, 3),
        "return_d7": (1, 3),
        "guests": (1, 1),
    }.items():
        r = result[key]
        assert (r["numerator"], r["denominator"]) == expected
    from backend.services.daily_star_sky import SIGNS
    assert set(result["coverage"]["formal"]) == {"leo"}
    assert set(result["coverage"]["fallback"]) == {"gemini"}
    assert set(result["coverage"]["unavailable"]) == set(SIGNS) - {"leo","gemini"}
    assert "taurus" in result["coverage"]["unavailable"]
    assert result["personal"]["success_rate"]["rate"] == 0.5 and result["personal"]["fallback"] == 1
    assert (
        result["usage"]["personal"]["requests"] == 3 and result["usage"]["personal"]["input_tokens"] is None
    )
    assert result["usage"]["trial"]["requests"] == 1
    assert result["wishes"]["current"]["total"] == 9 and result["wishes"]["events"]["create"]["events"] == 10
    assert "私人哨兵" not in str(result)
    now = (await api("GET", "/runs/summary?day=" + str(DAY))).json()["data"]
    assert now["return_d1"]["rate"] is None
    old = (await api("GET", "/runs/summary?day=" + str(D - timedelta(days=60)))).json()["data"]
    assert old["visit"]["rate"] is None and old["visit"]["numerator"] is None
    async with sessions.begin() as db:
        await daily_star_retention.expire(db, clock)
    assert (await summary())["personal"] == result["personal"] and (await summary())["usage"] == result[
        "usage"
    ]
    async with sessions() as db:
        assert (await db.get(StarPersonalMessage, (21, D))).body is None
    for role in ("super_admin", "tech_ops", "observer", "ai_trainer", "ops_admin"):
        private = await api("POST", "/runs/inspect/personal/" + tasks[1], {"reason": "support"}, role)
        assert private.status_code == (200 if role in {"super_admin", "tech_ops"} else 403)
        assert "私人哨兵" not in private.text
    audit = (await api("GET", "/runs/audit?action=private.inspect", role="observer")).json()["data"]["items"]
    assert len(audit) == 2 and all("target_id" not in row for row in audit)
    assert (await api("GET", "/runs/audit?action=private.inspect", role="ops_admin")).json()["data"][
        "items"
    ] == []


def test_supported_price_requires_actual_cache_usage_and_actual_model():
    usage = {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "prompt_cache_hit_tokens": 20,
        "prompt_cache_miss_tokens": 80,
    }
    at = datetime(2026, 11, 29, 2, tzinfo=timezone.utc)
    value = pricing.estimate("deepseek-flash", usage, at)
    assert value["currency"] == "CNY" and value["amount"] == "0.0002804"
    assert pricing.estimate("unknown", usage, at) is None
    assert pricing.estimate("deepseek-flash", {"completion_tokens": 50}, at) is None
