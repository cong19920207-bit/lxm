"""业务成功后在同一事务中计量，与访客页面事件分开。"""

import hmac
from hashlib import sha256

from sqlalchemy import select

from backend.config import get_jwt_secret
from backend.models.daily_star_private import StarActivityCount, StarActivityReceipt


async def record(db, uid, day, kind, operation, instant=None):
    # owner_state(lock=True) 已持有配置及账号行锁。长期汇总不含账号或操作号。
    digest = hmac.new(
        get_jwt_secret().encode(), f"star:{day}:{uid}:{kind}:{operation}".encode(), sha256
    ).hexdigest()
    if await db.get(StarActivityReceipt, (day, uid, kind, digest)) is not None:
        return False
    member = await db.scalar(
        select(StarActivityReceipt.nonce)
        .where(
            StarActivityReceipt.business_date == day,
            StarActivityReceipt.user_id == uid,
            StarActivityReceipt.kind == kind,
        )
        .limit(1)
    )
    day_count = await db.get(StarActivityCount, (day, kind), with_for_update=True)
    if day_count is None:
        day_count = StarActivityCount(business_date=day, kind=kind, events=0, members=0)
        db.add(day_count)
    db.add(StarActivityReceipt(business_date=day, user_id=uid, kind=kind, nonce=digest))
    if instant is not None:
        from backend.services.analytics_star_facts import success
        success(db, uid, kind, instant)
    day_count.events += 1
    day_count.members += int(member is None)
    return True
