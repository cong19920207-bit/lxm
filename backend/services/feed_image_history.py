"""后台朋友圈配图读侧。先按当前正式批次筛选，再分页；历史批次始终按帖子校验。"""

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from backend.models.admin_operation_log import AdminOperationLog
from backend.models.feed_image_trace import FeedImageBatch, FeedImageItem, FeedImageOrigin, FeedImageRequest, FeedImageStage
from backend.models.feed_post import FeedPost
from backend.services import feed_image_reruns, feed_image_trace as trace
from backend.services.feed_service import feed_now, visible_post_condition


def current_posts(statement):
    candidate = aliased(FeedImageBatch)
    latest = (select(candidate.id).where(candidate.post_id == FeedPost.id, candidate.kind == "formal")
              .order_by(candidate.created_at.desc(), candidate.id.desc()).limit(1).correlate(FeedPost).scalar_subquery())
    return (statement.outerjoin(FeedImageOrigin, FeedImageOrigin.post_id == FeedPost.id)
            .outerjoin(FeedImageBatch, and_(FeedImageBatch.id == func.coalesce(FeedImageOrigin.displayed_batch_id, latest),
                                          FeedImageBatch.post_id == FeedPost.id, FeedImageBatch.kind == "formal")))


def filters(entry, branch, stage, has_record):
    cond = []
    if entry:
        cond.append(func.coalesce(FeedImageBatch.entry, FeedImageOrigin.entry) == entry)
    if branch:
        cond.append(FeedImageBatch.branch == branch)
    if stage:
        if "." in stage:
            name, status = stage.split(".", 1)
            cond.append(select(FeedImageStage.batch_id).where(
                FeedImageStage.batch_id == FeedImageBatch.id, FeedImageStage.name == name,
                FeedImageStage.status == status).exists())
        else:
            cond.append(or_(FeedImageBatch.outcome == stage, FeedImageBatch.status == stage,
                            FeedImageBatch.resume_at == stage, FeedImageOrigin.reason == stage))
    if has_record is not None:
        recorded = or_(FeedImageOrigin.post_id.is_not(None), FeedImageBatch.id.is_not(None))
        cond.append(recorded if has_record else ~recorded)
    return cond


def audit_targets(pid):
    return {f"AI 生成朋友圈 id={pid}":"legacy_ai", f"手动上传朋友圈 id={pid}":"legacy_upload"}


async def legacy_sources(db, posts):
    targets = {key:(p.id, source) for p in posts for key,source in audit_targets(p.id).items()}
    result = {}
    if targets:
        logs = await db.execute(select(AdminOperationLog.action, AdminOperationLog.target_description).where(
            AdminOperationLog.module == "feed", AdminOperationLog.action.in_(("create_post_ai","create_post_upload")),
            AdminOperationLog.target_description.in_(targets)))
        for action, label in logs:
            pid, source = targets[label]
            if action == ("create_post_ai" if source == "legacy_ai" else "create_post_upload"):
                result[pid] = (source,"creation_log")
    for p in posts:
        if p.media_kind == "video":
            result[p.id] = ("video","media_kind")
        elif p.id not in result and p.image_type in ("selfie","daily","scenery","emotion"):
            # 旧写入入口中仅 AI 生图持久化该枚举，上传与后台编辑均不写入。
            result[p.id] = ("legacy_ai","legacy_generated_image_type")
    return result


def phase_states(batch, stages, reason):
    if batch is None:
        return {k: "skipped" if reason in ("manual_unchecked","auto_zero","uploaded_media","video") else "unknown"
                for k in ("route","extract","image")}
    states = {k: stages.get(k,"pending") for k in ("route","extract","image")}
    if batch.inputs.get("image_run") in ("retry", "debug"):
        states.update(route="skipped", extract="skipped")
    elif batch.inputs.get("manual_type"):
        states["route"] = "skipped"
    if batch.outcome == "route_failed":
        states.update(extract="upstream_route_failed", image="upstream_route_failed")
    elif batch.outcome == "extract_failed":
        if states["image"] == "invalid_plan":
            states["extract"] = "invalid_plan"
        states["image"] = "upstream_extract_failed"
    elif batch.outcome in ("complete","partial","images_failed","provider_unconfirmed"):
        states["image"] = batch.outcome
    elif batch.resume_at == "awaiting_provider":
        states["image"] = "awaiting_provider"
    if batch.status == "save_failed":
        name = (batch.resume_at or "").removesuffix("_save")
        if name in states:
            states[name] = "save_failed"
    return states


async def summaries(db, rows):
    bids = [b.id for _,_,b in rows if b]
    old = await legacy_sources(db,[p for p,o,b in rows if not o and not b])
    stages, successes, returned = {}, {}, {}
    if bids:
        for bid, name, state in await db.execute(select(FeedImageStage.batch_id,FeedImageStage.name,
                FeedImageStage.status).where(FeedImageStage.batch_id.in_(bids))):
            stages.setdefault(bid,{})[name] = state
        successes = dict((await db.execute(select(FeedImageItem.batch_id,func.count()).where(
            FeedImageItem.batch_id.in_(bids),FeedImageItem.status == "stored").group_by(FeedImageItem.batch_id))).all())
        for bid, items in await db.execute(select(FeedImageRequest.batch_id,FeedImageRequest.returned).where(
                FeedImageRequest.batch_id.in_(bids))):
            returned[bid] = len(items) if items is not None else None
    result = {}
    for post, origin, batch in rows:
        bid = batch.id if batch else None
        source, proof = old.get(post.id, (None,None))
        facts = batch.inputs if batch else origin.facts if origin else {}
        reason = origin.reason if origin else {"legacy_upload":"uploaded_media","video":"video"}.get(source,"unknown")
        if batch:
            reason = batch.outcome if batch.outcome in ("route_failed","extract_failed","images_failed","provider_unconfirmed") else None
        image_type = (batch.image_type or facts.get("manual_type")) if batch else None
        states = phase_states(batch,stages.get(bid,{}),reason)
        outstanding = next((k for k,v in states.items() if v not in ("success","skipped")),None)
        result[post.id] = {
            "batch_id":bid, "record_state":batch.kind if batch else "origin_only" if origin else "no_history",
            "entry":batch.entry if batch else origin.entry if origin else None,
            "body_source":batch.body_source if batch else origin.body_source if origin else None,
            "description_state":facts.get("description_state"), "selection":facts.get("selection") if batch else None,
            "image_type":image_type,"subject":("person" if image_type=="selfie" else "environment") if image_type else None,
            "branch":batch.branch if batch else None,"target":facts.get("target"),"successful":successes.get(bid,0) if batch or origin else None,
            "returned":returned.get(bid),"outcome":batch.outcome if batch else None,"reason":reason,
            "status":batch.status if batch else None,"stages":states,
            "current_stage":(batch.resume_at or ("closed" if batch.closed_at else outstanding)) if batch else None,
            "legacy_source":source,"legacy_proof":proof,
            "legacy_trial_type":post.image_type if source == "legacy_ai" else None,
        }
    return result


async def publication_state(db, post, now):
    visible = await db.scalar(select(FeedPost.id).where(
        FeedPost.id == post.id, await visible_post_condition(now)))
    if visible is not None:
        return "public"
    if not post.is_visible:
        return "hidden"
    if post.generation_status == "generating":
        return "processing"
    if post.generation_status == "ready" and post.scheduled_publish_time > now:
        return "scheduled"
    return "unpublished"


async def detail(db, post_id, batch_id=None):
    row = (await db.execute(current_posts(select(FeedPost,FeedImageOrigin,FeedImageBatch).select_from(FeedPost))
                           .where(FeedPost.id==post_id))).one_or_none()
    if row is None:
        return None
    post, origin, displayed = row
    selected = await db.get(FeedImageBatch,batch_id) if batch_id else displayed
    if batch_id and (not selected or selected.post_id != post_id):
        return None
    history = await trace.post_history(db,post_id,selected=selected)
    summary = (await summaries(db,[row]))[post_id]
    selected_summary = ((await summaries(db,[(post,origin,selected)]))[post_id]
                        if selected and selected.kind in ("formal","image_debug") and selected!=displayed else summary)
    record = await trace.read_batch(db,post_id,selected.id) if selected else None
    original = (record["inputs"] if record else origin.facts if origin else {}).get("text")
    visibility = await publication_state(db, post, feed_now())
    retry_reason = pipeline_reason = None
    try:
        await feed_image_reruns.check_retry_source(db, post, origin, selected)
    except ValueError as exc:
        retry_reason = pipeline_reason = str(exc)
    else:
        try:
            await feed_image_reruns.saved_image_payload(db, selected)
        except ValueError as exc:
            retry_reason = str(exc)
        try:
            feed_image_reruns.pipeline_inputs(post, selected)
        except ValueError as exc:
            pipeline_reason = str(exc)
    return {"post_id":post_id,"generation_status":post.generation_status,"public":visibility == "public",
            "publication_state":visibility,
            "scheduled_publish_time":post.scheduled_publish_time,"current_text":post.content_text,
            "text_changed":original is not None and original!=post.content_text,"formal":history["formal"],
            "trials":history["trial"],"image_debugs":history["image_debugs"],"formal_totals":history["formal_totals"],
            "can_retry_image":retry_reason is None,"image_retry_reason":retry_reason,
            "can_retry_pipeline":pipeline_reason is None,"pipeline_retry_reason":pipeline_reason,
            "origin":trace.safe_fields(history["origin"]),"current":summary,
            "selected_summary":selected_summary,"record":record,"reused_text":history["reused_text"],
            "image_association":"provider_return_order" if record and record["request"] else None}
