from datetime import timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from backend.models.visitor import VisitorActivation, VisitorCoverage, VisitorEvent, VisitorStarAction
from backend.models.daily_star_private import StarActivityCount, StarWish, StarWishDayActor, StarWishDayCount, StarWishReceipt
from backend.services import analytics_star, daily_star_cleanup, daily_star_wishes as wishes
from backend.services.analytics_coverage import SOURCES, WISH_ACTIONS, midnight, record_coverage
from backend.services.analytics_star_facts import gate,success
from backend.services.daily_star_wish_counts import expire_actor_days
from tests.daily_star_fixtures import DAY, clock, star_store, star_client
from tests.test_daily_star_wishes import act,add

pytestmark=pytest.mark.asyncio
base=midnight(DAY)


async def coverage(db,start,end,exclude=()):
    if not await db.get(VisitorActivation,1):
        db.add(VisitorActivation(id=1,enabled_at=start));await db.flush()
    for k in SOURCES.difference(exclude):
        await db.run_sync(record_coverage,k,start,end,"isolated-source")


def seen(db,day,minute,uid,device=None,action="page_seen"):
    at=base+timedelta(days=day,minutes=minute)
    db.add(VisitorEvent(event_id=str(uuid4()),visitor_id=str(UUID(int=device)) if device else None,
                        day=DAY+timedelta(days=day),entry="main/xingyu",kind="observe",action=action,occurred_at=at,
                        received_at=at,identity=str(uid),identity_source="request",network=None,
                        visit_id=str(uuid4()) if device else None,delayed=False))


async def report(db,a,b,now):
    await db.flush()
    return await db.run_sync(analytics_star.summary,DAY+timedelta(days=a),DAY+timedelta(days=b),base+timedelta(days=now))


async def test_draw_open_intersection_and_weighted_account_days(star_store):
    sessions,_=star_store
    async with sessions.begin() as db:
        await coverage(db,base,base+timedelta(days=3))
        await gate(db,"deck",True,base);await gate(db,"switch",True,base)
        await gate(db,"switch",False,base+timedelta(hours=12))
        await gate(db,"switch",True,base+timedelta(days=1,hours=1))
        await gate(db,"switch",False,base+timedelta(days=1,hours=2))
        for uid in range(1,61):seen(db,0,10,uid,uid)
        for uid in range(60,101):seen(db,0,720,uid,uid)
        for uid in range(1,13):success(db,uid,"draw",base+timedelta(minutes=11))
        seen(db,1,60,1,None);seen(db,1,119,2,201);seen(db,1,120,3,202)
        seen(db,1,80,"guest",None)
        for uid in (1,3):success(db,uid,"draw",base+timedelta(days=1,minutes=81))
        for n,total in ((0,12),(1,2)):
            db.add(StarActivityCount(business_date=DAY+timedelta(days=n),kind="draw",events=total,members=total))
        def operands(data):return tuple(data["draw_rate"][k] for k in ("numerator","denominator"))
        assert operands(await report(db,0,0,2.5))==(12,60)
        second=await report(db,1,1,2.5)
        assert operands(second)==(1,2) and second["steps"]["first_draw"]["value"]==2
        assert operands(await report(db,0,1,2.5))==(13,62)
        assert (await report(db,2,2,2.5))["draw_rate"]["paused"]
        await gate(db,"switch",True,base+timedelta(days=2,hours=1))
        empty=(await report(db,2,2,2.5))["draw_rate"]
        assert empty["denominator"]==0 and empty["value"] is None and not empty["paused"]
        seen(db,2,61,1,None)
        assert (await report(db,2,2,2.5))["draw_rate"]["value"]==0
        await db.execute(delete(VisitorCoverage).where(VisitorCoverage.source=="star.draw_members"))
        old=await report(db,1,1,2.5)
        assert old["draw_rate"]["value"] is None and old["draw_rate"]["coverage"]["status"]=="uncollected"
        assert old["steps"]["first_draw"]["value"]==2


async def test_missing_gate_and_returns_by_start_day(star_store):
    sessions,_=star_store
    async with sessions.begin() as db:
        await coverage(db,base,base+timedelta(days=9))
        await gate(db,"switch",False,base+timedelta(hours=1))
        state=(await report(db,0,0,8))["draw_rate"]
        assert state["coverage"]["status"]=="partial" and not state["paused"]
        for day,uid,device in [(0,21,201),(1,21,202),(1,21,202),(7,21,201)]:seen(db,day,30,uid,device)
        def groups(result):return {row["group"]:row for row in result["returns"]}
        result=groups(await report(db,0,0,8))
        for who,expect in (("device",[0,1]),("account",[1,1])):
            assert [(result[who][k]["numerator"],result[who][k]["denominator"]) for k in ("d1","d7")]==[(x,1) for x in expect]
        seen(db,3,1,21,None);seen(db,4,1,21,None);seen(db,3,2,"unknown",None)
        result=groups(await report(db,3,3,8))
        assert result["device"]["d1"]["denominator"]==0 and result["account"]["d1"]["value"]==1
        seen(db,5,1,"guest",303);seen(db,6,1,22,303)
        result=groups(await report(db,5,5,8))
        assert result["device"]["d1"]["value"]==1 and result["account"]["d1"]["value"] is None
        await db.execute(delete(VisitorCoverage).where(VisitorCoverage.source=="star.device_pages"))
        assert groups(await report(db,0,0,8))["device"]["d1"]["status"]=="uncollected"


async def test_eight_actions_replay_private_cleanup_and_period_members(star_store,star_client):
    sessions,_=star_store
    async with sessions.begin() as db:await coverage(db,base-timedelta(days=29),base+timedelta(days=5))
    a=(await add(star_client))["data"]["wish"]
    for action,extra in [("edit",{"body":"test edit","category":a["category"]}),("realize",{}),
                         ("reflect",{"reflection":"private fixture"}),("undo",{"confirmed":True}),
                         ("archive",{}),("restore",{}),("delete",{"confirmed":True})]:
        response=await act(star_client,a,action,**extra)
        assert response["code"]==0,response
        a=response["data"].get("wish",a)
    async with sessions() as db:
        result=await report(db,0,0,.9)
        assert {k:(r["count"]["value"],r["accounts"]["value"]) for k,r in result["wishes"].items()}=={k:(1,1) for k in WISH_ACTIONS}
        assert "private fixture" not in str(result)


async def test_wish_cross_generation_members_and_partial_history(star_store,star_client):
    sessions,_=star_store
    async with sessions.begin() as db:await coverage(db,base-timedelta(days=29),base+timedelta(days=5))
    def time(n):return lambda:clock()+timedelta(days=n)
    async def create(uid,gen,n):
        body=wishes.Create(account_id=uid,generation=gen,request_id=uuid4(),body="private fixture",category="其他")
        async with sessions() as db:
            await wishes.create(db,uid,body,time(n));await wishes.create(db,uid,body,time(n))
    await create(21,0,0)
    await daily_star_cleanup.clear_account(sessions,21,daily_star_cleanup.Clear(account_id=21,generation=0,operation_id=uuid4(),confirmed=True),time(1))
    await create(21,1,2);await create(22,0,2)
    async with sessions.begin() as db:
        await expire_actor_days(db,DAY+timedelta(days=3))
        assert not list(await db.scalars(select(StarWishDayActor)))
        assert not list(await db.scalars(select(StarWishReceipt).where(StarWishReceipt.user_id==21,StarWishReceipt.generation==0)))
        assert len(list(await db.scalars(select(StarWish))))==2
        for start in (-4,-27):
            r=(await report(db,start,2,3))["wishes"]["create"]
            assert (r["accounts"]["value"],r["count"]["value"])==(2,3)
        await db.execute(delete(VisitorCoverage).where(VisitorCoverage.source=="wish.create.members"))
        await db.run_sync(record_coverage,"wish.create.members",base+timedelta(days=1),base+timedelta(days=3),"only-late-members")
        r=(await report(db,-27,2,3))["wishes"]["create"]
        assert r["accounts"]["coverage"]["status"]=="partial" and r["count"]["value"]==3


async def test_five_creates_two_realizes_one_actor_over_three_days(star_store,star_client):
    sessions,_=star_store
    async with sessions.begin() as db:await coverage(db,base-timedelta(days=5),base+timedelta(days=4))
    for i in range(5):
        c=lambda i=i:clock()+timedelta(days=i//2,minutes=i)
        b=wishes.Create(account_id=21,generation=0,request_id=uuid4(),body="fixture")
        async with sessions() as db:
            w=(await wishes.create(db,21,b,c))["wish"]
            assert (await wishes.create(db,21,b,c))["wish"]["id"]==w["id"]
            if i in (0,2):
                await wishes.change(db,21,w["id"],wishes.Change(account_id=21,generation=0,request_id=uuid4(),
                                      version=w["version"],action="realize"),c)
    async with sessions() as db:
        r=(await report(db,-4,2,3))["wishes"]
        assert [(r[k]["accounts"]["value"],r[k]["count"]["value"]) for k in ("create","realize")]==[(1,5),(1,2)]


async def test_legacy_receipt_reconciliation_recovers_only_proven_members(star_store, star_client):
    from sqlalchemy import func
    from scripts.reconcile_analytics_star import reconcile
    sessions, _ = star_store
    created = await add(star_client)
    assert created["code"] == 0
    async with sessions.begin() as db:
        db.add(VisitorActivation(id=1, enabled_at=base))
        # Represent a pre-V1 source: only the legacy atomic counters and receipts exist.
        await db.execute(delete(VisitorStarAction))
        db.add(StarWishDayCount(business_date=DAY, event_type="edit", event_count=3, participant_count=2))
    end = base+timedelta(days=1)
    with pytest.raises(RuntimeError):
        async with sessions.begin() as db:
            await db.run_sync(reconcile, base, end, "history-check", as_of=end+timedelta(days=1))
            raise RuntimeError("simulated interruption")
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(VisitorCoverage)) == 0
    for _ in range(2):
        async with sessions.begin() as db:
            await db.run_sync(reconcile, base, end, "history-check", as_of=end+timedelta(days=1))
            assert await db.scalar(select(func.count()).select_from(VisitorStarAction)) == 1
            data = (await report(db,0,0,2))["wishes"]
            assert (data["create"]["count"]["value"],data["create"]["accounts"]["value"]) == (1,1)
            assert (data["edit"]["count"]["value"],data["edit"]["accounts"]["value"]) == (3,None)


async def test_visible_public_line_same_account_device_and_first_site_cohort(star_store):
    from backend.schemas.visitor import VisitorInput
    from backend.services import visitor_cohorts, visitor_events
    from tests.test_visitor_events import payload
    sessions, _ = star_store
    device = uuid4()
    async with sessions.begin() as db:
        await coverage(db, base, base+timedelta(days=2))
        for offset in (0, 1):
            at = base+timedelta(days=offset, hours=2)
            for i, (kind, action) in enumerate([("open",None),("observe","page_seen")]+
                                              ([("observe","public_message_shown")] if offset == 0 else [])):
                received = at+timedelta(seconds=i)
                body = VisitorInput(**payload(received, visitor=device, entry="main/xingyu", kind=kind, action=action))
                await db.run_sync(visitor_events.record, body, "21", None, received)
        result = await report(db,0,0,2)
        assert (result["steps"]["public_message"]["value"], result["steps"]["personal_message"]["value"]) == (1,0)
        assert {(r["group"],r["d1"]["numerator"],r["d1"]["denominator"]) for r in result["returns"]} == {
            ("device",1,1),("account",1,1)}
        cohort = await db.run_sync(visitor_cohorts.retention, DAY, DAY, base+timedelta(days=2))
        assert cohort[0]["firsts"] == cohort[0]["rates"]["d1"]["numerator"] == 1


async def test_live_gate_registrar_samples_current_state_once(star_store, monkeypatch):
    import asyncio
    from datetime import datetime
    import sys
    from backend.models.visitor import VisitorTarotGate
    from scripts import record_analytics_coverage as registrar
    sessions, _ = star_store
    at = datetime.now(timezone.utc)
    async with sessions.begin() as db:
        db.add(VisitorActivation(id=1, enabled_at=(at-timedelta(hours=1)).replace(tzinfo=None)))
    monkeypatch.setattr(registrar, "async_session_maker", sessions)
    monkeypatch.setattr(sys, "argv", ["register", "--source", "star.open_intervals",
        "--start", (at-timedelta(seconds=15)).isoformat(), "--end", (at-timedelta(seconds=1)).isoformat(),
        "--evidence", "live/qa/business"])
    for _ in range(2):
        await asyncio.to_thread(registrar.main)
    async with sessions() as db:
        values = (await db.scalars(select(VisitorTarotGate))).all()
        assert {r.stream for r in values} == {"switch","deck"} and len(values) == 2
        assert all(r.effective_at >= at.replace(tzinfo=None) for r in values)
