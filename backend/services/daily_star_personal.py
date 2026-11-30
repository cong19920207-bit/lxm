"""本人当日寄语由单独的私有请求发起。模型只接收允许的主题标签。"""

import hmac
import json
from datetime import date
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from backend.config import get_jwt_secret
from backend.models.daily_star import StarTask, StarTaskAttempt
from backend.models.daily_star_private import StarPersonalMessage
from backend.services import daily_star_account as account
from backend.services import daily_star_eligibility as eligibility
from backend.services import daily_star_llm as llm
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_prompt import render
from backend.services.daily_star_public import model_spec, public_persona


class Visit(account.BoundRequest):
    page_date: date


class PersonalCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    greeting: str = Field(min_length=1, max_length=160)


def validate(raw):
    return PersonalCopy.model_validate(raw).model_dump()


def task_key(uid, day):
    identity = f"daily-star:personal:{day}:{uid}".encode()
    return "personal:" + hmac.new(get_jwt_secret().encode(), identity, sha256).hexdigest()


async def read(db, uid, clock):
    generation = await account.owner_state(db, uid, "personal.read")
    day = rt.business_day(clock)
    row = await db.get(StarPersonalMessage, (uid, day))
    result = {"account_id": uid, "generation": generation, "date": str(day), "state": "none"}
    if row and row.status == "generated" and row.body:
        result.update(state="ready", greeting=row.body)
    elif row and row.status == "running":
        result["state"] = "running"
    return result


async def usage(db, task_id, row):
    await db.flush()
    attempts = list(
        await db.scalars(
            select(StarTaskAttempt)
            .where(StarTaskAttempt.task_id == task_id, StarTaskAttempt.finished_at.is_not(None))
            .order_by(StarTaskAttempt.attempt)
        )
    )
    if not attempts:
        return
    for attr in ("elapsed_ms", "input_tokens", "output_tokens"):
        vals = [getattr(a, attr) for a in attempts]
        setattr(row, attr, sum(vals) if all(v is not None for v in vals) else None)
    row.model_version = attempts[-1].actual_model or row.model_version


async def visit(sessions, uid, body, *, clock, cache, send=llm.request_once, qualify=eligibility.check):
    async with sessions.begin() as db:
        await account.owner_state(db, uid, "personal.generate", request=body, lock=True)
        day = rt.business_day(clock)
        if body.page_date != day:
            raise rt.StarGateError(rt.ERR_STAR_STALE)
        row = await db.get(StarPersonalMessage, (uid, day), with_for_update=True)
        if row and row.status in {"generated", "fallback", "expired"}:
            return await read(db, uid, clock)
        decision = await qualify(db, uid, clock)
        if not decision.qualified:
            return {"account_id": uid, "date": str(day), "generation": body.generation, "state": "none"}
        switches = await rt.read_switches(db, lock=True)
        settings = await rt.model_settings("personal", db) or {}
        spec = model_spec(settings, await rt.read_schedule(db))
        refs = {"generation": body.generation, "switch_revision": switches.revision}
        task = await llm.ensure_task(db, task_key(uid, day), day, "personal", spec, references=refs)
        if task.versions["references"] != refs:
            return {"account_id": uid, "date": str(day), "generation": body.generation, "state": "none"}
        tid = task.id
        if row is None:
            task.versions = {**task.versions, "prompt": str(settings.get("prompt", ""))}
            row = StarPersonalMessage(
                user_id=uid,
                business_date=day,
                status="running",
                attempt_id=tid,
                model_version=spec.model if spec else None,
                prompt_version=spec.prompt_version if spec else None,
            )
            db.add(row)
        if not task.versions.get("model"):
            task.status, task.error_code, row.status = "failed", "configuration", "fallback"
            task.versions = {**task.versions, "fallback": True}
            return {"account_id": uid, "date": str(day), "generation": body.generation, "state": "none"}
        persona = await public_persona(cache, db)
        instructions = "输出 JSON 对象，仅含 greeting 一句。结合可用的日常主题，温和问候；无主题时自然问好。不可编造共同经历或作确定预测。"
        resolved = render(
            task.versions["prompt"],
            {"topic": decision.topic, "persona": persona, "constraints": instructions},
        )
        messages = [
            {"role": "system", "content": "\n".join((instructions, persona, resolved))},
            {"role": "user", "content": json.dumps({"topic": decision.topic}, ensure_ascii=False)},
        ]

    async def preflight(db):
        try:
            await account.owner_state(db, uid, "personal.generate", request=body, lock=True)
        except rt.StarGateError:
            return False
        current = await db.get(StarPersonalMessage, (uid, day), with_for_update=True)
        switches = await rt.read_switches(db, lock=True)
        return bool(
            current
            and current.status == "running"
            and current.attempt_id == tid
            and rt.business_day(clock) == day
            and switches.revision == refs["switch_revision"]
        )

    async def accept(db, task, payload):
        try:
            await account.owner_state(db, uid, "personal.generate", request=body, lock=True)
        except rt.StarGateError:
            return False
        current = await db.get(StarPersonalMessage, (uid, day), with_for_update=True, populate_existing=True)
        latest = await rt.read_switches(db, lock=True)
        if not current or current.attempt_id != tid:
            return False
        if day != rt.business_day(clock):
            await usage(db, tid, current)
            if current.status == "running":
                current.status = "expired"
            return False
        if current.status != "running" or latest.revision != refs["switch_revision"]:
            return False
        await usage(db, tid, current)
        current.body, current.status = payload["greeting"], "generated"
        return True

    try:
        state = await llm.run_task(
            sessions, tid, messages, validate, accept, send=send, cache=cache, preflight=preflight
        )
    except llm.ProviderUnavailable:
        state = "failed"
        async with sessions.begin() as db:
            task = await db.get(StarTask, tid, with_for_update=True)
            if task.status == "pending":
                task.status, task.error_code = "failed", "configuration"
    async with sessions.begin() as db:
        generation = await account.owner_state(db, uid, "personal.read", lock=True)
        if day != rt.business_day(clock) or generation != body.generation:
            return {
                "account_id": uid,
                "generation": generation,
                "date": str(rt.business_day(clock)),
                "state": "none",
            }
        current = await db.get(StarPersonalMessage, (uid, day), with_for_update=True)
        if (
            current
            and current.attempt_id == tid
            and current.status == "running"
            and state in {"failed", "stale"}
        ):
            current.status = "fallback"
            task = await db.get(StarTask, tid, with_for_update=True)
            task.versions = {**task.versions, "fallback": True}
            await usage(db, tid, current)
        return await read(db, uid, clock)
