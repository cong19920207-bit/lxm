"""星语后台动作授权、事务化审计和排错元数据投影。"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.constants.daily_star import (
    ADMIN_ERR_STAR_AUDIT,
    ADMIN_ERR_STAR_CONFLICT,
    ADMIN_ERR_STAR_INVALID,
)
from backend.models.admin_user import AdminUser
from backend.models.daily_star import StarAudit, StarOperation
from backend.services.daily_star_runtime import ADMINS
from backend.utils.admin_auth import get_current_admin

CONTENT = {"super_admin", "ops_admin"}
MODEL = {"super_admin", "ai_trainer"}
TECH = {"super_admin", "tech_ops"}
RETRY = CONTENT | TECH
PERMISSIONS = {
    "read": ADMINS,
    "draft.read": ADMINS,
    "task.read": ADMINS,
    "audit.read": ADMINS,
    "content.generate": CONTENT,
    "content.edit": CONTENT,
    "content.validate": CONTENT,
    "content.preview": CONTENT,
    "content.publish": CONTENT,
    "content.correct": CONTENT,
    "content.block": CONTENT,
    "content.withdraw": CONTENT,
    "content.restore": CONTENT,
    "content.repair": CONTENT,
    "deck.edit": CONTENT,
    "deck.validate": CONTENT,
    "deck.preview": CONTENT,
    "deck.publish": CONTENT,
    "deck.withdraw": CONTENT,
    "template.edit": CONTENT,
    "template.publish": CONTENT,
    "model.edit": MODEL,
    "model.run": MODEL,
    "model.publish": MODEL,
    "schedule.edit": TECH,
    "schedule.publish": TECH,
    "task.retry": RETRY,
    "switch.sub": CONTENT,
    "switch.close": TECH,
    "switch.open": {"super_admin"},
    "private.inspect": TECH,
}
REASONS = {
    "content_review",
    "user_request",
    "safety",
    "routine",
    "correction",
    "maintenance",
    "incident",
    "scheduled",
    "restore",
    "quality",
    "support",
}
PRIVATE = {"personal", "tarot_request", "cleanup"}
TARGETS = PRIVATE | {"public", "deck", "model", "schedule", "switches", "template", "task"}
ERRORS = {"timeout", "provider", "validation", "unavailable", "stale", "cleared", "closed", "safety"}
DEBUG_FIELDS = {
    "personal": {
        "business_date",
        "status",
        "model_version",
        "prompt_version",
        "elapsed_ms",
        "input_tokens",
        "output_tokens",
        "error_code",
    },
    "tarot_request": {"business_date", "status", "processed_at", "deck_version"},
    "cleanup": {"status", "processed_at", "error_code", "categories"},
}
DEBUG_STATES = {
    "accepted",
    "processing",
    "pending",
    "running",
    "generated",
    "success",
    "failed",
    "fallback",
    "first_success",
    "idempotent",
    "stale",
    "cleared",
    "ineligible",
    "expired",
}


class StarAdminError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Actor:
    kind: str
    id: int | None
    role: str
    token_version: int | None = None

    @classmethod
    def admin(cls, user):
        return cls("admin", user.id, user.role, user.token_version)


def allowed(role, action):
    return role in PERMISSIONS.get(action, ())


def access(action):
    async def dependency(admin=Depends(get_current_admin)):
        if not allowed(admin.role, action):
            raise HTTPException(403, "权限不足")
        return Actor.admin(admin)

    return dependency


async def check_actor(db, actor, action):
    if actor.kind == "admin":
        row = await db.scalar(
            select(AdminUser)
            .where(AdminUser.id == actor.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None or not row.is_active or row.is_locked or row.token_version != actor.token_version:
            raise HTTPException(401, "登录状态已变化")
        if row.role != actor.role or not allowed(row.role, action):
            raise HTTPException(403, "权限不足")
    elif (
        actor.kind == "system"
        and actor.role == "system"
        and actor.id is None
        and action in {"system.publish", "system.fill"}
    ):
        return
    elif (
        actor.kind == "user" and actor.role == "owner" and actor.id is not None and action == "account.clear"
    ):
        return
    else:
        raise HTTPException(403, "权限不足")


def ordinary_publish(role, action, *, expected_version, actual_version, target_version, confirmed, reason):
    if not allowed(role, action):
        raise HTTPException(403, "权限不足")
    if action not in {
        "content.publish",
        "content.correct",
        "content.repair",
        "deck.publish",
        "template.publish",
        "switch.open",
        "switch.close",
        "switch.sub",
        "schedule.publish",
    }:
        raise StarAdminError(ADMIN_ERR_STAR_INVALID)
    if (
        target_version is None
        or not str(target_version).strip()
        or confirmed is not True
        or reason not in REASONS
    ):
        raise StarAdminError(ADMIN_ERR_STAR_INVALID)
    if expected_version is None or expected_version != actual_version:
        raise StarAdminError(ADMIN_ERR_STAR_CONFLICT)


def check_switch_changes(role, current, proposed):
    for key in set(current) | set(proposed):
        if current.get(key) == proposed.get(key):
            continue
        if key not in {"enabled", "zodiac", "tarot", "wish"} or type(proposed.get(key)) is not bool:
            raise StarAdminError(ADMIN_ERR_STAR_INVALID)
        action = ("switch.open" if proposed[key] else "switch.close") if key == "enabled" else "switch.sub"
        if not allowed(role, action):
            raise HTTPException(403, "权限不足")


def _identifier(value, maximum=128):
    return isinstance(value, str) and len(value) <= maximum and re.fullmatch(r"[a-zA-Z0-9_.:-]+", value)


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        raise StarAdminError(ADMIN_ERR_STAR_INVALID) from None


async def _claim_operation(db, values):
    """首次写入返回 None，重复操作返回已经提交的原记录。"""
    op_id = values["id"]
    if db.get_bind().dialect.name == "mysql":
        # 在 InnoDB 用主键插入争用操作号，避免两个新 UUID 的间隙锁相互等待。
        try:
            await db.execute(insert(StarOperation).values(**values))
        except IntegrityError as error:
            if error.orig.args[0] != 1062:
                raise
        else:
            return None
        return (
            await db.scalars(select(StarOperation).where(StarOperation.id == op_id).with_for_update())
        ).one()
    old = await db.get(StarOperation, op_id, with_for_update=True)
    if old is None:
        db.add(StarOperation(**values))
        await db.flush()
    return old


async def audited(
    db,
    actor,
    action,
    *,
    operation_id,
    target_type,
    target_id,
    reason,
    work,
    business_date=None,
    source_version=None,
    target_version=None,
    request=None,
):
    """先登记操作，在同一事务执行 work、写审计，确认提交后才返回操作号。"""
    op_id = _uuid(operation_id)
    if target_type not in TARGETS or not _identifier(target_id) or reason not in REASONS:
        raise StarAdminError(ADMIN_ERR_STAR_INVALID)
    if target_type in PRIVATE:
        target_id = _uuid(target_id)
    versions = [None if v is None else str(v) for v in (source_version, target_version)]
    if any(v is not None and not _identifier(v, 64) for v in versions):
        raise StarAdminError(ADMIN_ERR_STAR_INVALID)
    facts = [
        actor.kind,
        actor.id,
        actor.role,
        action,
        target_type,
        target_id,
        str(business_date),
        *versions,
        reason,
        request,
    ]
    digest = sha256(
        json.dumps(facts, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    try:
        await check_actor(db, actor, action)
        old = await _claim_operation(
            db,
            {
                "id": op_id,
                "actor_kind": actor.kind,
                "actor_id": actor.id,
                "actor_role": actor.role,
                "action": action,
                "target_type": target_type,
                "target_id": target_id,
                "business_date": business_date,
                "source_version": versions[0],
                "target_version": versions[1],
                "request_digest": digest,
            },
        )
        if old is not None:
            if old.request_digest != digest or await db.get(StarAudit, op_id, with_for_update=True) is None:
                raise StarAdminError(ADMIN_ERR_STAR_CONFLICT)
        else:
            await work(db, op_id)
            db.add(StarAudit(operation_id=op_id, reason_code=reason, outcome="success"))
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        raise StarAdminError(ADMIN_ERR_STAR_AUDIT) from None
    except BaseException:
        await db.rollback()
        raise
    return op_id


def audit_query(role):
    if not allowed(role, "audit.read"):
        raise HTTPException(403, "权限不足")
    query = select(StarOperation, StarAudit).join(StarAudit, StarAudit.operation_id == StarOperation.id)
    if role in {"super_admin", "observer"}:
        return query
    visible = {action for action in PERMISSIONS if allowed(role, action)}
    if role in {"ops_admin", "tech_ops"}:
        visible.update({"system.fill", "system.publish"})
    if role == "tech_ops":
        visible.add("account.clear")
    return query.where(StarOperation.action.in_(visible))


def audit_view(operation, audit, role):
    public = {
        "operation_id": operation.id,
        "actor_kind": operation.actor_kind,
        "actor_role": operation.actor_role,
        "action": operation.action,
        "target_type": operation.target_type,
        "business_date": operation.business_date,
        "source_version": operation.source_version,
        "target_version": operation.target_version,
        "reason": audit.reason_code,
        "outcome": audit.outcome,
        "recorded_at": audit.recorded_at,
    }
    if operation.target_type not in PRIVATE or role in TECH:
        public["target_id"] = operation.target_id
    if operation.actor_kind == "admin":
        public["actor_id"] = operation.actor_id
    return public


def _project_debug(kind, raw):
    data = {}
    for field in DEBUG_FIELDS[kind]:
        value = raw.get(field)
        if value is None:
            continue
        if field == "status":
            data[field] = value if isinstance(value, str) and value in DEBUG_STATES else "failed"
        elif field == "error_code":
            data[field] = value if isinstance(value, str) and value in ERRORS else "provider"
        elif field in {"elapsed_ms", "input_tokens", "output_tokens"} and type(value) is int and value >= 0:
            data[field] = value
        elif field in {"business_date", "processed_at"} and isinstance(value, (date, datetime)):
            data[field] = value.isoformat()
        elif field == "categories" and isinstance(value, (tuple, list)):
            data[field] = [v for v in ("sign", "tarot", "wish", "personal") if v in value]
        elif field.endswith("_version") and (type(value) is int or _identifier(value, 64)):
            data[field] = value
    return data


async def inspect_private(db, actor, *, kind, trace, reason, lookup):
    if kind not in PRIVATE or not allowed(actor.role, "private.inspect"):
        raise HTTPException(403, "权限不足")
    result = {}

    async def read_in_transaction(session, _):
        try:
            raw = await lookup(session, trace)
        except SQLAlchemyError:
            raise
        except Exception:
            raise StarAdminError(ADMIN_ERR_STAR_AUDIT) from None
        if raw is None:
            raise StarAdminError(ADMIN_ERR_STAR_INVALID)
        result.update(_project_debug(kind, raw))

    await audited(
        db,
        actor,
        "private.inspect",
        operation_id=str(uuid4()),
        target_type=kind,
        target_id=trace,
        reason=reason,
        work=read_in_transaction,
    )
    return result
