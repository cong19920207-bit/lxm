"""每日公共内容的管理视图与乐观锁版本动作。"""

from datetime import timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from backend.models.daily_star import (
    StarAudit,
    StarOperation,
    StarPublicDay,
    StarPublicVersion,
    StarSkySnapshot,
    StarTask,
)
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_llm as llm
from backend.services import daily_star_public as public
from backend.services import daily_star_publish as publish
from backend.services import daily_star_rules as rules
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_sky as sky


def version_view(v):
    return {
        "version": v.version,
        "kind": v.kind,
        "state": v.state,
        "content": v.content,
        "snapshot_id": v.snapshot_id,
        "rule_version": v.rule_version,
        "model_version": v.model_version,
        "prompt_version": v.prompt_version,
        "processed_at": v.created_at,
        "operation_id": v.operation_id,
    }


async def rows(db, day, today):
    days = {
        r.sign: r for r in await db.scalars(select(StarPublicDay).where(StarPublicDay.business_date == day))
    }
    versions = list(
        await db.scalars(
            select(StarPublicVersion)
            .where(StarPublicVersion.business_date == day)
            .order_by(StarPublicVersion.version)
        )
    )
    tasks = list(
        await db.scalars(
            select(StarTask)
            .where(StarTask.business_date == day, StarTask.kind == "public")
            .order_by(StarTask.started_at, StarTask.id)
        )
    )
    result = []
    for sign in sky.SIGNS:
        row = days.get(sign)
        all_versions = [v for v in versions if v.sign == sign]
        active = next((v for v in all_versions if row and v.version == row.active_version), None)
        latest = all_versions[-1] if all_versions else None
        task = next((t for t in reversed(tasks) if t.sign == sign), None)
        front = (
            "withdrawn"
            if row and row.withdrawn
            else "future"
            if day > today
            else active.kind
            if active and active.state == "published"
            else "empty"
        )
        state = latest.state if latest else "empty"
        if (
            task
            and task.status in {"pending", "running", "failed"}
            and (not latest or latest.state in {"published", "superseded"})
        ):
            state = task.status
        result.append(
            {
                "date": day.isoformat(),
                "sign": sign,
                "front": front,
                "state": state,
                "blocked": bool(row and row.blocked),
                "withdrawn": bool(row and row.withdrawn),
                "revision": row.revision if row else 0,
                "active_version": active.version if active else None,
                "latest_version": latest.version if latest else 0,
                "task_id": task.id if task else None,
                "task_state": task.status if task else None,
            }
        )
    return result


async def detail(db, actor, day, sign, today):
    if sign not in sky.SIGNS:
        raise HTTPException(404)
    item = next(v for v in await rows(db, day, today) if v["sign"] == sign)
    versions = list(
        await db.scalars(
            select(StarPublicVersion)
            .where(StarPublicVersion.business_date == day, StarPublicVersion.sign == sign)
            .order_by(StarPublicVersion.version.desc())
        )
    )
    snapshot = await db.scalar(select(StarSkySnapshot).where(StarSkySnapshot.business_date == day))
    audit = await db.execute(
        sec.audit_query(actor.role)
        .where(StarOperation.target_type == "public", StarOperation.target_id == f"{day}:{sign}")
        .order_by(StarAudit.recorded_at.desc())
        .limit(100)
    )
    return {
        **item,
        "reference": rt.reference_utc(day).astimezone(rt.SHANGHAI),
        "sky": {
            "positions": snapshot.positions,
            "aspects": snapshot.aspects,
            "phase": snapshot.moon_phase,
            "match": rules.match(snapshot, sign, versions[0].rule_version if versions else None),
        }
        if snapshot and snapshot.status == "ready"
        else None,
        "versions": [version_view(v) for v in versions],
        "audit": [sec.audit_view(op, a, actor.role) for op, a in audit],
    }


async def validate_content(content, day, sign, snapshot, cache, db):
    if not snapshot or snapshot.status != "ready":
        return ["sky"]
    try:
        public.validate_public(content, day, sign, snapshot)
    except ValidationError as exc:
        return sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
    except (ValueError, TypeError):
        return ["date/sign/color/keyword/sky"]
    verdict = await llm.safety_verdict(content, cache, db)
    if verdict == "passed":
        return []
    if verdict == "unchecked":
        return ["safety.unchecked"]
    return [key for key, val in content.items() if await llm.safety_verdict(val, cache, db) == "blocked"] or [
        "safety.blocked"
    ]


ACTIONS = {
    "save": "content.edit",
    "validate": "content.validate",
    "publish": "content.publish",
    "correct": "content.correct",
    "block": "content.block",
    "unblock": "content.block",
    "withdraw": "content.withdraw",
    "restore": "content.restore",
    "repair": "content.repair",
}


async def change(db, actor, day, sign, verb, body, *, clock, cache):
    action = ACTIONS.get(verb)
    if not action or sign not in sky.SIGNS:
        raise HTTPException(404)
    if not sec.allowed(actor.role, action):
        raise HTTPException(403)

    async def apply(session, oid):
        switches = await rt.read_switches(session, lock=True)
        row = await public.lock_day(session, day, sign)
        work.matches(body.expected, row.revision)
        today = rt.business_day(clock)
        latest = await session.scalar(
            select(StarPublicVersion)
            .where(StarPublicVersion.business_date == day, StarPublicVersion.sign == sign)
            .order_by(StarPublicVersion.version.desc())
            .limit(1)
        )
        number = latest.version if latest else 0
        result = {"sign": sign, "date": str(day), "verb": verb}
        if verb == "save":
            work.matches(body.target, number + 1)
            snap = await sky.snapshot_for_day(session, day)
            if set(body.value) - public.PublicCopy.model_fields.keys():
                work.invalid()
            value = {**body.value, "sign": sign, "date": str(day)}
            session.add(
                StarPublicVersion(
                    business_date=day,
                    sign=sign,
                    version=number + 1,
                    kind="formal",
                    state="draft",
                    content=value,
                    snapshot_id=snap.id,
                    rule_version=rules.match(snap, sign)["version"] if snap.status == "ready" else None,
                    operation_id=oid,
                )
            )
        elif verb == "validate":
            work.matches(body.target, number)
            if not latest or latest.state not in {"draft", "invalid", "validated"}:
                work.invalid()
            snap = await session.get(StarSkySnapshot, latest.snapshot_id) if latest.snapshot_id else None
            fields = await validate_content(latest.content, day, sign, snap, cache, session)
            latest.state = "invalid" if fields else "validated"
            result.update(fields=fields, state=latest.state)
        elif verb in {"block", "unblock", "withdraw"}:
            work.confirm(body, row.active_version or 0)
            if verb == "withdraw":
                row.withdrawn = True
            else:
                row.blocked = verb == "block"
            result["state"] = verb
        else:
            if not latest or latest.state != "validated" or not switches.enabled or not switches.zodiac:
                work.invalid()
            work.confirm(body, number)
            if (
                row.blocked
                or (row.withdrawn and verb != "restore")
                or (verb == "restore" and not row.withdrawn)
            ):
                work.invalid()
            if (day < today) != (verb == "repair") or day > today + timedelta(days=1):
                work.invalid()
            if row.active_version and verb == "publish" and not row.withdrawn:
                work.invalid()
            fields = await validate_content(
                latest.content, day, sign, await session.get(StarSkySnapshot, latest.snapshot_id), cache, session
            )
            if fields:
                work.invalid()
            if verb == "restore":
                row.withdrawn = False
            if day > today:
                session.add(
                    StarTask(
                        task_key="approved:" + oid,
                        kind="public",
                        business_date=day,
                        sign=sign,
                        status="success",
                        operation_id=oid,
                        versions={
                            "automatic": True,
                            "candidate": number,
                            "references": {
                                "day_revision": row.revision + 1,
                                "switch_revision": switches.revision,
                            },
                        },
                    )
                )
                result.update(state="scheduled", effective_at=f"{day}T00:00:00+08:00")
            else:
                await publish.switch_version(session, row, latest, oid, clock)
                result.update(state="published", effective_at=clock().astimezone(rt.SHANGHAI).isoformat())
        row.revision += 1
        return {**result, "revision": row.revision, "version": body.target}

    return await work.commit(db, actor, action, "public", f"{day}:{sign}", body, apply, day=day, verb=verb)
