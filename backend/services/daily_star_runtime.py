"""每日星语的北京时间、运行时配置和调用门禁。"""

import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.constants.daily_star import ERR_STAR_CLOSED, ERR_STAR_STALE
from backend.models.admin_config import AdminConfig
from backend.services.admin_config_service import admin_config_service

SHANGHAI = ZoneInfo("Asia/Shanghai")
SWITCH_KEY = "daily_star_switches"
SCHEDULE_KEY = "daily_star_schedule"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def business_day(clock: Callable[[], datetime] = utc_now) -> date:
    instant = clock()
    if instant.tzinfo is None:
        raise ValueError("时钟需带时区")
    return instant.astimezone(SHANGHAI).date()


def reference_utc(day: date) -> datetime:
    return datetime.combine(day, time(12), SHANGHAI).astimezone(timezone.utc)


class Switches(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    enabled: bool = False
    zodiac: bool = False
    tarot: bool = False
    wish: bool = False
    revision: int = Field(default=1, ge=1)

    def public_scope(self) -> dict:
        return self.model_dump(exclude={"revision"})


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    pregenerate_at: str = Field(default="22:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    timeout_seconds: int = Field(default=30, ge=1, le=120)
    extra_retries: int = Field(default=2, ge=0, le=2)


class StarGateError(ValueError):
    def __init__(self, code: int):
        self.code = code
        super().__init__(code)


async def active_setting(key: str, db: AsyncSession | None = None, *, lock=False):
    if db is None:
        if lock:
            raise ValueError("写入前校验需要同一数据库事务")
        try:
            return await admin_config_service.get_active_config(key)
        except (RedisError, OSError, TimeoutError):
            return await admin_config_service.get_active_config(key, use_cache=False)
    query = (
        select(AdminConfig)
        .where(
            AdminConfig.config_key == key, AdminConfig.is_active.is_(True), AdminConfig.is_draft.is_(False)
        )
        .order_by(AdminConfig.version.desc())
        .limit(1)
    )
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        return None
    try:
        value = json.loads(row.config_value)
    except (TypeError, ValueError):
        value = row.config_value
    if key == SWITCH_KEY:
        value = {**value, "revision": row.version}
    return value


async def read_switches(db: AsyncSession | None = None, *, lock=False) -> Switches:
    try:
        return Switches.model_validate(await active_setting(SWITCH_KEY, db, lock=lock) or {})
    except (ValidationError, TypeError, ValueError):
        return Switches()


async def read_schedule(db: AsyncSession | None = None) -> Schedule:
    return Schedule.model_validate(await active_setting(SCHEDULE_KEY, db) or {})


async def model_settings(path: str, db: AsyncSession | None = None) -> dict | None:
    if path not in {"public", "personal"}:
        raise ValueError("未知生成路径")
    return await active_setting("daily_star_model_" + path, db)


async def reviewed_template(kind: str, db: AsyncSession | None = None) -> dict | None:
    if kind not in {"fallback", "blessing"}:
        raise ValueError("未知模板用途")
    entry = await active_setting("daily_star_" + kind, db)
    if isinstance(entry, dict) and entry.get("kind") == kind and entry.get("approved") is True:
        return entry
    return None


# 角色指已完成登录鉴权的调用方。后台操作另经动作授权。
PUBLIC = {"guest", "owner"}
ADMINS = {"super_admin", "ops_admin", "ai_trainer", "tech_ops", "observer"}
ACTIONS = {
    "scope": (None, PUBLIC),
    "account.clear": (None, {"owner"}),
    "message.expire": (None, {"system"}),
    "admin.status": (None, ADMINS),
    "admin.safety": (None, {"super_admin", "ops_admin"}),
    "admin.restore": (None, {"super_admin", "ops_admin"}),
    "public.today": ("zodiac", PUBLIC),
    "public.history": ("enabled", PUBLIC),
    "public.generate": ("zodiac", {"system", "super_admin", "ops_admin"}),
    "public.retry": ("zodiac", {"system", "super_admin", "ops_admin", "tech_ops"}),
    "public.publish": ("zodiac", {"system", "super_admin", "ops_admin"}),
    "sign.save": ("zodiac", {"owner"}),
    "personal.read": ("zodiac", {"owner"}),
    "personal.generate": ("zodiac", {"owner"}),
    "tarot.draw": ("tarot", {"owner"}),
    "tarot.history": ("enabled", {"owner"}),
    "wish.read": ("enabled", {"owner"}),
    "wish.delete": ("enabled", {"owner"}),
    "wish.write": ("wish", {"owner"}),
}


def require_open(switches: Switches, action: str, caller: str, *, blocked=False, withdrawn=False):
    if action not in ACTIONS:
        raise StarGateError(ERR_STAR_CLOSED)
    switch, actors = ACTIONS[action]
    if caller not in actors or (switch and (not switches.enabled or not getattr(switches, switch))):
        raise StarGateError(ERR_STAR_CLOSED)
    if action in {"public.generate", "public.retry", "public.publish"} and (blocked or withdrawn):
        raise StarGateError(ERR_STAR_CLOSED)
    if action in {"public.today", "public.history"} and withdrawn:
        raise StarGateError(ERR_STAR_CLOSED)


def check_job(
    switches: Switches,
    action: str,
    target: date,
    *,
    switch_revision: int,
    versions_match: bool,
    blocked: bool,
    withdrawn: bool,
    clock=utc_now,
    caller="system",
):
    require_open(switches, action, caller, blocked=blocked, withdrawn=withdrawn)
    today = business_day(clock)
    days = {today, today + timedelta(days=1)} if action in {"public.generate", "public.retry"} else {today}
    if target not in days or switch_revision != switches.revision or not versions_match:
        raise StarGateError(ERR_STAR_STALE)
