"""两个后台入口共享的重试预览、持久队列与逐项回执。"""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from backend.models.daily_star import StarTask
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_editor as editor
from backend.services import daily_star_llm as llm
from backend.services import daily_star_public as public
from backend.services import daily_star_runtime as rt


async def preview(db, actor, day, sign, mode, clock):
    if mode not in {"retry", "generate"}:
        work.invalid()
    action = "task.retry" if mode == "retry" else "content.generate"
    if not sec.allowed(actor.role, action):
        raise HTTPException(403)
    today = rt.business_day(clock)
    switches = await rt.read_switches(db)
    previous = list(
        await db.scalars(
            select(StarTask)
            .where(StarTask.kind == "admin.public", StarTask.business_date == day)
            .order_by(StarTask.started_at, StarTask.id)
        )
    )
    queued = {t.sign for t in previous if t.status in {"pending", "running"}}
    recent = {t.sign: t.id for t in previous}
    result = []
    for row in await editor.rows(db, day, today):
        if sign and row["sign"] != sign:
            continue
        reason = None
        if not switches.enabled or not switches.zodiac:
            reason = "closed"
        elif day not in (today, today + timedelta(days=1)):
            reason = "expired"
        elif row["blocked"] or row["withdrawn"]:
            reason = "restricted"
        elif row["front"] == "formal":
            reason = "formal"
        elif row["sign"] in queued or row["task_state"] in {"running", "pending"}:
            reason = "running"
        elif (
            mode == "retry"
            and row["task_state"] != "failed"
            and (row["front"] != "fallback" or actor.role == "tech_ops")
        ):
            reason = "not_failed"
        result.append(
            {
                **row,
                "eligible": reason is None,
                "reason": reason,
                "reference": f"{row['revision']}:{row['latest_version']}:{row['task_id'] or 'none'}:{recent.get(row['sign'], 'none')}",
            }
        )
    if not result:
        work.invalid()
    return result


async def submit(db, actor, day, sign, mode, body, clock):
    action = "task.retry" if mode == "retry" else "content.generate"

    async def apply(session, oid):
        switches = await rt.read_switches(session, lock=True)
        if (
            not body.confirmed
            or set(body.value) != {"references"}
            or not isinstance(body.value["references"], dict)
        ):
            work.invalid()
        items = []
        for r in await preview(session, actor, day, sign, mode, clock):
            key = r["sign"]
            reason = r["reason"]
            if body.value["references"].get(key) != r["reference"]:
                reason = reason or "changed"
            item = {
                "sign": key,
                "target_task_id": r["task_id"],
                "date": str(day),
                "version": r["latest_version"],
            }
            if reason:
                items.append({**item, "state": "skipped", "reason": reason})
                continue
            job = StarTask(
                task_key=f"admin:{oid}:{key}",
                kind="admin.public",
                business_date=day,
                sign=key,
                status="pending",
                operation_id=oid,
                versions={
                    "switch_revision": switches.revision,
                    "day_revision": r["revision"],
                    "auto_fill": r["front"] == "fallback",
                },
            )
            session.add(job)
            await session.flush()
            items.append({**item, "state": "pending", "job_id": job.id})
        return {"items": items, "date": str(day), "mode": mode}

    return await work.commit(db, actor, action, "task", f"{day}:{sign or 'all'}", body, apply, day=day)


async def process(sessions, *, clock=rt.utc_now, cache=None, send=llm.request_once, operation_id=None):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with sessions.begin() as db:
        query = select(StarTask.id).where(
            StarTask.kind == "admin.public", StarTask.status.in_(("pending", "running"))
        )
        ids = list(
            await db.scalars(query.where(StarTask.operation_id == operation_id) if operation_id else query)
        )
    for job_id in ids:
        async with sessions.begin() as db:
            switches = await rt.read_switches(db, lock=True)
            job = await db.get(StarTask, job_id, with_for_update=True)
            if job.status not in {"pending", "running"} or (
                job.status == "running" and job.started_at and now - job.started_at < timedelta(minutes=10)
            ):
                continue
            row = await public.lock_day(db, job.business_date, job.sign)
            try:
                rt.check_job(
                    switches,
                    "public.retry",
                    job.business_date,
                    switch_revision=job.versions["switch_revision"],
                    versions_match=row.revision == job.versions["day_revision"],
                    blocked=row.blocked,
                    withdrawn=row.withdrawn,
                    clock=clock,
                )
            except rt.StarGateError:
                job.status, job.error_code = "skipped", "stale"
                continue
            day, sign, auto = job.business_date, job.sign, job.versions["auto_fill"]
            fence = (job.versions["switch_revision"], job.versions["day_revision"])
            job.status, job.started_at = "running", now
        try:
            result = await public.generate_one(
                sessions,
                day,
                sign,
                clock=clock,
                cache=cache,
                send=send,
                request_key=job_id,
                automatic=auto,
                expected=fence,
            )
        except Exception:
            result = {"state": "failed"}
        async with sessions.begin() as db:
            job = await db.get(StarTask, job_id, with_for_update=True)
            state = result["state"]
            job.status = (
                "success"
                if state == "candidate"
                else "running"
                if state == "running"
                else "skipped"
                if state in {"skipped", "stale"}
                else "failed"
            )
            job.versions = {
                **job.versions,
                "result": {k: result[k] for k in ("state", "task_id", "version", "kind") if k in result},
            }
            if job.status != "running":
                job.finished_at = datetime.now(timezone.utc).replace(tzinfo=None)
