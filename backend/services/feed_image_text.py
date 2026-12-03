"""配图文本阶段。每次传输前持久化预算，成功回执与阶段收尾分开落库。"""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy.exc import SQLAlchemyError

from backend.constants.feed_image_prompts import PURPOSES
from backend.models.feed_image_trace import FeedImageAttempt, FeedImageStage
from backend.services import feed_image_trace as trace
from backend.services.feed_image_plan import FramingLanguageError
from backend.utils.deepseek_client import DeepSeekError, deepseek_client

BUDGET = {"route": 2, "extract": 4}
TIMEOUT = 90


@dataclass
class StageOutcome:
    status: str
    result: dict | None = None


@dataclass
class Dispatch:
    number: int
    snapshot: dict
    request: dict


def messages(snapshot):
    return [{"role": "system", "content": snapshot["prompt"]},
            {"role": "user", "content": json.dumps(snapshot["inputs"], ensure_ascii=False)}]


async def _next(db, batch_id, name, supplied):
    batch = await trace.lock_batch(db, batch_id, require_open=False)
    stage = await db.get(FeedImageStage, (batch_id, name), with_for_update=True)
    if stage is not None and stage.ended_at is not None:
        return StageOutcome(stage.status, stage.result)
    if batch.closed_at is not None:
        return StageOutcome("closed")
    if stage is None:
        purpose = supplied["purpose"]
        if purpose not in PURPOSES or (name == "route") != (purpose == "route"):
            raise ValueError("配置用途与文本阶段不匹配")
        if supplied["source"] != ("active" if batch.kind == "formal" else "draft"):
            raise ValueError("配置来源与批次不匹配")
        stage = await trace.fix_stage(db, batch_id, name, supplied)
    now = datetime.utcnow()
    last = await db.get(FeedImageAttempt, (batch_id, name, stage.attempts)) if stage.attempts else None
    if last is not None and last.status == "accepted":
        result = json.loads(last.response)["result"]
        await trace.finish_stage(db, batch_id, name, result)
        return StageOutcome("success", result)
    if last is not None and last.status == "sending":
        if now < last.started_at + timedelta(seconds=TIMEOUT):
            return StageOutcome("running")
        # 进程中断的已预留尝试仍占一次预算，避免未知请求被重复提交。
        last.status, last.ended_at = "unconfirmed", now
    if stage.attempts >= BUDGET[name]:
        result = {"last_error": last.status, "attempts": stage.attempts}
        if last.status == "invalid" and last.response:
            reason = json.loads(last.response).get("validation_error")
            if reason:
                result["validation_error"] = reason
        await trace.finish_stage(db, batch_id, name, result, status="exhausted")
        return StageOutcome("exhausted", result)
    request = {"model": stage.snapshot["model"], "messages": messages(stage.snapshot),
               "temperature": 0.7, "stream": False}
    stage.attempts += 1
    stage.status = "running"
    db.add(FeedImageAttempt(batch_id=batch_id, stage=name, number=stage.attempts, request=request,
                            status="sending", started_at=now))
    return Dispatch(stage.attempts, stage.snapshot, request)


async def _receive(dispatch, validate):
    started = time.monotonic()
    raw = None
    validation_error = None
    try:
        raw = await asyncio.wait_for(deepseek_client.chat_sync(
            dispatch.request["messages"], model=dispatch.request["model"], timeout=TIMEOUT,
            max_retries=0), timeout=TIMEOUT)
    except (TimeoutError, httpx.TimeoutException):
        status, result = "timeout", None
    except DeepSeekError as exc:
        status = "timeout" if isinstance(exc.__cause__, httpx.TimeoutException) else "request_failed"
        result = None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        status, result = "request_failed", None
    else:
        if not isinstance(raw, str) or not raw.strip():
            status, result = "empty", None
        else:
            try:
                result = validate(raw, dispatch.snapshot)
                status = "accepted"
            except (ValueError, TypeError, KeyError) as exc:
                status, result = "invalid", None
                if isinstance(exc, FramingLanguageError):
                    validation_error = str(exc)
    response = {"raw": raw, "result": result}
    if validation_error:
        response["validation_error"] = validation_error
    return status, json.dumps(response, ensure_ascii=False), round((time.monotonic()-started)*1000)


async def _save_receipt(sessions, batch_id, name, number, receipt):
    async with sessions.begin() as db:
        await trace.lock_batch(db, batch_id)
        row = await db.get(FeedImageAttempt, (batch_id, name, number), with_for_update=True)
        if row.status == "sending":
            row.status, row.response, row.elapsed_ms = receipt
            row.ended_at = datetime.utcnow()


async def mark_save_failure(sessions, batch_id, at):
    try:
        async with sessions.begin() as db:
            batch = await trace.lock_batch(db, batch_id, require_open=False)
            if batch.closed_at is None:
                batch.status, batch.resume_at = "save_failed", at
    except SQLAlchemyError:
        # 数据库整体不可用时，已持久化批次仍由恢复扫描发现。
        pass


async def run_text(sessions, batch_id, name, snapshot, validate):
    if name not in BUDGET:
        raise ValueError("无效文本阶段")
    try:
        while True:
            async with sessions.begin() as db:
                action = await _next(db, batch_id, name, snapshot)
            if isinstance(action, StageOutcome):
                return action
            receipt = await _receive(action, validate)
            try:
                await _save_receipt(sessions, batch_id, name, action.number, receipt)
            except SQLAlchemyError:
                # 数据库瞬断时重存同一回执，不重新触发 HTTP 调用。
                await _save_receipt(sessions, batch_id, name, action.number, receipt)
    except SQLAlchemyError:
        await mark_save_failure(sessions, batch_id, name + "_save")
        return StageOutcome("save_failed")
