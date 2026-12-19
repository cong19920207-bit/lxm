"""只处理已核验的本人依据。所有持久时刻与聊天生命周期一样使用无时区 UTC。"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ChatVoiceListening as Event, User
from backend.services.chat_lifecycle import db_now


@dataclass(frozen=True)
class Source:
    message_id: int
    order: int
    accepted_at: datetime
    channel: Literal["h5", "open"]
    span: tuple[int, int]

    def metadata(self):
        if (self.accepted_at.tzinfo is not None or self.channel not in ("h5", "open")
                or not 0 <= self.span[0] < self.span[1] or self.order < 1 or self.message_id < 1):
            raise ValueError("无效的受理依据")
        return {"channel": self.channel, "span": list(self.span)}


@dataclass(frozen=True)
class Timing:
    source: Source
    duration: timedelta | None = None
    until: time | datetime | None = None
    explicit_zone: str | None = None
    correction: bool = False
    from_now: bool = False


@dataclass(frozen=True)
class ListeningState:
    restricted: bool
    expires_at: datetime | None
    event_id: int | None


def _zone(explicit, account):
    for name, source in ((explicit, "explicit"), (account, "account"), ("Asia/Shanghai", "beijing")):
        if name:
            try:
                return ZoneInfo(name), source
            except (ValueError, ZoneInfoNotFoundError):
                continue
    raise RuntimeError("时区数据不可用")


def _deadline(action, trigger, timing, zone):
    if action == "restore":
        return "none", None
    if timing:
        if timing.duration and timing.duration > timedelta(0) and timing.until is None:
            start = timing.source.accepted_at if timing.from_now else trigger.accepted_at
            return "duration", start + timing.duration
        if timing.until is not None and timing.duration is None:
            anchor = timing.source.accepted_at.replace(tzinfo=timezone.utc).astimezone(zone)
            local = timing.until
            if isinstance(local, time):
                local = datetime.combine(anchor.date(), local)
            if local.tzinfo is None:
                local = local.replace(tzinfo=zone)
            return "until", local.astimezone(timezone.utc).replace(tzinfo=None)
    return "default", trigger.accepted_at + timedelta(minutes=30)


def _latest(user_id):
    return (select(Event).where(Event.user_id == user_id, Event.applied.is_(True))
            .order_by(Event.id.desc()).limit(1).execution_options(populate_existing=True))


def _active(row, now):
    return bool(row and row.action == "disable" and row.starts_at <= now < row.expires_at)


async def read_listening(db: AsyncSession, user_id: int, *, now: datetime | None = None) -> ListeningState:
    row = await db.scalar(_latest(user_id).with_for_update(read=True))
    active = _active(row, now or await db_now(db))
    return ListeningState(active, row.expires_at if active else None, row.id if row else None)


async def apply_listening(db: AsyncSession, user_id: int, group_ref: str, action: str,
                          trigger: Source | None, timing: Timing | None = None, *,
                          account_zone: str | None = None, now: datetime | None = None) -> Event | None:
    """在调用方事务中落下决定，提交不等待回复。重放返回原处理记录，不再执行。"""
    if action == "keep":
        return None
    if action not in ("disable", "restore") or not trigger or not group_ref:
        raise ValueError("缺少已核验的动作依据")
    src = timing.source if timing else None
    if src and (action == "restore" or src.order < trigger.order or src.accepted_at < trigger.accepted_at):
        raise ValueError("时间依据与动作不一致")
    # 先锁账号再查最后一次决定，防止两条跨端发言同时初始化或互相覆盖。
    if await db.scalar(select(User.id).where(User.id == user_id).with_for_update()) is None:
        raise ValueError("账号不存在")
    basis = f"{trigger.message_id}:{src.message_id if src else 0}"
    seen = await db.scalar(select(Event).where(Event.user_id == user_id, Event.basis == basis).with_for_update())
    if seen:
        return seen
    prev = await db.scalar(_latest(user_id).with_for_update())
    original = await db.scalar(select(Event).where(
        Event.user_id == user_id, Event.action_id == trigger.message_id
    ).order_by(Event.id).limit(1).with_for_update())
    checked = now or await db_now(db)
    if (src or trigger).accepted_at > checked:
        raise ValueError("受理时间晚于核验时间")
    zone, zone_source = _zone(timing.explicit_zone if timing else None, account_zone)
    kind, end = _deadline(action, trigger, timing, zone)
    order = (src or trigger).order
    outcome = "restored" if action == "restore" else "disabled"
    start = trigger.accepted_at
    if original:
        # 仅允许给仍然有效的同组原动作增加新依据，不能借改组或重试复活旧动作。
        if not (prev and prev.action_id == trigger.message_id and prev.group_ref == group_ref
                and _active(prev, checked) and action == "disable" and kind in ("duration", "until")
                and src.order > prev.basis_order and trigger.accepted_at == prev.action_at
                and trigger.order == prev.action_order):
            outcome = "ignored"
        else:
            outcome = "adjusted"
            start = prev.starts_at
    elif prev and trigger.order <= prev.basis_order:
        outcome = "stale"
    if end is not None and outcome in ("disabled", "adjusted"):
        if end <= checked:
            outcome = "expired"
        elif _active(prev, checked) and end < prev.expires_at and not (
                timing and timing.correction and kind != "default"):
            end = prev.expires_at
            outcome = "kept_later"

    event = Event(
        user_id=user_id, group_ref=group_ref, basis=basis,
        action_id=trigger.message_id, time_id=src.message_id if src else None,
        action_order=trigger.order, basis_order=order, action_at=trigger.accepted_at,
        time_at=src.accepted_at if src else None,
        sources={"action": trigger.metadata(), "time": src.metadata() if src else None,
                 "duration_seconds": timing.duration.total_seconds() if kind == "duration" else None,
                 "until": timing.until.isoformat() if kind == "until" else None,
                 "from_now": bool(timing and timing.from_now), "correction": bool(timing and timing.correction),
                 "time_valid": kind in ("duration", "until")},
        action=action, time_kind=kind, timezone_name=zone.key, timezone_source=zone_source,
        starts_at=start, expires_at=end, checked_at=checked,
        applied=outcome not in ("expired", "ignored", "stale"), outcome=outcome,
    )
    db.add(event)
    await db.flush()
    return event
