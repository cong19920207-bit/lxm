"""公共读取只投影已发布版本，缓存键与调用方无关。"""

import json
from enum import Enum

from redis.exceptions import RedisError

from backend.models.daily_star import StarPublicDay, StarPublicVersion, StarSkySnapshot
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_public import PublicCopy
from backend.services.daily_star_sky import SIGNS

Sign = Enum("Sign", {sign: sign for sign in SIGNS}, type=str)
DISCLOSURE = "星座文化与生活灵感，仅供娱乐参考。"
# 各月第一个太阳星座结束日之后，进入下一个星座。
START_DAYS = (20, 19, 21, 20, 21, 22, 23, 23, 23, 24, 23, 22)


def calendar_sign(day):
    return SIGNS[(day.month + 8 + int(day.day >= START_DAYS[day.month - 1])) % 12]


async def public_entry(db, cache, day, sign):
    result = {"date": day.isoformat(), "sign": sign, "available": False, "disclosure": DISCLOSURE}
    row = await db.get(StarPublicDay, (day, sign))
    if not row or row.active_version is None or row.withdrawn:
        return result
    entry = await db.get(StarPublicVersion, (day, sign, row.active_version))
    if not entry or entry.state != "published":
        return result
    key = f"daily_star:public:{day}:{sign}:{entry.version}"
    try:
        cached = await cache.get(key)
        if cached:
            return json.loads(cached)
    except (RedisError, OSError, ValueError, TypeError):
        pass
    allowed = set(PublicCopy.model_fields)
    if entry.kind == "fallback":
        allowed.add("text")
    result.update(
        available=True,
        version=entry.version,
        source=entry.kind,
        content={k: v for k, v in entry.content.items() if k in allowed},
    )
    if entry.kind == "fallback":
        result["source_label"] = "今日生活灵感"
    snapshot = await db.get(StarSkySnapshot, entry.snapshot_id) if entry.snapshot_id else None
    if (
        snapshot
        and snapshot.status == "ready"
        and snapshot.business_date == day
        and snapshot.reference_utc == rt.reference_utc(day).replace(tzinfo=None)
        and snapshot.moon_phase
    ):
        result["moon_phase"] = snapshot.moon_phase
    try:
        await cache.setex(key, 86400, json.dumps(result, ensure_ascii=False))
    except (RedisError, OSError):
        pass
    return result
