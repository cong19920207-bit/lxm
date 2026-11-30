from datetime import timedelta
import os
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from backend.models.visitor import VisitorDevice, VisitorEvent
from backend.models.user import User
from backend.services import visitor_cohorts
from backend.services.analytics_coverage import record_coverage
from backend.services.visitor_events import beijing_day
from backend.services.visitor_reports import clean
from tests.test_analytics_duration import arrival
from tests.test_visitor_events import START, harness, payload


@pytest.mark.asyncio
async def test_cohort_after_raw_expiry_and_public_first_recreated_lifetime(harness):
    h = harness
    a,b = uuid4(), uuid4()
    d0 = beijing_day(START)
    base = START+timedelta(hours=1)
    with h.sessions() as db, db.begin():
        for source in ("main.cohorts","main.returns","main.pages"):
            record_coverage(db, source, START, START+timedelta(days=142), "controlled-lifetimes")
    for visitor in (a,b):
        await arrival(h, base, visitor)
    for n in (1,7,14,30):
        await arrival(h, base+timedelta(days=n), a)
    await arrival(h, base+timedelta(days=1), b, "public/feed")
    with h.sessions() as db, db.begin():
        def report(at):
            return visitor_cohorts.retention(db, d0, d0, at)[0]
        assert report(START+timedelta(days=29,hours=23))["rates"]["d30"]["status"] == "not_due"
        assert report(base+timedelta(days=30,hours=1))["rates"]["d30"]["status"] == "observing"
        now = base+timedelta(days=31)
        clean(db, now)
        assert not db.scalar(select(VisitorEvent.event_id).where(VisitorEvent.day == d0))
        for _ in range(2):
            for device in db.scalars(select(VisitorDevice)):
                visitor_cohorts.reconcile_device(db, device, now)
            assert all(row == {"status":"complete","numerator":1,"denominator":2,"value":.5}
                       for row in report(now)["rates"].values())
    # The idle period is measured from the last activity, including the public gate.
    await arrival(h, base+timedelta(days=130), a, "public/feed")
    await arrival(h, base+timedelta(days=131), a, "main/index")
    with h.sessions() as db:
        now = base+timedelta(days=132)
        cohorts = visitor_cohorts.retention(db, d0+timedelta(days=130), d0+timedelta(days=131), now)
        assert [r["firsts"] for r in cohorts] == [0,1]
        assert visitor_cohorts.retention(db, d0, d0, now)[0]["rates"]["d30"]["value"] == .5


@pytest.mark.asyncio
async def test_legacy_birth_unknown_and_late_first_main_reassigns_counts(harness):
    h = harness
    d0 = beijing_day(START)
    x,y = uuid4(), uuid4()
    with h.sessions() as db, db.begin():
        for name in ("main.cohorts","main.returns"):
            record_coverage(db, name, START, START+timedelta(days=10), "confirmed")
    await h.send(payload(START, visitor=y, entry="public/feed"))
    with h.sessions() as db, db.begin():
        legacy = db.get(VisitorDevice, str(y))
        legacy.cohort_origin_known = False
        legacy.first_at = START-timedelta(days=60)
    await arrival(h, START+timedelta(days=4), y, "main/login")
    await arrival(h, START+timedelta(days=1), x)
    # Both timestamps are inside the collection window. Replaying data is idempotent.
    await arrival(h, START+timedelta(hours=23,minutes=59), x)
    with h.sessions() as db, db.begin():
        now = START+timedelta(days=8)
        for _ in range(2):
            for item in db.scalars(select(VisitorDevice)):
                visitor_cohorts.reconcile_device(db,item,now)
            rows = visitor_cohorts.retention(db,d0,d0+timedelta(days=4),now)
            assert rows[0]["rates"]["d1"]["value"] == 1
            assert rows[1]["firsts"] == 0
            assert rows[4]["firsts"] is None and rows[4]["uncertain"] == 1
            assert rows[4]["rates"]["d1"]["status"] == "uncollected"


@pytest.mark.asyncio
@pytest.mark.skipif(not os.environ.get("VISITOR_TEST_MYSQL_PORT"), reason="original account report uses MySQL DATE cast")
async def test_account_registration_and_login_retention_still_uses_accounts(harness):
    from backend.services.stats_service import stats_service
    h = harness
    target = START.replace(year=2024) + timedelta(days=31)
    with h.sessions() as db, db.begin():
        for uid, diff, login in [(31, 1, True), (32, 1, False), (33, 7, True), (34, 30, False)]:
            db.add(User(id=uid, username="cohort"+str(uid), password_hash="fixture",
                        created_at=target-timedelta(days=diff), last_login_at=target if login else None))
    async with AsyncSession(AsyncEngine(h.query_engine)) as db:
        assert await stats_service._get_retention_data(target.date(), db) == {
            "next_day_retention": 50.0, "day7_retention": 100.0, "day30_retention": 0.0}
