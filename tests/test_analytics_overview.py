from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete

from backend.models.visitor import VisitorCoverage
from backend.services.analytics_coverage import FEATURES, record_coverage
from backend.services.analytics_visits import VisitFacts
from backend.services.visitor_events import beijing_day
from tests.test_analytics_duration import arrival, span
from tests.test_visitor_events import START, harness, payload


def cover(h, start, end, **later):
    with h.sessions() as db, db.begin():
        for source in ("main.pages", "visit.attribution", "foreground.time", "public.opens", "main.opens",
                       *("page."+name for name in FEATURES)):
            record_coverage(db, source, later.get(source, start), end, "confirmed-receipts")


def read(h, first, now):
    with h.sessions() as db:
        facts = VisitFacts(db, beijing_day(first), beijing_day(now), now)
        rows = facts.feature_rows()
        return facts.overview(), {r["feature"]: r for r in rows}


@pytest.mark.asyncio
async def test_union_and_zero_seconds_device_in_rank(harness):
    h = harness
    a,b,c,d,e = [uuid4() for _ in range(5)]
    base, now = START+timedelta(hours=1), START+timedelta(hours=3)
    cover(h, START, now)
    for visitor in (a,b,c):
        await arrival(h, base, visitor, "main/chat")
    await arrival(h, base, d, "main/index")
    await arrival(h, base, e, "public/feed")
    await h.send(payload(base, visitor=None))
    for visitor in (b,c):
        ref = await arrival(h, base+timedelta(minutes=1), visitor, kind="navigate")
        if visitor == b:
            await span(h, ref, base+timedelta(minutes=1), 10)
        await arrival(h, base+timedelta(minutes=2), visitor)
    overview, rows = read(h, START, now)
    assert [overview[k]["value"] for k in ("devices","business_devices","business_rate","unidentified_opens","public_opens")] == [4,3,.75,1,1]
    assert (rows["chat"]["rank"],rows["chat"]["rate"]["value"],rows["xingyu"]["rank"],rows["xingyu"]["rate"]["value"]) == (1,.75,2,.5)
    assert [rows["xingyu"][k]["value"] for k in ("devices","visits","frequency","average_seconds")] == [2,2,1,5]
    assert rows["xingyu"]["average_seconds"]["numerator"] == 10
    assert rows["diary"]["rate"]["value"] == 0


@pytest.mark.asyncio
async def test_period_distinct_100_20_32_and_row_specific_coverage(harness):
    h = harness
    now = START+timedelta(days=6,hours=15)
    cover(h, START, now, **{"page.diary": START+timedelta(days=5)})
    people = [uuid4() for _ in range(100)]
    for i, visitor in enumerate(people):
        at = START + timedelta(days=5 if i<10 else 0,hours=2)
        await arrival(h, at, visitor, "main/xingyu" if i<20 else "main/index")
        if i<2:
            await arrival(h, at+timedelta(minutes=3), visitor, "main/diary","navigate")
        if 10 <= i < 22:
            await arrival(h, at+timedelta(days=1), people[i-10], "main/xingyu")
    overview, rows = read(h, START, now)
    assert overview["devices"]["value"] == 100
    star = rows["xingyu"]
    assert [star[k]["value"] for k in ("devices","rate","visits","frequency")] == [20,.2,32,1.6]
    diary = rows["diary"]
    assert (diary["rate"]["value"], diary["rate"]["coverage"]["status"], diary["rank"]) == (.2,"partial",None)
    with h.sessions() as db, db.begin():
        db.execute(delete(VisitorCoverage).where(VisitorCoverage.source == "main.pages"))
    overview, rows = read(h, START, now)
    assert rows["xingyu"]["devices"]["value"] == 20
    assert rows["xingyu"]["rate"]["value"] is None and rows["xingyu"]["rank"] is None
    assert overview["devices"]["value"] is None
