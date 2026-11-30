"""在同一北京时间业务日键下恢复预生成并处理当天的公开版本。"""

from datetime import datetime, time, timedelta

from sqlalchemy import select

from backend.models.daily_star import StarPublicVersion, StarTask
from backend.services import daily_star_llm as llm
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_public import generate_one
from backend.services.daily_star_publish import publish_task
from backend.services.daily_star_sky import SIGNS


def next_run(schedule, clock=rt.utc_now):
    local = clock().astimezone(rt.SHANGHAI)
    at = datetime.combine(local.date(), time.fromisoformat(schedule.pregenerate_at), rt.SHANGHAI)
    if at <= local:
        at += timedelta(days=1)
    return at


async def tick(sessions, *, clock=rt.utc_now, send=llm.request_once, cache=None):
    from backend.services.daily_star_admin_retry import process

    await process(sessions, clock=clock, send=send, cache=cache)
    local = clock().astimezone(rt.SHANGHAI)
    day, tomorrow = local.date(), local.date() + timedelta(days=1)
    key = f"public.schedule:{tomorrow}"
    async with sessions.begin() as db:
        switches = await rt.read_switches(db, lock=True)
        if not switches.enabled or not switches.zodiac:
            return
        schedule = await rt.read_schedule(db)
        batch = await db.scalar(select(StarTask).where(StarTask.task_key == key).with_for_update())
        due = local.time() >= time.fromisoformat(schedule.pregenerate_at)
        if batch is None and due:
            batch = StarTask(
                task_key=key,
                kind="public.schedule",
                business_date=tomorrow,
                status="running",
                versions={"pregenerate_at": schedule.pregenerate_at},
                started_at=local.astimezone(rt.timezone.utc).replace(tzinfo=None),
            )
            db.add(batch)
            await db.flush()
        run_batch = batch is not None and batch.status != "success"
        batch_id = batch.id if batch is not None else None
        pending = await db.scalars(
            select(StarTask.id)
            .join(
                StarPublicVersion,
                (
                    (StarPublicVersion.business_date == StarTask.business_date)
                    & (StarPublicVersion.sign == StarTask.sign)
                    & (StarPublicVersion.version == StarTask.versions["candidate"].as_integer())
                ),
            )
            .where(
                StarPublicVersion.state == "validated",
                StarTask.kind == "public",
                StarTask.business_date == day,
            )
            .order_by(StarPublicVersion.sign, StarPublicVersion.version)
        )
        to_publish = list(pending)
    for task_id in to_publish:
        await publish_task(sessions, task_id, clock=clock)
    if not run_batch:
        return
    finished = True
    for sign in SIGNS:
        result = await generate_one(sessions, tomorrow, sign, clock=clock, send=send, cache=cache)
        if result["state"] in {"running", "skipped"}:
            finished = False
    if finished:
        async with sessions.begin() as db:
            batch = await db.get(StarTask, batch_id, with_for_update=True)
            batch.status = "success"
            batch.finished_at = clock().astimezone(rt.timezone.utc).replace(tzinfo=None)
