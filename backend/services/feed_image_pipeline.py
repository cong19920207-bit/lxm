"""三处发帖入口共用的建帖、配图与同批恢复。"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from weakref import WeakValueDictionary

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.database import async_session_maker
from backend.models.admin_config import AdminConfig
from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin, FeedImageStage
from backend.models.feed_post import FeedPost
from backend.services import feed_image_plan as plan, feed_image_trace as trace
from backend.services.feed_image_config import text_snapshot
from backend.services.feed_image_generation import run_images
from backend.services.feed_seedream_provider import SeedreamImageProvider
from backend.services.feed_image_service import feed_image_service
from backend.services.feed_image_text import StageOutcome, run_text


async def create_post_batch(db, post, *, entry, body_source, image_enabled, scene, actor=None,
                            description=None, manual_type=None, explicit=None, request_key=None,
                            count_reader=None, request_hash=None):
    """调用方事务还可包含发帖操作日志。任何一步失败均随该事务回滚。"""
    if manual_type is not None and manual_type not in plan.TYPE_KEYS:
        raise ValueError("无效人工配图类型")
    facts = {"description": description, "description_state":"provided" if description is not None else ("not_applicable" if body_source == "direct" else "not_recorded"),
             "image_enabled": image_enabled, "actor": actor, "scene": scene,
             "selection": "manual" if manual_type else "automatic", "manual_type": manual_type}
    count = await plan.target_count(entry, explicit, read=count_reader) if image_enabled else {
        "target":0, "rule":"disabled", "weights":{}, "reason":None}
    facts.update(count)
    post.generation_status = "generating" if count["target"] else "ready"
    db.add(post)
    await db.flush()
    facts.update(text=post.content_text, post_version=post.post_version,
                 scheduled_publish_time=post.scheduled_publish_time.isoformat())
    if request_hash:
        facts["request_hash"] = request_hash
    reason = None
    if not count["target"]:
        if post.image_urls:
            reason = "uploaded_media"
        else:
            reason = "auto_zero" if entry == "scheduled" else "manual_unchecked"
    await trace.save_origin(db, post.id, entry, body_source, reason, facts, request_key)
    if not count["target"]:
        return None
    return await trace.create_batch(db, post.id, entry=entry, body_source=body_source, actor=actor, inputs=facts)


_local_locks = WeakValueDictionary()


@asynccontextmanager
async def batch_worker(sessions, bid):
    engine = sessions.kw["bind"]
    if engine.dialect.name != "mysql":
        # 开发用 SQLite 的各个入口在同一进程运行。
        key = (id(asyncio.get_running_loop()), bid)
        lock = _local_locks.setdefault(key, asyncio.Lock())
        if lock.locked():
            yield None
        else:
            async with lock:
                yield sessions
        return
    key = "feed-image:" + bid
    async with engine.connect() as conn:
        acquired = await conn.scalar(select(func.get_lock(key, 0)))
        await conn.commit()
        if acquired != 1:
            yield None
            return
        try:
            # 业务事务均使用持锁连接。连接失效时跨进程可恢复，原执行方须重新获取所有权。
            yield async_sessionmaker(conn, expire_on_commit=False, autoflush=False, info={"feed_image_lock":key})
        finally:
            if not conn.invalidated:
                await conn.rollback()
                await conn.execute(select(func.release_lock(key)))
                await conn.commit()


async def route_weights(db):
    rows = await db.execute(select(AdminConfig.config_key, AdminConfig.config_value).where(
        AdminConfig.config_key.in_([key for key,_ in plan.TYPE_KEYS.values()]),
        AdminConfig.is_active.is_(True), AdminConfig.is_draft.is_(False)))
    active = dict(rows.all())
    async def read(key, default):
        return active.get(key, default)
    return await plan.read_weights(plan.TYPE_KEYS, read)


class FeedImagePipeline:
    def __init__(self, sessions=None, provider=None, transfer=None, clock=datetime.utcnow):
        self.sessions = sessions or async_session_maker
        self.provider = provider
        self.transfer = transfer or feed_image_service.transfer_item
        self.clock = clock

    async def _text(self, sessions, bid, name, purpose, inputs):
        async with sessions.begin() as db:
            batch = await trace.lock_batch(db, bid)
            stage = await db.get(FeedImageStage, (bid,name))
            if stage is None:
                try:
                    snap = await text_snapshot(db, purpose, "active", inputs)
                except ValueError:
                    batch.status, batch.resume_at = "config_missing", name
                    return StageOutcome("config_missing")
                if name == "route":
                    snap["type_weights"] = await route_weights(db)
                await trace.fix_stage(db, bid, name, snap)
            else:
                snap = stage.snapshot
            if batch.resume_at in (name, name + "_save"):
                batch.status, batch.resume_at = "running", None
        return await run_text(sessions, bid, name, snap,
                              plan.route_result if name=="route" else plan.extraction_result)

    async def _finalize(self, sessions, bid, outcome, urls):
        async with sessions.begin() as db:
            # 受理与回填都先锁帖子，再锁批次。调试图片只写自己的追溯记录。
            row = await db.get(FeedImageBatch, bid)
            post = (await db.get(FeedPost, row.post_id, with_for_update=True)
                    if row.kind == "formal" else None)
            batch = await trace.lock_batch(db, bid, require_open=False)
            if batch.closed_at is not None:
                return StageOutcome("closed", {"outcome":batch.outcome})
            if batch.kind == "formal":
                origin = await db.get(FeedImageOrigin, batch.post_id, with_for_update=True)
                run = batch.inputs.get("image_run")
                if run in ("retry", "pipeline_retry"):
                    if (not post or post.generation_status != "ready" or post.media_kind != "image_text"
                            or post.image_urls or not origin or origin.displayed_batch_id != bid
                            or (urls and run == "pipeline_retry" and post.content_text != batch.inputs["text"])):
                        outcome = "source_changed"
                    elif urls:
                        await db.execute(update(FeedPost).where(FeedPost.id == post.id).values(
                            image_urls=urls, image_type=batch.image_type, post_version=FeedPost.post_version + 1,
                            updated_at=FeedPost.updated_at))
                else:
                    if post is None or post.generation_status != "generating":
                        return StageOutcome("closed", {"outcome":"post_unavailable"})
                    post.image_urls, post.image_type, post.generation_status = urls or None, batch.image_type, "ready"
                    if origin:
                        origin.displayed_batch_id = bid
            await trace.close_batch(db,bid,outcome)
            return StageOutcome("closed", {"outcome":outcome})

    async def run(self, bid):
        async with batch_worker(self.sessions, bid) as sessions:
            if sessions is None:
                return StageOutcome("running")
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db, bid, require_open=False)
                if batch.kind not in ("formal", "image_debug") or batch.closed_at is not None:
                    return StageOutcome("closed")
                frozen = batch.inputs
                image_only = frozen.get("image_run") in ("retry", "debug")
                image_type = frozen.get("manual_type")
                if not image_only and image_type is not None:
                    await trace.fix_stage(db,bid,"route",{"source":"manual","image_type":image_type})
                    await trace.finish_stage(db,bid,"route",{"reason":"manual_type","image_type":image_type},status="skipped")
            if image_only:
                return await self._images(sessions, bid)
            inputs = {k:frozen[k] for k in ("text","target","scene")}
            if not image_type:
                route = await self._text(sessions,bid,"route","route",inputs)
                if route.status == "exhausted":
                    return await self._finalize(sessions,bid,"route_failed",[])
                if route.status != "success":
                    return route
                image_type = route.result["image_type"]
            branch = plan.branch_for(image_type,inputs["target"])
            async with sessions.begin() as db:
                batch = await trace.lock_batch(db,bid)
                batch.image_type, batch.branch = image_type, branch
            extraction = await self._text(sessions,bid,"extract",branch,{**inputs,"image_type":image_type})
            if extraction.status == "exhausted":
                return await self._finalize(sessions,bid,"extract_failed",[])
            if extraction.status != "success":
                return extraction
            return await self._images(sessions, bid)

    async def _images(self, sessions, bid):
        images = await run_images(sessions,bid,self.provider,self.transfer,clock=self.clock)
        if images.status == "invalid_plan":
            return await self._finalize(sessions, bid, "extract_failed", [])
        if images.status != "success":
            return images
        return await self._finalize(sessions,bid,images.result["outcome"],images.result["urls"])

    async def recover(self):
        # 正式重试与生图调试在帖子已发布后仍可恢复。文字试跑由独立恢复任务处理。
        cursor = ""
        while True:
            async with self.sessions() as db:
                bids = list(await db.scalars(select(FeedImageBatch.id).join(FeedPost).where(
                    or_(FeedImageBatch.kind == "image_debug",
                        and_(FeedImageBatch.kind == "formal", or_(FeedPost.generation_status == "generating",
                                                                 FeedImageBatch.source_batch_id.is_not(None)))),
                    FeedImageBatch.closed_at.is_(None),FeedImageBatch.id>cursor
                ).order_by(FeedImageBatch.id).limit(50)))
            if not bids:
                break
            for bid in bids:
                try:
                    await self.run(bid)
                except Exception:
                    logging.getLogger(__name__).exception("无法恢复配图批次 %s", bid)
            cursor = bids[-1]


feed_image_pipeline = FeedImagePipeline(provider=SeedreamImageProvider())
