"""按不可变草稿和路径绑定的受控样本试跑。只保存元数据和实际模型尝试。"""

import json
from datetime import timezone

from fastapi import HTTPException
from sqlalchemy import select

from backend.models.daily_star import StarConfigVersion as Version
from backend.models.daily_star import StarTask, StarTaskAttempt, StarTrial
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_configuration as cfg
from backend.services import daily_star_llm as llm
from backend.services import daily_star_personal as personal
from backend.services import daily_star_prompt as prompt
from backend.services import daily_star_public as public
from backend.services import daily_star_rules as rules
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_sky as sky


def view(row):
    return {
        k: getattr(row, k)
        for k in (
            "id",
            "path",
            "draft_version",
            "sample_type",
            "passed",
            "elapsed_ms",
            "input_tokens",
            "output_tokens",
            "error_code",
            "operator_id",
            "created_at",
        )
    }


async def run(db, sessions, actor, path, body, clock, cache, send):
    if path not in {"model-public", "model-personal"}:
        raise HTTPException(404)
    route = path[6:]
    if body.value:
        cfg.bad("sample", "仅支持服务端公开或虚构样本")

    async def reserve(session, oid):
        await rt.read_switches(session, lock=True)
        state = await cfg.read(session, path, clock)
        work.matches(body.expected, state["revision"])
        work.matches(body.target, state["draft_version"])
        if not state["draft_version"]:
            cfg.bad("draft", "请先保存该路径草稿")
        value = state["draft"]
        spec = public.model_spec(
            {**value, "prompt_version": f"{path}.v{state['draft_version']}"}, await rt.read_schedule(session)
        )
        if not spec:
            cfg.bad("model", "此配置暂无可用模型组合")
        task = await llm.ensure_task(
            session,
            "trial:" + oid,
            rt.business_day(clock),
            route,
            spec,
            trial=True,
            references={"draft_version": state["draft_version"], "path": path},
        )
        task.operation_id = oid
        return {"task_id": task.id, "version": state["draft_version"], "state": "pending"}

    receipt = await work.commit(db, actor, "model.run", "model", path, body, reserve)
    tid = receipt["task_id"]
    async with sessions.begin() as session:
        current = await session.get(StarTrial, tid)
        if current:
            return {**receipt, "trial": view(current)}
        task = await session.get(StarTask, tid)
        version = task.versions["references"]["draft_version"]
        draft = await session.get(Version, (path, version))
        value = draft.value["content"]
        if route == "public":
            sample_day = task.business_date
            sample = await sky.snapshot_for_day(session, sample_day)
            if sample.status != "ready":
                cfg.bad("sky", "公开试跑天象暂不可用")
            messages = public.public_messages(
                sample_day, "aries", sample, rules.match(sample, "aries"), "试跑公开人设", value["prompt"]
            )
            session.expunge(sample)
            validate = lambda payload: public.validate_public(payload, sample_day, "aries", sample)
        else:
            topic = "虚构样例：练习画画"
            instruction = "仅返回 JSON 对象，greeting 字段为一句温和问候。"
            messages = [
                {
                    "role": "system",
                    "content": instruction
                    + prompt.render(
                        value["prompt"], {"persona": "虚构的小梦", "topic": topic, "constraints": instruction}
                    ),
                },
                {"role": "user", "content": json.dumps({"topic": topic}, ensure_ascii=False)},
            ]
            validate = personal.validate

    async def accepted(session, task, payload):
        return True

    try:
        status = await llm.run_task(sessions, tid, messages, validate, accepted, send=send, cache=cache)
    except llm.ProviderUnavailable:
        status = "failed"
        async with sessions.begin() as session:
            task = await session.get(StarTask, tid, with_for_update=True)
            task.status, task.error_code = "failed", "configuration"
    if status == "running":
        return receipt
    async with sessions.begin() as session:
        task = await session.get(StarTask, tid, with_for_update=True)
        row = await session.get(StarTrial, tid)
        if row is None:
            attempts = list(
                await session.scalars(select(StarTaskAttempt).where(StarTaskAttempt.task_id == tid))
            )

            def total(field):
                values = [getattr(a, field) for a in attempts]
                return sum(values) if values and all(i is not None for i in values) else None

            row = StarTrial(
                id=tid,
                path=path,
                draft_version=version,
                sample_type="public" if route == "public" else "fictional",
                passed=status == "success",
                elapsed_ms=total("elapsed_ms") or 0,
                input_tokens=total("input_tokens"),
                output_tokens=total("output_tokens"),
                error_code=task.error_code,
                operator_id=actor.id,
            )
            session.add(row)
            await session.flush()
        return {**receipt, "state": status, "trial": view(row)}
