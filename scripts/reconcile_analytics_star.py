"""Reconcile a proven legacy interval using counts and content-free receipt columns."""
import argparse
import asyncio
from datetime import timedelta, timezone, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select

from backend.database import async_session_maker
from backend.models.daily_star_private import StarActivityCount, StarTarotDraw, StarWishDayCount, StarWishReceipt
from backend.models.visitor import VisitorStarAction
from backend.services.analytics_coverage import WISH_ACTIONS, midnight, record_coverage
from backend.services.analytics_star_facts import member_key
from backend.services.memory_business_guard import guard_business_write
from backend.services.visitor_events import beijing_day, lock_activation
from backend.services.visitor_reports import DETAIL_TTL
from scripts.record_analytics_coverage import instant


def reconcile(db, start, end, evidence, *, as_of=None):
    """End is the cutover to live transactional facts. Replaying the same interval is idempotent."""
    as_of = as_of or datetime.now(timezone.utc).replace(tzinfo=None)
    if start >= end or end > as_of or len(evidence) > 120 or not evidence:
        raise ValueError("历史核对时段或证据编号无效")
    lock_activation(db)
    retained_from = as_of - DETAIL_TTL
    existing = db.scalars(select(VisitorStarAction.id).where(
        VisitorStarAction.occurred_at >= max(start, retained_from), VisitorStarAction.occurred_at < end))
    if any(UUID(identifier).version != 5 for identifier in existing):
        raise ValueError("所选时段已含新版逐笔采集，请核对切换时刻")
    result = []
    day = beijing_day(start)
    while midnight(day) < end:
        lower = max(start, midnight(day))
        upper = min(end, midnight(day + timedelta(days=1)))
        receipts = {"draw": list(db.execute(select(
            StarTarotDraw.user_id, StarTarotDraw.request_id, StarTarotDraw.created_at
        ).where(StarTarotDraw.business_date == day)))}
        for action, uid, generation, request, at in db.execute(select(
            StarWishReceipt.action, StarWishReceipt.user_id, StarWishReceipt.generation,
            StarWishReceipt.request_id, StarWishReceipt.occurred_at
        ).where(StarWishReceipt.business_date == day, StarWishReceipt.counted.is_(True))):
            receipts.setdefault("wish."+action, []).append((uid, f"{generation}/{request}", at))
        for action in ("draw", *("wish."+name for name in WISH_ACTIONS)):
            if action == "draw":
                count = db.get(StarActivityCount, (day, "draw"))
                expected = (count.events, count.members) if count else (0, 0)
                count_source, actors = "star.first_draw", "star.draw_members"
            else:
                count = db.get(StarWishDayCount, (day, action[5:]))
                expected = (count.event_count, count.participant_count) if count else (0, 0)
                count_source, actors = action+".count", action+".members"
            rows = receipts.get(action, [])
            detailed = (len(rows), len({uid for uid, _, _ in rows})) == expected
            # Without a verified receipt set, the daily counter is only usable
            # for a whole Beijing day. A clipped interval also needs timestamps.
            whole_day = lower == midnight(day) and upper == midnight(day+timedelta(days=1))
            if detailed or whole_day:
                record_coverage(db, count_source, lower, upper, evidence)
            if detailed and upper > retained_from:
                member_start = max(lower, retained_from)
                for uid, request, at in rows:
                    if member_start <= at < upper:
                        key = uuid5(NAMESPACE_URL, f"lxm/usage-legacy/{action}/{uid}/{request}")
                        db.merge(VisitorStarAction(id=str(key), action=action, occurred_at=at, member=member_key(action, uid)))
                record_coverage(db, actors, member_start, upper, evidence)
            result.append({"day": str(day), "action": action, "events": expected[0],
                           "daily_members": expected[1], "available_receipts": len(rows), "members_reconciled": detailed})
        day += timedelta(days=1)
    db.flush()
    return result


if __name__ == "__main__":
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=instant, required=True)
    parser.add_argument("--cutover", type=instant, required=True)
    parser.add_argument("--evidence", required=True)
    args = parser.parse_args()
    if args.cutover > datetime.now(timezone.utc).replace(tzinfo=None):
        parser.error("不能对未来时段回算")
    async def replay():
        async with async_session_maker.begin() as db:
            await guard_business_write(db)
            return await db.run_sync(reconcile, args.start, args.cutover, args.evidence)
    print(json.dumps(asyncio.run(replay()), ensure_ascii=False))
