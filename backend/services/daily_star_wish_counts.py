"""历史总量只保留数量，日内去重事实与业务回执各自独立。"""

from sqlalchemy import delete, select

from backend.models.daily_star_private import (
    StarWishDayActor,
    StarWishDayCount,
    StarWishReceipt,
)

from backend.services.analytics_coverage import WISH_ACTIONS
from backend.services.analytics_star_facts import success


async def count_receipt(db, receipt):
    if receipt.action not in WISH_ACTIONS:
        return
    key = (receipt.user_id, receipt.generation, receipt.request_id)
    current = await db.get(StarWishReceipt, key, with_for_update=True, populate_existing=True)
    if current is None or current.counted:
        return
    day, kind = current.business_date, current.action
    count = await db.get(StarWishDayCount, (day, kind), with_for_update=True)
    if count is None:
        count = StarWishDayCount(business_date=day, event_type=kind, event_count=0, participant_count=0)
        db.add(count)
    actor = await db.get(StarWishDayActor, (day, kind, current.user_id), with_for_update=True)
    if actor is None:
        db.add(StarWishDayActor(business_date=day, event_type=kind, user_id=current.user_id))
        count.participant_count += 1
    success(db, current.user_id, "wish."+kind, current.occurred_at)
    count.event_count += 1
    current.counted = True
    await db.flush()


async def expire_actor_days(db, today):
    await db.execute(delete(StarWishDayActor).where(StarWishDayActor.business_date < today))
