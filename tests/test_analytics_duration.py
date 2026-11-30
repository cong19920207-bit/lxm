from datetime import timedelta
from uuid import uuid4

import pytest

from backend.services.analytics_coverage import record_coverage
from backend.services.analytics_visits import VisitFacts
from backend.services.visitor_events import beijing_day
from tests.test_visitor_events import START, harness, payload


async def arrival(h, at, visitor, entry="main/xingyu", kind="open"):
    opened = payload(at, entry=entry, visitor=visitor, kind=kind)
    await h.send(opened)
    seen = payload(at, entry=entry, visitor=visitor, kind="observe", action="page_seen")
    await h.send(seen)
    return seen


async def span(h, seen, at, seconds):
    item = payload(at + timedelta(seconds=seconds), visitor=seen["visitor_id"], entry=seen["entry"],
                   kind="observe", action="foreground", parent_event_id=seen["event_id"], interval_start=at.isoformat()+"Z")
    await h.send(item)
    return item


def coverage(h, start, end):
    with h.sessions() as db, db.begin():
        for source in ("foreground.time", "main.pages", "page.xingyu", "page.chat"):
            record_coverage(db, source, start, end, "controlled-browser")


@pytest.mark.asyncio
async def test_confirmed_reading_gap_overlap_retry_midnight_and_missing_tail(harness):
    h = harness
    a, b = uuid4(), uuid4()
    base = START + timedelta(hours=1)
    coverage(h, START, START+timedelta(days=2))
    first = await arrival(h, base, a)
    first_span = await span(h, first, base, 10)
    await h.send(first_span)
    await span(h, first, base+timedelta(seconds=3), 5)
    await span(h, first, base+timedelta(seconds=18), 4)
    other = await arrival(h, base, b)
    await span(h, other, base, 6)
    now = START + timedelta(hours=3)
    with h.sessions() as db:
        for visitor, expected in [(str(a), 14), (str(b), 6), (None, 20)]:
            data = VisitFacts(db, beijing_day(START), beijing_day(START), now, visitor).duration()
            assert data["all"]["total"]["value"] == data["pages"]["xingyu"]["total"]["value"] == expected
            assert data["pages"]["xingyu"]["average"]["value"] == (expected if visitor else 10)
    midnight = START + timedelta(days=1)
    last = await arrival(h, midnight-timedelta(seconds=4), a)
    await span(h, last, midnight-timedelta(seconds=4), 10)
    chat = await arrival(h, midnight+timedelta(seconds=6), a, "main/chat", "navigate")
    await span(h, chat, midnight+timedelta(seconds=6), 3)
    with h.sessions() as db:
        now = midnight+timedelta(hours=2)
        def day_totals(day):
            return VisitFacts(db, day, day, now).duration()
        assert day_totals(beijing_day(START))["all"]["total"]["value"] == 24
        d = day_totals(beijing_day(midnight))
        assert (d["pages"]["xingyu"]["total"]["value"], d["pages"]["chat"]["total"]["value"],
                d["all"]["total"]["value"]) == (6, 3, 9)
        assert day_totals(beijing_day(START)-timedelta(days=1))["all"]["total"]["value"] is None


@pytest.mark.asyncio
async def test_zero_seconds_devices_scope_and_reassignment(harness):
    h = harness
    a, b, c, d, e = [uuid4() for _ in range(5)]
    base = START + timedelta(hours=1)
    coverage(h, START, START+timedelta(days=1))
    for visitor in (a, b, c):
        await arrival(h, base, visitor, "main/chat")
    await arrival(h, base, d, "main/index")
    await arrival(h, base, e, "public/feed")
    await arrival(h, base, c)
    first = await arrival(h, base, b)
    await span(h, first, base, 4)
    last = await arrival(h, base+timedelta(minutes=40), b)
    await span(h, last, base+timedelta(minutes=40), 6)
    late = payload(base+timedelta(minutes=20), visitor=b, entry="main/xingyu")
    for count in (2, 1, 1):
        if count == 1:
            await h.send(late, at=base+timedelta(minutes=42))
        with h.sessions() as db:
            facts = VisitFacts(db, beijing_day(base), beijing_day(base), base+timedelta(hours=2))
            assert len({visit for _, _, visit, _, _ in facts.intervals()}) == count
            data = facts.duration()
            assert (data["pages"]["xingyu"]["average"]["value"], data["all"]["average"]["value"]) == (5, 2.5)
            for visitor, expected in [(b, 10), (c, 0)]:
                local = VisitFacts(db, beijing_day(base), beijing_day(base), base+timedelta(hours=2), str(visitor))
                assert local.duration()["all"]["total"]["value"] == expected
