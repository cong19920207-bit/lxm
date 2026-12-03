"""一次提交后消费同步回执或原任务结果，逐项转存并按原批次收尾。"""

import asyncio
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from backend.models.feed_image_trace import FeedImageItem, FeedImageRequest, FeedImageStage
from backend.services import feed_image_trace as trace
from backend.services.feed_image_plan import FramingLanguageError
from backend.services.feed_image_text import StageOutcome, mark_save_failure


@dataclass
class ProviderResult:
    terminal: bool
    items: list[dict] = field(default_factory=list)
    usage_status: str = "not_provided"
    usage_value: float | None = None
    usage_unit: str | None = None
    error: str | None = None
    receipt: dict = field(default_factory=dict)


class ProviderConfigurationError(ValueError):
    pass


class ImageProvider(Protocol):
    def prepare(self, inputs: dict, plan: dict) -> dict: ...
    def slot(self) -> AbstractAsyncContextManager: ...
    async def submit(self, payload: dict) -> ProviderResult | str | None: ...


async def _submit(sessions, bid, provider, clock):
    async with provider.slot():
        async with sessions.begin() as db:
            batch = await trace.lock_batch(db, bid)
            req = await db.get(FeedImageRequest, bid, with_for_update=True)
            if req.status != "prepared":
                return
            configuration = getattr(provider, "configuration", None)
            if configuration and not configuration().get("configured"):
                batch.status, batch.resume_at = "running", "awaiting_provider"
                return StageOutcome("awaiting_provider")
            req.first_submit_at = clock()
            req.deadline = req.first_submit_at + timedelta(minutes=15)
            deadline = req.deadline
            req.status, payload = "submitting", req.payload
            stage = await db.get(FeedImageStage, (bid, "image"))
            stage.status = "running"
        try:
            reply = await asyncio.wait_for(provider.submit(payload), timeout=max(0, (deadline-clock()).total_seconds()))
        except Exception:
            reply = None
        observed = clock()
        for attempt in range(2):
            try:
                if isinstance(reply, ProviderResult):
                    await _save_response(sessions, bid, reply, observed)
                else:
                    await _save_task_id(sessions, bid, reply)
                return
            except SQLAlchemyError:
                if attempt:
                    raise


async def _save_response(sessions, bid, reply, observed):
    async with sessions.begin() as db:
        batch = await trace.lock_batch(db, bid, require_open=False)
        req = await db.get(FeedImageRequest, bid, with_for_update=True)
        if batch.closed_at or req.terminal_at or req.status in ("deadline", "finished") or observed >= req.deadline:
            return
        if reply.terminal:
            req.terminal_at = observed
            req.status = "terminal_failed" if reply.error else "terminal"
        elif not req.task_id:
            req.status = "unconfirmed"
        if reply.items or reply.terminal:
            req.returned = reply.items
        await trace.set_usage(db, bid, reply.usage_status, reply.usage_value, reply.usage_unit)
        stage = await db.get(FeedImageStage, (bid, "image"))
        facts = dict(stage.result or {})
        if reply.receipt:
            facts["provider_receipt"] = trace.safe_fields(reply.receipt)
        if reply.error:
            facts["provider_error"] = trace.safe_fields(reply.error)
            if reply.terminal:
                stage.status = "provider_failed"
        stage.result = facts


async def _save_task_id(sessions, bid, task_id):
    async with sessions.begin() as db:
        batch = await trace.lock_batch(db, bid, require_open=False)
        req = await db.get(FeedImageRequest, bid, with_for_update=True)
        if batch.closed_at is None and req.status == "submitting":
            req.task_id = task_id
            req.status = "pending" if task_id else "unconfirmed"


async def _finish(db, req, batch, expired):
    items = list(await db.scalars(select(FeedImageItem).where(FeedImageItem.batch_id == batch.id)
                                  .order_by(FeedImageItem.position)))
    good = [item.url for item in items if item.status == "stored"]
    target = batch.inputs["target"]
    if expired:
        outcome = "provider_unconfirmed"
    elif not good:
        outcome = "images_failed"
    else:
        outcome = "complete" if len(good) >= target else "partial"
    result = {"outcome": outcome, "target": target, "returned": len(req.returned) if req.returned is not None else None,
              "successful": len(good), "urls": good}
    stage = await db.get(FeedImageStage, (batch.id, "image"))
    for key in ("provider_error", "provider_receipt"):
        if stage.result and key in stage.result:
            result[key] = stage.result[key]
    if req.returned is not None:
        req.returned = trace.safe_fields(req.returned)
    req.status = "deadline" if expired else "finished"
    await db.flush()
    await trace.finish_stage(db, batch.id, "image", result)
    return StageOutcome("success", result)


async def run_images(sessions, bid, provider: ImageProvider | None, transfer, *, clock=datetime.utcnow):
    try:
        async with sessions.begin() as db:
            batch = await trace.lock_batch(db, bid, require_open=False)
            stage = await db.get(FeedImageStage, (bid,"image"))
            if stage and stage.ended_at:
                return StageOutcome(stage.status, stage.result)
            if batch.closed_at or batch.kind not in ("formal", "image_debug"):
                return StageOutcome("closed")
            req = await db.get(FeedImageRequest, bid)
            if batch.inputs.get("image_run") in ("debug", "retry"):
                if req is None:
                    raise trace.TraceConflict("图片操作缺少受理时冻结的请求")
            else:
                extraction = await db.get(FeedImageStage, (bid,"extract"))
                if not extraction or extraction.status != "success":
                    return StageOutcome("waiting_extraction")
            if provider is None and (req is None or req.status == "prepared"):
                batch.status = "running"
                batch.resume_at = "awaiting_provider"
                return StageOutcome("awaiting_provider")
            if batch.resume_at in ("awaiting_provider", "image_save"):
                batch.status, batch.resume_at = "running", None
            if req is None:
                inputs = {**batch.inputs, "image_type": batch.image_type, "branch": batch.branch}
                try:
                    prepare = getattr(provider, "prepare_for_batch", None)
                    payload = (await prepare(db, inputs, extraction.result) if prepare
                               else provider.prepare(inputs, extraction.result))
                    payload = trace.safe_fields(payload)
                except FramingLanguageError as exc:
                    # 旧批次的提炼回执已冻结。另存提交前校验结果，不创建供应商请求。
                    result = {"validation_error": str(exc)}
                    await trace.fix_stage(db, bid, "image", {"source_stage": "extract"})
                    await trace.finish_stage(db, bid, "image", result, status="invalid_plan")
                    return StageOutcome("invalid_plan", result)
                except ProviderConfigurationError:
                    batch.status, batch.resume_at = "running", "awaiting_provider"
                    return StageOutcome("awaiting_provider")
                await trace.fix_stage(db, bid, "image", payload)
                req = await trace.fix_request(db, bid, payload)
            prepared = req.status == "prepared"
        if prepared:
            parked = await _submit(sessions, bid, provider, clock)
            if parked:
                return parked
        async with sessions.begin() as db:
            batch = await trace.lock_batch(db, bid, require_open=False)
            req = await db.get(FeedImageRequest, bid, with_for_update=True)
            if batch.closed_at or req.status in ("deadline","finished"):
                stage = await db.get(FeedImageStage,(bid,"image"))
                return StageOutcome("success", stage.result)
            if req.terminal_at is None and clock() >= req.deadline:
                return await _finish(db, req, batch, True)
            task_id, terminal, items = req.task_id, req.terminal_at is not None, req.returned or []
            post_id, deadline = batch.post_id, req.deadline
        if not terminal:
            query = getattr(provider, "query", None)
            if not task_id or query is None:
                return StageOutcome("pending")
            try:
                update = await asyncio.wait_for(query(task_id), timeout=max(0, (deadline-clock()).total_seconds()))
            except Exception:
                if clock() >= deadline:
                    async with sessions.begin() as db:
                        batch = await trace.lock_batch(db, bid)
                        req = await db.get(FeedImageRequest, bid, with_for_update=True)
                        return await _finish(db, req, batch, True)
                return StageOutcome("pending")
            await _save_response(sessions, bid, update, clock())
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db, bid, require_open=False)
                req = await db.get(FeedImageRequest, bid, with_for_update=True)
                if req.status in ("deadline","finished") or batch.closed_at:
                    stage = await db.get(FeedImageStage,(bid,"image"))
                    return StageOutcome("success", stage.result)
                if req.terminal_at is None and clock() >= req.deadline:
                    return await _finish(db, req, batch, True)
                items, terminal = req.returned or [], req.terminal_at is not None
        for position, item in enumerate(items, 1):
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db, bid)
                req = await db.get(FeedImageRequest, bid, with_for_update=True)
                if req.status in ("deadline","finished"):
                    break
                if not terminal and clock() >= req.deadline:
                    return await _finish(db, req, batch, True)
                if await db.get(FeedImageItem, (bid,position)):
                    continue
            url = None
            status = "provider_failed"
            if item.get("url") and not item.get("error"):
                key = f"lxm/posts/{post_id}/{bid}/{position:02d}.webp"
                status, url = await transfer(item["url"], key)
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db, bid)
                req = await db.get(FeedImageRequest, bid, with_for_update=True)
                if req.status in ("deadline","finished"):
                    break
                if not terminal and clock() >= req.deadline:
                    return await _finish(db, req, batch, True)
                await trace.add_image(db, bid, position, provider_id=item.get("id"), status=status,
                                      url=url, detail=trace.safe_fields(item))
        if terminal:
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db, bid)
                req = await db.get(FeedImageRequest,bid,with_for_update=True)
                return await _finish(db, req, batch, False)
        return StageOutcome("pending")
    except SQLAlchemyError:
        await mark_save_failure(sessions, bid, "image_save")
        return StageOutcome("save_failed")
