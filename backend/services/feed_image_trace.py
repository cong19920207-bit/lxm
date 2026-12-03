"""朋友圈配图仓储。写操作使用调用方事务，以批次行串行化阶段写入和收尾。"""

import re
from copy import deepcopy
from datetime import datetime
from math import isfinite
from uuid import uuid4
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.feed_image_trace import (
    FeedImageAttempt, FeedImageBatch, FeedImageItem, FeedImageOrigin, FeedImageRequest, FeedImageStage,
)


_CREDENTIALS = {"authorization","accesskey","accesskeyid","secretkey","accesskeysecret","signature",
                "signaturenonce","token","apikey","xamzsignature","xosssignature","securitytoken",
                "xamzcredential","xamzsecuritytoken","ossaccesskeyid","credential","secret","accesstoken",
                "refreshtoken","secretaccesskey","xosscredential","xtossignature","xtoscredential","xtossecuritytoken"}
_URL_IN_TEXT = re.compile(r"""https?://(?:(?!https?://)[^\s<>"'])+""", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[，。；！？、（）【】].*|[.,;!)}\]]+$")


def _secret(key):
    return key.lower().replace("-", "").replace("_", "") in _CREDENTIALS


def _unsigned_url(match):
    token = match.group()
    if "?" not in token and "@" not in token:
        return token
    try:
        parts = urlsplit(token)
    except ValueError:
        return "[无效链接]"
    fields = parts.query.split("&")
    retained = [field for field in fields if not _secret(unquote_plus(field.partition("=")[0]))]
    if len(retained) == len(fields) and parts.username is None:
        return token
    # 独立 URL 和含 URL 的错误消息共用此路径。只移走鉴权参数，保留业务字段的原始编码及句尾。
    tail = _SENTENCE_END.search(fields[-1]) if fields[-1] not in retained else None
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, host, parts.path, "&".join(retained), "")) + (tail.group() if tail else "")


def safe_fields(value):
    if isinstance(value, dict):
        return {k: safe_fields(v) for k,v in value.items() if not _secret(k)}
    if isinstance(value, list):
        return [safe_fields(v) for v in value]
    if isinstance(value, str) and "://" in value:
        return _URL_IN_TEXT.sub(_unsigned_url, value)
    return value


class TraceConflict(ValueError):
    """固定事实、批次归属或生命周期不允许本次写入。"""


async def create_batch(db: AsyncSession, post_id: int, *, entry: str, body_source: str,
                       inputs: dict, actor=None, kind="formal", source_batch_id=None, batch_id=None):
    image_run = inputs.get("image_run")
    if (kind not in ("formal", "trial", "image_debug")
            or (kind == "formal" and bool(source_batch_id) != (image_run in ("retry", "pipeline_retry")))
            or (kind == "image_debug" and (not source_batch_id or image_run != "debug"))):
        raise TraceConflict("无效批次来源")
    if source_batch_id is not None:
        source = await db.get(FeedImageBatch, source_batch_id)
        if not source or source.post_id != post_id or source.kind != "formal":
            raise TraceConflict("来源批次与目标帖子不匹配")
    row = FeedImageBatch(id=batch_id or str(uuid4()), post_id=post_id, kind=kind, entry=entry,
                         body_source=body_source, inputs=deepcopy(inputs), actor=actor,
                         source_batch_id=source_batch_id)
    db.add(row)
    await db.flush()
    return row


async def save_origin(db, post_id, entry, body_source, reason, facts, request_key=None):
    row = FeedImageOrigin(post_id=post_id, entry=entry, body_source=body_source, reason=reason,
                          facts=deepcopy(facts), request_key=request_key)
    db.add(row)
    await db.flush()
    return row


async def lock_batch(db, batch_id, *, require_open=True):
    lock_name = db.info.get("feed_image_lock")
    if lock_name and not await db.scalar(select(func.is_used_lock(lock_name) == func.connection_id())):
        raise TraceConflict("批次执行连接已失去所有权")
    row = await db.get(FeedImageBatch, batch_id, with_for_update=True, populate_existing=True)
    if row is None or (require_open and row.closed_at is not None):
        raise TraceConflict("批次不存在或已收尾")
    return row


async def fix_stage(db, batch_id, name, snapshot):
    await lock_batch(db, batch_id)
    row = await db.get(FeedImageStage, (batch_id, name), with_for_update=True)
    if row is not None:
        if row.snapshot != snapshot:
            raise TraceConflict("阶段快照已固定")
        return row
    row = FeedImageStage(batch_id=batch_id, name=name, snapshot=deepcopy(snapshot))
    db.add(row)
    await db.flush()
    return row


async def finish_stage(db, batch_id, name, result, *, status="success"):
    await lock_batch(db, batch_id)
    row = await db.get(FeedImageStage, (batch_id, name), with_for_update=True)
    if row is None:
        raise TraceConflict("阶段尚未固定")
    if row.ended_at is not None:
        if row.result != result or row.status != status:
            raise TraceConflict("阶段结果已固定")
        return row
    row.result, row.status, row.ended_at = deepcopy(result), status, datetime.utcnow()
    await db.flush()
    return row


async def fix_request(db, batch_id, payload):
    batch = await lock_batch(db, batch_id)
    if batch.kind not in ("formal", "image_debug"):
        raise TraceConflict("文本试跑不允许提交图片请求")
    row = await db.get(FeedImageRequest, batch_id, with_for_update=True)
    if row is not None:
        if row.payload != payload:
            raise TraceConflict("实际请求已固定")
        return row
    row = FeedImageRequest(batch_id=batch_id, payload=safe_fields(deepcopy(payload)))
    db.add(row)
    await db.flush()
    return row


async def set_usage(db, batch_id, status, value=None, unit=None):
    await lock_batch(db, batch_id)
    if status in ("zero", "known"):
        if type(value) not in (float, int) or not isfinite(value) or value < 0 or (value == 0) != (status == "zero"):
            raise ValueError("用量与状态不一致")
    elif status not in ("not_provided", "read_failed") or value is not None:
        raise ValueError("未知用量应保留空值")
    row = await db.get(FeedImageRequest, batch_id, with_for_update=True)
    if row is None:
        raise TraceConflict("缺少实际请求")
    row.usage_status, row.usage_value, row.usage_unit = status, value, unit
    await db.flush()


async def add_image(db, batch_id, position, *, status, url=None, provider_id=None, detail=None):
    batch = await lock_batch(db, batch_id)
    if batch.kind not in ("formal", "image_debug") or position < 1 or (status == "stored" and not url):
        raise TraceConflict("无效图片项")
    req = await db.get(FeedImageRequest, batch_id)
    if req is not None and req.status in ("deadline", "finished"):
        raise TraceConflict("生图阶段已经收尾")
    row = await db.get(FeedImageItem, (batch_id, position), with_for_update=True)
    values = dict(status=status, url=url, provider_id=provider_id, detail=deepcopy(detail or {}))
    if row is not None:
        if any(getattr(row, key) != value for key, value in values.items()):
            raise TraceConflict("图片项已固定")
        return row
    row = FeedImageItem(batch_id=batch_id, position=position, **values)
    db.add(row)
    await db.flush()
    return row


async def close_batch(db, batch_id, outcome):
    row = await lock_batch(db, batch_id, require_open=False)
    if row.closed_at is None:
        row.closed_at, row.status, row.outcome, row.resume_at = datetime.utcnow(), "closed", outcome, None
        await db.flush()
    elif row.outcome != outcome:
        raise TraceConflict("已收尾批次不可改变结果")
    return row


def fields(row, *keys):
    return {key: deepcopy(getattr(row, key)) for key in keys}


async def read_batch(db, post_id, batch_id):
    batch = await db.get(FeedImageBatch, batch_id)
    if batch is None or batch.post_id != post_id:
        return None
    record = fields(batch, "id", "post_id", "kind", "source_batch_id", "actor", "entry", "body_source",
                    "inputs", "status", "outcome", "resume_at", "image_type", "branch", "created_at", "closed_at")
    stages = await db.scalars(select(FeedImageStage).where(FeedImageStage.batch_id == batch_id))
    record["stages"] = {s.name: fields(s, "snapshot", "result", "status", "attempts", "started_at", "ended_at")
                        for s in stages}
    attempts = await db.scalars(select(FeedImageAttempt).where(FeedImageAttempt.batch_id == batch_id)
                                .order_by(FeedImageAttempt.started_at, FeedImageAttempt.number))
    record["attempts"] = [fields(a, "stage", "number", "request", "status", "response", "started_at",
                                 "ended_at", "elapsed_ms") for a in attempts]
    req = await db.get(FeedImageRequest, batch_id)
    record["request"] = None
    if req is not None:
        record["request"] = fields(req, "payload", "task_id", "first_submit_at", "deadline", "status",
                                   "terminal_at", "returned")
        record["request"]["usage"] = {"status": req.usage_status, "value": req.usage_value, "unit": req.usage_unit}
    items = await db.scalars(select(FeedImageItem).where(FeedImageItem.batch_id == batch_id)
                             .order_by(FeedImageItem.position))
    record["images"] = [fields(i, "position", "provider_id", "status", "url", "detail") for i in items]
    return safe_fields(record)


async def _reused_text_stages(db, retry, formal):
    by_id = {row.id: row for row in formal}
    source = by_id.get(retry.id)
    visited = set()
    while source and source.image_run == "retry" and source.id not in visited:
        visited.add(source.id)
        source = by_id.get(source.source_batch_id)
    if source is None or source.id in visited or (source.source_batch_id and source.image_run != "pipeline_retry"):
        return None
    stages = await db.execute(select(
        FeedImageStage.name, FeedImageStage.status, FeedImageStage.result,
        FeedImageStage.snapshot["model"].as_string().label("model"),
    ).where(FeedImageStage.batch_id == source.id, FeedImageStage.name.in_(("route", "extract"))))
    return {"batch_id": source.id, "pipeline_retry": source.image_run == "pipeline_retry", "stages": {
        row.name: safe_fields({"status": row.status, "model": row.model, "result": row.result}) for row in stages
    }}


async def post_history(db, post_id, *, selected=None):
    rows = (await db.execute(select(
        FeedImageBatch.id, FeedImageBatch.kind, FeedImageBatch.source_batch_id, FeedImageBatch.closed_at, FeedImageBatch.outcome,
        FeedImageBatch.inputs["image_run"].as_string().label("image_run"),
    ).where(FeedImageBatch.post_id == post_id).order_by(FeedImageBatch.created_at.desc(), FeedImageBatch.id.desc()))).all()
    origin = await db.get(FeedImageOrigin, post_id)
    formal = [r for r in rows if r.kind == "formal"]
    reused_text = None
    if selected and selected.kind == "formal" and selected.inputs.get("image_run") == "retry":
        reused_text = await _reused_text_stages(db, selected, formal)
    totals = {"manual_retries": sum(r.image_run in ("retry", "pipeline_retry") for r in formal),
              "failed_batches": sum(r.closed_at is not None and r.outcome == "images_failed" for r in formal)}
    return {"formal": [r.id for r in formal], "trial": [r.id for r in rows if r.kind == "trial"],
            "formal_totals": totals if origin or formal else None, "reused_text": reused_text,
            "image_debugs": [r.id for r in rows if r.kind == "image_debug"],
            "origin": fields(origin, "entry", "body_source", "reason", "facts") if origin else None,
            "record_state": "formal" if formal else ("origin_only" if origin else "no_history")}
