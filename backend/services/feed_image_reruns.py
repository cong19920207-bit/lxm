"""从正式记录发起一次图片请求。受理、冻结输入及变更当前批次共用调用方事务。"""

from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import false, select, update

from backend.models.feed_image_trace import FeedImageBatch, FeedImageItem, FeedImageOrigin, FeedImageRequest
from backend.models.feed_post import FeedPost
from backend.services import feed_image_plan as plan, feed_image_trace as trace


class RunConflict(ValueError):
    """请求标识或当前帖子配图状态已发生冲突。"""


def _batch_id(post_id, kind, request_id):
    if kind not in ("retry", "pipeline_retry", "debug"):
        raise ValueError("无效的配图操作")
    try:
        key = UUID(str(request_id))
    except ValueError as exc:
        raise ValueError("需要有效的配图请求 UUID") from exc
    return str(uuid5(NAMESPACE_URL, f"lxm/feed/image-runs/{post_id}/{kind}/{key}"))


async def find_existing(db, post_id, source_batch_id, kind, actor, request_id, *, locked=False):
    bid = _batch_id(post_id, kind, request_id)
    row = await db.get(FeedImageBatch, bid, with_for_update=locked, populate_existing=True)
    if row:
        if row.source_batch_id != str(source_batch_id) or row.actor != actor or row.inputs.get("image_run") != kind:
            raise RunConflict("同一请求标识已用于其他配图操作")
        row.image_run_created = False
    return row


def _has_prompt(payload):
    if not isinstance(payload, dict):
        return False
    params = payload.get("parameters")
    prompt = params.get("prompt") if isinstance(params, dict) else None
    if prompt is None and payload.get("provider") != "volcengine_ark":
        prompt = payload.get("prompt")
    return isinstance(prompt, str) and bool(prompt.strip())


async def check_retry_source(db, post, origin, source):
    """两种正式重试共用当前批次、发帖状态及互斥条件。"""
    if source is None or source.kind != "formal":
        raise ValueError("仅正式配图批次支持直接重试")
    if not origin or origin.displayed_batch_id != source.id:
        raise RunConflict("当前正式批次已变更，请查看当前记录")
    if not source.closed_at or source.status != "closed":
        raise RunConflict("本批次仍在处理中")
    if source.outcome not in ("route_failed", "extract_failed", "images_failed"):
        raise ValueError("仅已确认配图失败的正式批次支持重试")
    if post.generation_status != "ready" or post.media_kind != "image_text" or post.image_urls:
        raise RunConflict("帖子当前的媒体或生成状态已变更")
    running = await db.scalar(select(FeedImageBatch.id).where(
        FeedImageBatch.post_id == post.id, FeedImageBatch.kind == "formal",
        FeedImageBatch.closed_at.is_(None)).limit(1))
    if running:
        raise RunConflict("帖子已有正在处理的正式配图")
    if await db.scalar(select(FeedImageItem.position).where(
            FeedImageItem.batch_id == source.id, FeedImageItem.status == "stored").limit(1)):
        raise ValueError("原批次已有可用图片")
    target = source.inputs.get("target")
    if type(target) is not int or not 1 <= target <= 4:
        raise ValueError("原批次缺少有效目标张数")


async def saved_image_payload(db, source):
    if source.outcome != "images_failed":
        raise ValueError("原批次未执行生图，无法复用原请求")
    req = await db.get(FeedImageRequest, source.id)
    if not req or not _has_prompt(req.payload):
        raise ValueError("缺少已保存的最终生图提示词")
    if req.first_submit_at is None or req.terminal_at is None or req.status != "finished":
        raise ValueError("生图结果尚未确认")
    return req.payload


def pipeline_inputs(post, source):
    if not post.content_text or not post.content_text.strip():
        raise ValueError("当前帖子缺少配图所需的正文")
    facts = source.inputs
    if not isinstance(facts.get("scene"), dict):
        raise ValueError("原批次缺少场景上下文")
    if (facts.get("selection") not in ("automatic", "manual") or
            (facts.get("selection") == "manual" and facts.get("manual_type") not in plan.TYPE_KEYS) or
            (facts.get("selection") == "automatic" and facts.get("manual_type") is not None)):
        raise ValueError("原批次缺少有效的配图选型设置")
    return {**facts, "text": post.content_text, "post_version": post.post_version}


async def accept(db, post_id, source_batch_id, kind, actor, request_id, payload=None):
    bid = _batch_id(post_id, kind, request_id)
    # MySQL 的行锁随调用方事务持有。SQLite 不支持 FOR UPDATE，先取得写锁且不修改业务数据。
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(update(FeedImageBatch).where(false()).values(id=FeedImageBatch.id))
    post = await db.get(FeedPost, post_id, with_for_update=True, populate_existing=True)
    if post is None:
        raise LookupError("未找到目标帖子")
    existing = await find_existing(db, post_id, source_batch_id, kind, actor, request_id, locked=True)
    if existing:
        return existing
    source = await db.get(FeedImageBatch, str(source_batch_id), with_for_update=True, populate_existing=True)
    if not source or source.post_id != post_id or source.kind != "formal":
        raise LookupError("未找到本帖的来源正式批次")
    facts = source.inputs
    if kind != "debug":
        if payload is not None:
            raise ValueError("正式重试不能传入自定义请求")
        origin = await db.get(FeedImageOrigin, post_id, with_for_update=True, populate_existing=True)
        await check_retry_source(db, post, origin, source)
        if kind == "retry":
            payload = await saved_image_payload(db, source)
        else:
            facts = pipeline_inputs(post, source)
    else:
        if type(facts.get("target")) is not int or not 1 <= facts["target"] <= 4:
            raise ValueError("原批次缺少有效目标张数")
        if not _has_prompt(payload):
            raise ValueError("缺少调试所需的最终生图提示词")
    inputs = {**facts, "image_run": kind, "image_run_request_id": str(request_id)}
    row = await trace.create_batch(
        db, post_id, batch_id=bid, kind="image_debug" if kind == "debug" else "formal",
        entry=source.entry, body_source=source.body_source, inputs=inputs, actor=actor, source_batch_id=source.id,
    )
    if kind != "debug":
        origin.displayed_batch_id = row.id
    if kind != "pipeline_retry":
        row.image_type, row.branch = source.image_type, source.branch
        await db.flush()
        payload = trace.safe_fields(payload)
        await trace.fix_stage(db, row.id, "image", payload)
        await trace.fix_request(db, row.id, payload)
    await db.flush()
    row.image_run_created = True
    return row
