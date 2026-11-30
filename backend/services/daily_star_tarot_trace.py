"""塔罗排错元数据，追踪号不使用账号 ID，不记录抽到的卡、方向或牌义。"""

import hmac
from datetime import timezone
from hashlib import sha256
from uuid import UUID

from backend.config import get_jwt_secret
from backend.models.daily_star import StarTask


def trace_id(uid, request_id):
    digest = hmac.new(
        get_jwt_secret().encode(), f"star:tarot-trace:{uid}:{request_id}".encode(), sha256
    ).digest()
    return str(UUID(bytes=digest[:16], version=4))


async def mark(db, uid, request_id, day, status, clock, deck=None):
    identifier = trace_id(uid, request_id)
    task = await db.get(StarTask, identifier, with_for_update=True)
    if task is None:
        task = StarTask(
            id=identifier,
            task_key="tarot.trace:" + identifier,
            kind="tarot_request",
            business_date=day,
            status=status,
            versions={},
        )
        db.add(task)
    task.status = status
    task.finished_at = clock().astimezone(timezone.utc).replace(tzinfo=None)
    task.versions = {"deck_version": deck} if deck else {}
    return identifier
