"""按北京业务日补清所有过期私有正文及临时去重事实。"""

from datetime import timezone

from sqlalchemy import delete, update

from backend.models.daily_star_private import (
    StarActivityReceipt,
    StarPersonalMessage,
    StarTarotDayUse,
    StarWishRateEvent,
)
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_wish_counts import expire_actor_days
from backend.services.daily_star_wishes import CREATE_WINDOW


async def expire(db, clock=rt.utc_now):
    instant = clock()
    day = rt.business_day(lambda: instant)
    cutoff = instant.astimezone(timezone.utc).replace(tzinfo=None) - CREATE_WINDOW
    await db.execute(delete(StarWishRateEvent).where(StarWishRateEvent.accepted_at <= cutoff))
    await db.execute(
        update(StarPersonalMessage)
        .where(StarPersonalMessage.business_date < day, StarPersonalMessage.body.is_not(None))
        .values(body=None)
    )
    await db.execute(
        update(StarPersonalMessage)
        .where(StarPersonalMessage.business_date < day, StarPersonalMessage.status == "running")
        .values(status="expired")
    )
    await db.execute(delete(StarTarotDayUse).where(StarTarotDayUse.business_date < day))
    await db.execute(delete(StarActivityReceipt).where(StarActivityReceipt.business_date < day))
    await expire_actor_days(db, day)
