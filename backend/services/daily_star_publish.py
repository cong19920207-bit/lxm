"""公共星语展示指针。自动发布、同日补齐及受控修复共用数据库事务。"""

from datetime import timezone
from uuid import NAMESPACE_URL, uuid5

from backend.models.daily_star import StarPublicDay, StarPublicVersion, StarTask
from backend.services import daily_star_admin as admin
from backend.services import daily_star_runtime as rt

SYSTEM = admin.Actor("system", None, "system")


async def switch_version(db, row, candidate, operation_id, clock):
    if row.active_version is not None and row.active_version != candidate.version:
        previous = await db.get(StarPublicVersion, (row.business_date, row.sign, row.active_version))
        previous.state = "superseded"
    candidate.state = "published"
    candidate.operation_id = operation_id
    row.active_version = candidate.version
    row.switched_at = clock().astimezone(timezone.utc).replace(tzinfo=None)


async def publish_task(sessions, task_id, *, clock=rt.utc_now):
    async with sessions() as db:
        switches = await rt.read_switches(db, lock=True)
        task = await db.get(StarTask, task_id)
        if not task or task.kind != "public" or not task.versions.get("automatic", True):
            return "unavailable"
        day, sign = task.business_date, task.sign
        number, refs = task.versions.get("candidate"), task.versions["references"]
        if not number:
            return "empty"
        row = await db.get(StarPublicDay, (day, sign), with_for_update=True)
        if not row or row.blocked or row.withdrawn or not switches.enabled or not switches.zodiac:
            return "closed"
        if switches.revision != refs["switch_revision"] or row.revision != refs["day_revision"]:
            return "stale"
        today = rt.business_day(clock)
        if today < day:
            return "scheduled"
        if today != day:
            return "expired"
        if row.active_version == number:
            return "active"
        candidate = await db.get(StarPublicVersion, (day, sign, number), with_for_update=True)
        if not candidate or candidate.state != "validated" or candidate.kind not in {"formal", "fallback"}:
            return "unavailable"
        old = row.active_version
        if old is not None:
            previous = await db.get(StarPublicVersion, (day, sign, old))
            if (
                not previous
                or previous.kind != "fallback"
                or candidate.kind != "formal"
                or row.auto_replaced
                or number <= old
            ):
                return "unchanged"
        action = "system.publish" if old is None else "system.fill"

        async def apply(session, operation_id):
            rt.check_job(
                switches,
                "public.publish",
                day,
                switch_revision=refs["switch_revision"],
                versions_match=row.revision == refs["day_revision"],
                blocked=row.blocked,
                withdrawn=row.withdrawn,
                clock=clock,
            )
            await switch_version(session, row, candidate, operation_id, clock)
            if old is not None:
                row.auto_replaced = True

        try:
            await admin.audited(
                db,
                SYSTEM,
                action,
                operation_id=str(uuid5(NAMESPACE_URL, f"star:{day}:{sign}:{number}")),
                target_type="public",
                target_id=f"{day}:{sign}",
                reason="scheduled",
                work=apply,
                business_date=day,
                source_version=old,
                target_version=number,
            )
        except rt.StarGateError:
            return "stale"
        return "published" if old is None else "replaced"


async def repair_history(
    db, actor, day, sign, number, *, expected_revision, confirmed, reason, operation_id, clock=rt.utc_now
):
    """只接受已有、已校验的原目标日版本，并在审计里同时保留原版号。"""
    switches = await rt.read_switches(db, lock=True)
    row = await db.get(StarPublicDay, (day, sign), with_for_update=True)
    candidate = await db.get(StarPublicVersion, (day, sign, number), with_for_update=True)
    if (
        not switches.enabled
        or not switches.zodiac
        or day >= rt.business_day(clock)
        or not row
        or row.blocked
        or row.withdrawn
        or not candidate
        or candidate.state != "validated"
    ):
        raise admin.StarAdminError(admin.ADMIN_ERR_STAR_INVALID)
    admin.ordinary_publish(
        actor.role,
        "content.repair",
        expected_version=expected_revision,
        actual_version=row.revision,
        target_version=number,
        confirmed=confirmed,
        reason=reason,
    )

    async def apply(session, op):
        await switch_version(session, row, candidate, op, clock)
        row.revision += 1

    return await admin.audited(
        db,
        actor,
        "content.repair",
        operation_id=operation_id,
        target_type="public",
        target_id=f"{day}:{sign}",
        reason=reason,
        work=apply,
        business_date=day,
        source_version=row.active_version,
        target_version=number,
    )
