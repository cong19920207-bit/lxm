from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from backend.models.daily_star_private import (
    StarWish,
    StarWishDayActor,
    StarWishDayCount,
    StarWishRateEvent,
    StarWishReceipt,
)
from backend.services import daily_star_wish_counts as counts
from backend.services import daily_star_wishes as wishes
from tests.daily_star_fixtures import DAY, clock, star_client, star_store
from tests.test_daily_star_wishes import act, add

pytestmark = pytest.mark.asyncio


async def test_success_counts_and_people(star_store, star_client):
    sessions, _ = star_store
    rid = str(uuid4())
    first = (await add(star_client, request_id=rid))["data"]["wish"]
    assert (await add(star_client, request_id=rid))["data"]["wish"]["id"] == first["id"]
    mine = [first] + [(await add(star_client))["data"]["wish"] for _ in range(9)]
    async with sessions() as db:
        row = await db.get(StarWishDayCount, (DAY, "create"))
        assert (row.event_count, row.participant_count) == (10, 1)
    other = (await add(star_client, 22))["data"]["wish"]
    first = (await act(star_client, first, "realize"))["data"]["wish"]
    for uid, row in ((21, first), (21, mine[1]), (22, other)):
        last = (await act(star_client, row, "archive", uid))["data"]["wish"]
        if row == first:
            first = last
    assert (await act(star_client, first, "archive"))["code"] != 0
    async with sessions.begin() as db:
        receipt = await db.scalar(select(StarWishReceipt).where(StarWishReceipt.action == "archive").limit(1))
        await counts.count_receipt(db, receipt)
        total = await db.get(StarWishDayCount, (DAY, "archive"))
        assert (total.event_count, total.participant_count) == (3, 2)
    async with sessions() as db:
        tomorrow = lambda: clock() + timedelta(days=1)

        def params(action, row):
            return wishes.Change(
                account_id=21,
                generation=0,
                request_id=uuid4(),
                action=action,
                version=row["version"],
                confirmed=True,
            )

        restored = (await wishes.change(db, 21, first["id"], params("restore", first), tomorrow))["wish"]
        assert restored["status"] == "realized"
        await wishes.change(db, 21, restored["id"], params("delete", restored), tomorrow)
    async with sessions.begin() as db:
        assert await db.get(StarWishDayCount, (DAY + timedelta(days=1), "realize")) is None
        await db.execute(delete(StarWish).where(StarWish.user_id == 21))
        await counts.expire_actor_days(db, DAY + timedelta(days=1))
        assert {(r.business_date,r.event_type,r.user_id) for r in await db.scalars(select(StarWishDayActor))} == {
            (DAY+timedelta(days=1), "restore", 21), (DAY+timedelta(days=1), "delete", 21)}
        assert (await db.get(StarWishDayCount, (DAY, "create"))).event_count == 11
        assert set(StarWishDayCount.__table__.columns.keys()) == {
            "business_date",
            "event_type",
            "event_count",
            "participant_count",
        }


async def test_aggregate_rolls_back_with_wish(star_client, star_store, monkeypatch):
    sessions, _ = star_store
    original = wishes.count_receipt

    async def fail(db, receipt):
        await original(db, receipt)
        raise RuntimeError("fixture-rollback")

    monkeypatch.setattr(wishes, "count_receipt", fail)
    with pytest.raises(RuntimeError):
        await add(star_client)
    async with sessions() as db:
        assert await db.scalar(select(StarWishRateEvent)) is None
        assert (
            list(await db.scalars(select(StarWishDayCount))) == list(await db.scalars(select(StarWish))) == []
        )
