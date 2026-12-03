# -*- coding: utf-8 -*-
# 生活流·朋友圈后台管理 API（STEP-014）：CRUD、隐藏/展示、手动新增（上传 / AI 生成复用 LLM-04）、自动发布开关
#
# 前缀 /api/admin（见 main.py），权限 super_admin / ai_trainer；写操作全落 operation_log。
# AI 生成复用 feed_content_service.generate_post_text（不新建 LLM 节点），管理员权威：跳过 dedup/similarity。

import asyncio
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary
from uuid import UUID, uuid4
from typing import Literal
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_feed_image_reference_public_url
from backend.constants import (
    ADMIN_ERR_FEED_AI_DESCRIPTION_REQUIRED,
    ADMIN_ERR_FEED_POST_MODE_INVALID,
    ADMIN_ERR_FEED_POST_NOT_FOUND_ADMIN,
    ADMIN_ERR_LIFE_GENERATE_FAILED,
    ADMIN_ERR_LIFE_PARAM_INVALID,
)
from backend.constants.life_feed_config import (
    CONFIG_FEED_AUTO_PUBLISH_ENABLED,
    DEFAULT_FEED_AUTO_PUBLISH_ENABLED,
    FEED_SEEDREAM_MODELS,
    FEED_SEEDREAM_WATERMARK,
)
from backend.database import get_db
from backend.models.admin_user import AdminUser
from backend.models.feed_post import FeedPost
from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin
from backend.models.feed_video import FeedPin, FeedPublication
from backend.schemas.common import ApiResponse
from backend.services.admin_config_service import admin_config_service
from backend.services.feed_content_service import (
    ContentSafetyException,
    FeedContentError,
    feed_content_service,
)
from backend.services import feed_image_history as history, feed_image_trials as trials
from backend.services import feed_image_reruns as image_runs, feed_image_request_prompt as request_prompt
from backend.services.feed_image_pipeline import create_post_batch, feed_image_pipeline
from backend.services.feed_service import feed_now
from backend.services.feed_publish_service import draw_engagement_counts, manual_post_location
from backend.services.life_feed_config_service import get_life_feed_config
from backend.utils.admin_auth import get_current_admin, log_operation, require_role
from backend.utils.hash_utils import compute_dedup_hash

logger = logging.getLogger(__name__)

router = APIRouter()

_ALLOWED_ROLES = ("super_admin", "ai_trainer")
_READ_ROLES = ("super_admin", "ai_trainer", "ops_admin", "observer")
_VALID_STATUS = ("all", "visible", "hidden", "failed")
_VALID_IMAGE_TYPES = ("selfie", "daily", "scenery", "emotion")


def _parse_dt(s: str | None):
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except (ValueError, TypeError):
            continue
    return None


def _post_to_dict(p: FeedPost, *, detail: bool = False) -> dict:
    data = {
        "id": p.id,
        "post_version": p.post_version,
        "media_kind": p.media_kind,
        "content_text": p.content_text,
        "hashtags": p.hashtags or [],
        "image_urls": p.image_urls or [],
        "emotion": p.emotion,
        "city": p.city,
        "season": p.season,
        "scene_id": p.scene_id,
        "generation_status": p.generation_status,
        "is_visible": p.is_visible,
        "base_likes": p.base_likes,
        "like_multiplier": p.like_multiplier,
        "real_likes": p.real_likes,
        "display_likes": p.base_likes * p.like_multiplier + p.real_likes,
        "base_comments": p.base_comments,
        "comment_multiplier": p.comment_multiplier,
        "display_comments": p.base_comments * p.comment_multiplier,  # 后台列表无 per-user 真评论
        "scheduled_publish_time": p.scheduled_publish_time.isoformat() if p.scheduled_publish_time else None,
        "actual_publish_time": p.actual_publish_time.isoformat() if p.actual_publish_time else None,
    }
    if detail:
        data.update({
            "dedup_hash": p.dedup_hash,
            "image_type": p.image_type,
            "image_reference_url": p.image_reference_url,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        })
    return data


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


# ─────────────────────────── 列表 / 详情 ───────────────────────────

@router.get("/feed/posts", dependencies=[require_role(*_READ_ROLES)])
async def list_posts(
    status: str = Query("all"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    entry: Literal["scheduled", "admin_text", "admin_ai"] | None = None,
    branch: Literal["person_single","person_group","env_single","env_group"] | None = None,
    stage: str | None = Query(None, max_length=48),
    has_record: bool | None = None,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """朋友圈列表（status ∈ all/visible/hidden/failed）。"""
    if status not in _VALID_STATUS:
        return ApiResponse.fail(ADMIN_ERR_LIFE_PARAM_INVALID,
                                message=f"status 必须是 {'/'.join(_VALID_STATUS)}")
    # Unsubmitted and abandoned video shells belong outside the post list.
    cond = [(FeedPost.media_kind != "video") | select(FeedPublication.post_id).where(
        FeedPublication.post_id == FeedPost.id).exists()]
    if status == "visible":
        cond.append(FeedPost.is_visible == 1)
        cond.append(FeedPost.generation_status == "ready")
    elif status == "hidden":
        cond.append(FeedPost.is_visible == 0)
    elif status == "failed":
        cond.append(FeedPost.generation_status == "failed")

    cond.extend(history.filters(entry, branch, stage, has_record))
    total = await db.scalar(history.current_posts(select(func.count(FeedPost.id)).select_from(FeedPost)).where(*cond))
    query = history.current_posts(select(FeedPost, FeedImageOrigin, FeedImageBatch, FeedPin.post_id)
                                  .select_from(FeedPost)).outerjoin(FeedPin, FeedPin.post_id == FeedPost.id)
    rows = (await db.execute(query.where(*cond).order_by(FeedPost.scheduled_publish_time.desc(), FeedPost.id.desc())
                             .offset((page-1)*size).limit(size))).all()
    summaries = await history.summaries(db, [(p,o,b) for p,o,b,_ in rows])
    return ApiResponse.ok(data={"total": total, "page": page, "size": size, "list": [
        {**_post_to_dict(p), "is_pinned": pin is not None, "image_summary": summaries[p.id]} for p,_,_,pin in rows]})


@router.get("/feed/posts/{post_id}/image-trace", dependencies=[require_role(*_READ_ROLES)])
async def image_trace(post_id: int, batch_id: UUID | None = None, db: AsyncSession = Depends(get_db)):
    data = await history.detail(db, post_id, str(batch_id) if batch_id else None)
    if data is None:
        raise HTTPException(404, "未找到对应的帖子或配图记录")
    return ApiResponse.ok(data=data)


class TrialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: Literal["route","person_single","person_group","env_single","env_group"]
    source_batch_id: UUID | None = None
    target: int | None = Field(None, strict=True, ge=0, le=4)
    image_type: Literal["selfie","daily","scenery","emotion"] | None = None


async def trial_input(db, post_id, body):
    try:
        return await trials.prepare(db,post_id,body.purpose,str(body.source_batch_id) if body.source_batch_id else None,
                                    body.target,body.image_type)
    except LookupError as exc:
        raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/feed/posts/{post_id}/image-trials/preview", dependencies=[require_role(*_ALLOWED_ROLES)])
async def preview_trial(post_id: int, body: TrialInput, db: AsyncSession = Depends(get_db)):
    return ApiResponse.ok(data=await trial_input(db,post_id,body))


@router.post("/feed/posts/{post_id}/image-trials", dependencies=[require_role(*_ALLOWED_ROLES)])
async def create_trial(post_id: int, body: TrialInput, request: Request, background_tasks: BackgroundTasks,
                       db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_admin)):
    prepared = await trial_input(db,post_id,body)
    trial = await trials.accept(db,post_id,admin.username,prepared)
    await log_operation(db,admin,"feed","feed_image_trial",f"帖子 {post_id} 文本试跑 {trial.id}",request=request)
    await db.commit()
    background_tasks.add_task(trials.run_trial,feed_image_pipeline.sessions,trial.id)
    return ApiResponse.ok(data={"id":trial.id,"post_id":post_id,"status":trial.status})


class ImagePreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_batch_id: UUID
    template_source: Literal["active", "draft"]


class ImageDebugInput(ImagePreviewInput):
    request_id: UUID
    expected_prompt: str = Field(min_length=1)
    expected_request_hash: str = Field(pattern="^[a-f0-9]{64}$")
    prompt: str | None = Field(None, min_length=1)


class ImageRetryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_batch_id: UUID
    request_id: UUID


def _image_digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


async def _request_preview(db, post_id, body):
    try:
        data = await request_prompt.preview(db, post_id, str(body.source_batch_id), body.template_source)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**data, "request_hash": _image_digest(data["payload"])}


@router.post("/feed/posts/{post_id}/image-request/preview", dependencies=[require_role(*_ALLOWED_ROLES)])
async def preview_image_request(post_id: int, body: ImagePreviewInput, db: AsyncSession = Depends(get_db)):
    return ApiResponse.ok(data=await _request_preview(db, post_id, body))


def _image_run_response(batch):
    return ApiResponse.ok(data={"id": batch.id, "post_id": batch.post_id, "status": batch.status})


async def _start_image_run(kind, post_id, body, request, background_tasks, db, admin):
    from backend.services.memory_business_guard import guard_business_write
    await guard_business_write(db)
    source, key = str(body.source_batch_id), str(body.request_id)
    digest = _image_digest(body.model_dump(mode="json")) if kind == "debug" else None
    try:
        batch = await image_runs.find_existing(db, post_id, source, kind, admin.username, key)
        if batch is None:
            payload = None
            if kind == "debug":
                preview = await _request_preview(db, post_id, body)
                payload = preview["payload"]
                if (preview["request_hash"] != body.expected_request_hash or
                        payload["parameters"]["prompt"] != body.expected_prompt):
                    raise HTTPException(409, "生图请求已变化，请重新预览再试生成")
                if body.prompt is not None:
                    if not body.prompt.strip():
                        raise HTTPException(422, "调试提示词不能为空")
                    payload = {**payload, "parameters": {**payload["parameters"], "prompt": body.prompt}}
            batch = await image_runs.accept(db, post_id, source, kind, admin.username, key, payload)
        if not batch.image_run_created:
            if kind == "debug" and batch.inputs.get("debug_input_digest") != digest:
                raise HTTPException(409, "该请求编号已用于其他调试内容")
            return _image_run_response(batch)
    except image_runs.RunConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    if kind == "debug":
        batch.inputs = {**batch.inputs, "debug_input_digest": digest,
                        "template_source": body.template_source, "template_version": preview["template_version"],
                        "prompt_edited": body.prompt is not None and body.prompt != body.expected_prompt}
    action, title = {
        "debug": ("feed_image_debug", "生图调试"),
        "retry": ("feed_image_retry", "仅重试生图"),
        "pipeline_retry": ("feed_pipeline_retry", "重跑配图全流程"),
    }[kind]
    await log_operation(db, admin, "feed", action,
                        f"帖子 {post_id} {title} {batch.id} 来源 {source}", request=request)
    response = _image_run_response(batch)
    await db.commit()
    background_tasks.add_task(feed_image_pipeline.run, batch.id)
    return response


@router.post("/feed/posts/{post_id}/image-request/debug", dependencies=[require_role(*_ALLOWED_ROLES)])
async def debug_image_request(post_id: int, body: ImageDebugInput, request: Request, background_tasks: BackgroundTasks,
                              db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_admin)):
    return await _start_image_run("debug", post_id, body, request, background_tasks, db, admin)


@router.post("/feed/posts/{post_id}/image-retry", dependencies=[require_role(*_ALLOWED_ROLES)])
async def retry_image_request(post_id: int, body: ImageRetryInput, request: Request, background_tasks: BackgroundTasks,
                              db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_admin)):
    return await _start_image_run("retry", post_id, body, request, background_tasks, db, admin)


@router.post("/feed/posts/{post_id}/image-pipeline-retry", dependencies=[require_role(*_ALLOWED_ROLES)])
async def retry_image_pipeline(post_id: int, body: ImageRetryInput, request: Request, background_tasks: BackgroundTasks,
                               db: AsyncSession = Depends(get_db), admin: AdminUser = Depends(get_current_admin)):
    return await _start_image_run("pipeline_retry", post_id, body, request, background_tasks, db, admin)


@router.get("/feed/posts/{post_id}", dependencies=[require_role(*_READ_ROLES)])
async def get_post(
    post_id: int,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """朋友圈详情（含 image_urls / hashtags / dedup_hash）。"""
    row = (await db.execute(select(FeedPost).where(FeedPost.id == post_id))).scalars().first()
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_FEED_POST_NOT_FOUND_ADMIN)
    return ApiResponse.ok(data=_post_to_dict(row, detail=True))


# ─────────────────────────── 编辑 / 删除 / 可见性 ───────────────────────────

async def writable_post(db, post_id, version=None):
    from backend.services.feed_video_publish import CONFLICT
    from backend.services.memory_business_guard import guard_business_write
    await guard_business_write(db)
    if db.get_bind().dialect.name=="sqlite":
        await db.execute(update(FeedPost).where(FeedPost.id==post_id).values(post_version=FeedPost.post_version))
    row = await db.scalar(select(FeedPost).where(FeedPost.id==post_id).with_for_update().execution_options(populate_existing=True))
    if row and version is not None and row.post_version!=version:
        raise HTTPException(409,CONFLICT)
    return row


class PostUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    content_text: str | None = None
    hashtags: list[str] | None = None
    image_urls: list[str] | None = None
    scheduled_publish_time: str | None = None
    emotion: str | None = None


@router.put("/feed/posts/{post_id}", dependencies=[require_role(*_ALLOWED_ROLES)])
async def update_post(
    post_id: int,
    body: PostUpdateBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """编辑帖子（content_text/hashtags/image_urls/scheduled_publish_time/emotion）。"""
    row = await writable_post(db,post_id,body.version)
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_FEED_POST_NOT_FOUND_ADMIN)
    if row.media_kind == "video":
        if body.image_urls:
            raise HTTPException(422,"视频帖不能混排图片")
        if body.content_text is not None and not body.content_text.strip():
            raise HTTPException(422,"请先填写文案")
    if body.scheduled_publish_time is not None and _parse_dt(body.scheduled_publish_time) is None:
        raise HTTPException(422,"计划时间格式无效")
    if body.content_text is not None:
        row.content_text = body.content_text
    if body.hashtags is not None:
        row.hashtags = body.hashtags
    if body.image_urls is not None and (row.image_urls or []) != body.image_urls:
        origin = await db.get(FeedImageOrigin, post_id)
        if origin:
            origin.displayed_batch_id = None
        row.image_urls = body.image_urls or None
    if body.emotion is not None:
        row.emotion = body.emotion
    if body.scheduled_publish_time is not None:
        dt = _parse_dt(body.scheduled_publish_time)
        if dt is None:
            return ApiResponse.fail(ADMIN_ERR_LIFE_PARAM_INVALID,
                                    message="scheduled_publish_time 格式非法")
        row.scheduled_publish_time = dt
    row.post_version += 1
    await log_operation(db, admin_user, "feed", "update_post",
                        f"编辑朋友圈 id={post_id}", request=request)
    await db.commit()
    return ApiResponse.ok(data=_post_to_dict(row, detail=True))


@router.delete("/feed/posts/{post_id}", dependencies=[require_role(*_ALLOWED_ROLES)])
async def delete_post(
    post_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """删除（客户端下架，DB 保留：置 is_visible=0）。"""
    row = await writable_post(db,post_id)
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_FEED_POST_NOT_FOUND_ADMIN)
    if row.is_visible:
        row.post_version += 1
    row.is_visible = 0
    await log_operation(db, admin_user, "feed", "delete_post",
                        f"下架朋友圈 id={post_id}（DB 保留）", request=request)
    await db.commit()
    return ApiResponse.ok(data={"id": post_id, "is_visible": 0})


class VisibilityBody(BaseModel):
    version: int | None = Field(default=None,ge=1)
    is_visible: int


@router.patch("/feed/posts/{post_id}/visibility", dependencies=[require_role(*_ALLOWED_ROLES)])
async def patch_visibility(
    post_id: int,
    body: VisibilityBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """隐藏/展示切换（历史点赞/评论完整保留，DB 层不删）。"""
    if body.is_visible not in (0, 1):
        return ApiResponse.fail(ADMIN_ERR_LIFE_PARAM_INVALID, message="is_visible 只能为 0 或 1")
    row = await writable_post(db,post_id,body.version)
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_FEED_POST_NOT_FOUND_ADMIN)
    if row.is_visible != body.is_visible:
        row.post_version += 1
    row.is_visible = body.is_visible
    await log_operation(db, admin_user, "feed", "patch_visibility",
                        f"朋友圈 id={post_id} 可见性→{body.is_visible}", request=request)
    await db.commit()
    return ApiResponse.ok(data=_post_to_dict(row, detail=True))


# ─────────────────────────── 手动新增 ───────────────────────────

class PostCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str
    scheduled_publish_time: str | None = None
    # upload 模式
    content_text: str | None = None
    hashtags: list[str] | None = None
    image_urls: list[str] | None = None
    emotion: str | None = None
    # ai_generate 模式
    description: str | None = None
    image_type: str | None = None
    venue_type: str | None = None
    category: str | None = None
    city: str | None = None


    image_enabled: bool | None = Field(None, strict=True)
    selection: Literal["auto", "manual"] | None = None
    target_count: int | None = Field(None, strict=True, ge=1, le=4)
    request_id: UUID | None = None


def image_intent(body):
    if body.image_enabled is None:
        if body.selection is not None or body.target_count is not None:
            raise ValueError("请明确是否配图")
        manual = body.image_type if body.mode == "ai_generate" else None
        enabled = manual is not None
    else:
        enabled = body.image_enabled
        manual = body.image_type
        if not enabled and (manual is not None or body.selection or body.target_count):
            raise ValueError("未勾选配图时不能指定选型或张数")
        if enabled and body.selection == "auto" and manual is not None:
            raise ValueError("自动选型不能同时指定人工类型")
        if enabled and body.selection == "manual" and manual is None:
            raise ValueError("请选择人工类型")
    if enabled and body.image_urls:
        raise ValueError("请在上传已有媒体和自动配图中选择一种来源")
    if manual is not None and manual not in _VALID_IMAGE_TYPES:
        raise ValueError("无效配图类型")
    return enabled, manual


_request_locks = WeakValueDictionary()


@asynccontextmanager
async def serialize_creation(db, admin_id, key):
    if key and db.get_bind().dialect.name == "mysql":
        # 同账号的重复提交在正文模型前串行；提交事务或连接结束时释放。
        await db.scalar(select(AdminUser.id).where(AdminUser.id == admin_id).with_for_update())
    elif key:
        lock = _request_locks.setdefault((id(asyncio.get_running_loop()), key), asyncio.Lock())
        async with lock:
            yield
        return
    yield


async def creation_response(db, post, batch):
    visibility = await history.publication_state(db, post, feed_now())
    data = _post_to_dict(post, detail=True)
    origin = await db.get(FeedImageOrigin, post.id)
    summary = (await history.summaries(db, [(post, origin, batch)]))[post.id]
    data.update(created=True, batch_id=summary["batch_id"], public=visibility == "public", publication_state=visibility,
                image_status=summary["status"] or "no_batch", current_stage=summary["current_stage"])
    return ApiResponse.ok(data=data)


@router.post("/feed/posts", dependencies=[require_role(*_ALLOWED_ROLES)])
async def create_post(
    body: PostCreateBody, request: Request, background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db), admin_user: AdminUser = Depends(get_current_admin),
):
    if body.mode not in ("upload", "ai_generate"):
        return ApiResponse.fail(ADMIN_ERR_FEED_POST_MODE_INVALID)
    try:
        enabled, manual = image_intent(body)
    except ValueError as exc:
        return ApiResponse.fail(ADMIN_ERR_LIFE_PARAM_INVALID, message=str(exc))
    direct = body.mode == "upload"
    if direct and not (body.content_text or "").strip():
        return ApiResponse.fail(ADMIN_ERR_LIFE_PARAM_INVALID, message="文字发帖正文不能为空")
    if not direct and not (body.description or "").strip():
        return ApiResponse.fail(ADMIN_ERR_FEED_AI_DESCRIPTION_REQUIRED)
    key = f"{admin_user.id}/{body.request_id}" if body.request_id else None
    digest = hashlib.sha256(body.model_dump_json(exclude={"request_id"}).encode()).hexdigest()
    async with serialize_creation(db, admin_user.id, key):
        if key:
            previous = await db.scalar(select(FeedImageOrigin).where(
                FeedImageOrigin.request_key == key).with_for_update())
            if previous:
                if previous.facts.get("request_hash") != digest:
                    raise HTTPException(409, "此请求编号已用于其他发帖内容")
                post = await db.get(FeedPost, previous.post_id, with_for_update=True)
                batch = await db.scalar(select(FeedImageBatch).where(
                    FeedImageBatch.post_id == post.id, FeedImageBatch.kind == "formal"
                ).order_by(FeedImageBatch.created_at).limit(1).with_for_update())
                return await creation_response(db, post, batch)
        today = feed_now().date()
        city, season = await manual_post_location(body.city, today)
        scene = {"venue_type": body.venue_type or "", "category": body.category or "",
                 "city": city, "season": season, "time_range": ""}
        if direct:
            text = body.content_text
            draft = {"post_text": text, "emotion": (body.emotion or "平静").strip(),
                     "hashtags": body.hashtags or [], "dedup_hash": compute_dedup_hash("manual", "manual", text[:32])}
        else:
            scene.update(scene_id=f"manual-{uuid4().hex}", description=body.description)
            body_scene = {**scene, "venue_type": scene["venue_type"] or "日常", "category": scene["category"] or "日常"}
            try:
                draft = await feed_content_service.generate_post_text(body_scene, None, today, skip_dedup_checks=True)
            except ContentSafetyException:
                return ApiResponse.fail(ADMIN_ERR_LIFE_GENERATE_FAILED, message="生成内容未通过安全检查")
            except FeedContentError:
                return ApiResponse.fail(ADMIN_ERR_LIFE_GENERATE_FAILED)
            except Exception:
                logger.exception("后台朋友圈正文生成失败")
                return ApiResponse.fail(ADMIN_ERR_LIFE_GENERATE_FAILED, message="正文生成失败，请检查描述")
        scene["emotion"] = draft["emotion"]
        # MySQL 的计划时间列精确到秒。立即发布时避免小数秒四舍五入到未来。
        scheduled_at = _parse_dt(body.scheduled_publish_time) or feed_now().replace(microsecond=0)
        post = FeedPost(scene_id=scene.get("scene_id"), scheduled_publish_time=scheduled_at,
                        actual_publish_time=None, content_text=draft["post_text"], hashtags=draft.get("hashtags") or [],
                        image_urls=(body.image_urls or None) if direct else None,
                        image_reference_url=get_feed_image_reference_public_url() if (enabled or not direct or body.image_urls) else None,
                        emotion=draft["emotion"], city=city, season=season, real_likes=0, **await draw_engagement_counts(),
                        is_visible=1, dedup_hash=draft["dedup_hash"], created_at=datetime.utcnow())
        batch = await create_post_batch(db, post, entry="admin_text" if direct else "admin_ai",
                body_source="direct" if direct else "generated", image_enabled=enabled, scene=scene,
                actor=admin_user.username, description=None if direct else body.description, manual_type=manual,
                explicit=body.target_count, request_key=key, request_hash=digest if key else None,
                count_reader=get_life_feed_config)
        await log_operation(db, admin_user, "feed", "create_post_upload" if direct else "create_post_ai",
                            f"{'手动上传' if direct else 'AI 生成'}朋友圈 id={post.id}", request=request)
        result = await creation_response(db, post, batch)
        await db.commit()
    if batch:
        background_tasks.add_task(feed_image_pipeline.run, batch.id)
    return result


# ─────────────────────────── 自动发布开关 ───────────────────────────

@router.get("/feed/config/auto-publish", dependencies=[require_role(*_READ_ROLES)])
async def get_auto_publish(
    admin_user: AdminUser = Depends(get_current_admin),
):
    """读取 feed_auto_publish_enabled 当前生效值。"""
    val = await get_life_feed_config(
        CONFIG_FEED_AUTO_PUBLISH_ENABLED, DEFAULT_FEED_AUTO_PUBLISH_ENABLED)
    return ApiResponse.ok(data={"feed_auto_publish_enabled": _as_bool(val)})


class AutoPublishBody(BaseModel):
    enabled: bool


@router.put("/feed/config/auto-publish", dependencies=[require_role(*_ALLOWED_ROLES)])
async def put_auto_publish(
    body: AutoPublishBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """修改自动发布开关（走 admin_config 草稿，发布经三道卡点）。"""
    result = await admin_config_service.save_draft(
        db, CONFIG_FEED_AUTO_PUBLISH_ENABLED,
        "true" if body.enabled else "false", admin_user.username)
    await log_operation(db, admin_user, "feed", "update_auto_publish",
                        f"自动发布开关草稿→{body.enabled}", request=request)
    await db.commit()
    return ApiResponse.ok(data={"draft": result, "enabled": body.enabled})


_SYSTEM_READ = ("super_admin", "ai_trainer", "tech_ops", "observer")


@router.get("/feed/image-usage", dependencies=[require_role(*_SYSTEM_READ)])
async def image_usage(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                      db: AsyncSession = Depends(get_db)):
    from backend.models.feed_image_trace import FeedImageRequest
    req = FeedImageRequest
    query = select(req.batch_id, req.first_submit_at, req.usage_status, req.usage_value, req.usage_unit).where(
        req.first_submit_at.is_not(None)).order_by(req.first_submit_at.desc(), req.batch_id.desc())
    rows = (await db.execute(query.offset((page-1)*size).limit(size+1))).all()
    return ApiResponse.ok(data={"has_more":len(rows)>size,"list":[
        {"batch_id":bid,"date":when,"status":status,"value":value,"unit":unit}
        for bid,when,status,value,unit in rows[:size]]})


@router.get("/feed/image-provider-status", dependencies=[require_role(*_SYSTEM_READ)])
async def image_provider_status(db: AsyncSession = Depends(get_db)):
    from backend.models.feed_image_trace import FeedImageRequest, FeedImageStage
    from backend.services.feed_seedream_provider import SeedreamImageProvider

    adapter = feed_image_pipeline.provider
    registered = isinstance(adapter, SeedreamImageProvider)
    config = adapter.configuration() if registered else {}
    # 只读凭证以当前库内方舟批次实际转存过图片为准。系统角色仅收到时间与型号。
    req, stage = FeedImageRequest, FeedImageStage
    last = (await db.execute(select(req.terminal_at, req.payload["parameters"]["model"].as_string())
        .join(stage, stage.batch_id == req.batch_id).where(
            stage.name == "image", req.payload["provider"].as_string() == "volcengine_ark",
            stage.result["successful"].as_integer() > 0
        ).order_by(req.terminal_at.desc()).limit(1))).first()
    return ApiResponse.ok(data={
        "adapter_registered": registered, **config,
        "target_models": FEED_SEEDREAM_MODELS,
        "target_watermark": FEED_SEEDREAM_WATERMARK,
        "last_success": {"at": last[0], "model": last[1]} if last else None,
    })
