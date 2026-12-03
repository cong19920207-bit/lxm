"""配图草稿试跑使用受理时保存的一组输入、模板和模型，只运行所选文本阶段。"""

import logging

from sqlalchemy import select

from backend.constants.feed_image_prompts import PURPOSES
from backend.models.feed_image_trace import FeedImageBatch, FeedImageStage
from backend.services import feed_image_plan as plan, feed_image_trace as trace
from backend.services.feed_image_config import text_snapshot
from backend.services.feed_image_history import current_posts, legacy_sources
from backend.models.feed_image_trace import FeedImageOrigin
from backend.models.feed_post import FeedPost
from backend.services.feed_image_pipeline import batch_worker, route_weights
from backend.services.feed_image_text import run_text


async def prepare(db, post_id, purpose, source_id=None, target=None, image_type=None):
    if purpose not in PURPOSES:
        raise ValueError("请选择有效的配置用途")
    row = (await db.execute(current_posts(select(FeedPost,FeedImageOrigin,FeedImageBatch).select_from(FeedPost))
                            .where(FeedPost.id == post_id))).one_or_none()
    if not row:
        raise LookupError("未找到目标帖子")
    post, origin, batch = row
    if source_id:
        batch = await db.get(FeedImageBatch,source_id)
        if not batch or batch.post_id != post.id or batch.kind != "formal":
            raise LookupError("未找到对应帖子的正式批次")
    if post.media_kind == "video" or (origin and origin.reason == "uploaded_media"):
        raise ValueError("本专项不适用")
    if batch or origin:
        facts = batch.inputs if batch else origin.facts
        if not isinstance(facts.get("text"), str) or not isinstance(facts.get("target"), int):
            raise ValueError("缺少原正式输入快照")
        if target is not None and target != facts["target"]:
            raise ValueError("本次张数与原正式快照不匹配")
        inputs = {k:facts[k] for k in ("text","target","scene")}
        fixed_type = (batch.image_type if batch else None) or facts.get("manual_type")
        source = "formal_snapshot"
        proof = "batch" if batch else "origin"
        type_source = "manual" if facts.get("manual_type") else "formal_route"
        entry, body_source = (batch.entry,batch.body_source) if batch else (origin.entry,origin.body_source)
    else:
        source, proof = (await legacy_sources(db,[post])).get(post.id,("unknown",None))
        if source != "legacy_ai":
            raise ValueError("本专项不适用" if source == "legacy_upload" else "来源未知，无法发起试跑")
        if target is None or not 0 <= target <= 4:
            raise ValueError("旧 AI 帖须提供本次试跑张数")
        inputs = {"text":post.content_text, "target":target, "scene":{}}
        source, fixed_type, type_source = "current_text", post.image_type, "legacy_type"
        entry, body_source = "legacy_ai","generated"
    name = "route" if purpose == "route" else "extract"
    if name == "extract":
        if not inputs["target"]:
            raise ValueError("无配图提炼输入")
        if fixed_type and image_type and fixed_type != image_type:
            raise ValueError("类型与原记录不匹配")
        chosen = fixed_type or image_type
        if chosen not in plan.TYPE_KEYS:
            raise ValueError("请指定本次提炼试跑的图片类型")
        if purpose != plan.branch_for(chosen, inputs["target"]):
            raise ValueError("模板与主体或张数不匹配")
        inputs["image_type"] = chosen
        if not fixed_type:
            type_source = "trial_selected"
    elif image_type:
        raise ValueError("路由试跑不接受指定类型")
    snapshot = await text_snapshot(db,purpose,"draft",inputs)
    if name == "route":
        snapshot["type_weights"] = await route_weights(db)
    original = await db.get(FeedImageStage,(batch.id,name)) if batch else None
    comparison = trace.fields(original,"status","snapshot","result","attempts") if original else None
    return {"inputs":{**inputs, "purpose":purpose, "input_source":source, "proof":proof,
                      "type_source":type_source if name=="extract" else None,"comparison":comparison,
                      "original_input":({k:facts.get(k) for k in ("text","scene","target")} | {"image_type":fixed_type})
                                       if source == "formal_snapshot" else None,
                      "post_version":(batch.inputs if batch else origin.facts).get("post_version")
                                      if batch or origin else post.post_version,
                      "original_manual_route":bool(batch and batch.inputs.get("manual_type") and name == "route")},
            "source_batch_id":batch.id if batch else None,"entry":entry,"body_source":body_source,
            "stage":name,"snapshot":snapshot}


async def accept(db, post_id, actor, prepared):
    trial = await trace.create_batch(db,post_id,kind="trial",actor=actor,entry=prepared["entry"],
            body_source=prepared["body_source"],source_batch_id=prepared["source_batch_id"],inputs=prepared["inputs"])
    trial.image_type = trial.inputs.get("image_type")
    trial.branch = trial.inputs["purpose"] if prepared["stage"] == "extract" else None
    await trace.fix_stage(db,trial.id,prepared["stage"],prepared["snapshot"])
    return trial


async def run_trial(sessions, bid):
    async with batch_worker(sessions,bid) as worker:
        if worker is None:
            return
        async with worker.begin() as db:
            trial = await trace.lock_batch(db,bid,require_open=False)
            if trial.kind != "trial" or trial.closed_at:
                return
            name = "route" if trial.inputs["purpose"]=="route" else "extract"
            stage = await db.get(FeedImageStage,(bid,name))
            snapshot = stage.snapshot
        outcome = await run_text(worker,bid,name,snapshot,plan.route_result if name=="route" else plan.extraction_result)
        if outcome.status in ("success","exhausted"):
            async with worker.begin() as db:
                await trace.close_batch(db,bid,outcome.status)


async def recover_trials(sessions):
    async with sessions() as db:
        ids = list(await db.scalars(select(FeedImageBatch.id).where(
            FeedImageBatch.kind=="trial",FeedImageBatch.closed_at.is_(None)).order_by(FeedImageBatch.created_at)))
    for bid in ids:
        try:
            await run_trial(sessions,bid)
        except Exception:
            logging.getLogger(__name__).exception("无法恢复文本试跑 %s", bid)
