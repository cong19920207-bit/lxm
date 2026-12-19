# -*- coding: utf-8 -*-
# Prompt 管理：Step5 System、Step5.5 六段模板、Step5.5 总开关；在线测试对接主链 build_chat_prompt

import json
import logging
from datetime import datetime
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.services import step5_reply_config as replies, chat_prompt_governance as governance
from backend.utils.ark_reply_options import search_count, search_sources
from backend.utils.llm_client import llm_client
from backend.services.llm_service import parse_step5_output, Step5ParseError
import httpx
from backend.models.admin_config import AdminConfig
from backend.models.admin_user import AdminUser
from backend.redis_client import get_redis
from backend.constants import (
    ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID,
    ADMIN_ERR_CONFIG_NO_DRAFT_DISCARD,
    ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED,
    ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND,
    ADMIN_ERR_PROMPT_PLACEHOLDER_MISSING,
    ADMIN_ERR_PROMPT_NO_DRAFT_TO_PUBLISH,
)
from backend.schemas.common import ApiResponse
from backend.services.admin_config_service import admin_config_service
from backend.services.prompt_builder import (
    PromptBuilder,
    get_activity_description,
    _generate_time_description,
)
from backend.routers.chat import _build_round_context
from backend.services.step5_5_prompt_fragments import (
    STEP5_5_FRAGMENT_KEYS,
    get_default_step5_5_fragments,
    merge_step5_5_fragments,
    validate_step5_5_fragments_dict,
    validate_step5_system_content,
)
from backend.utils.admin_auth import get_current_admin, require_role

logger = logging.getLogger(__name__)

router = APIRouter()

_READ_ROLES = ("super_admin", "ai_trainer", "observer")
_WRITE_ROLES = ("super_admin", "ai_trainer")

_CONFIG_STEP5 = "step5_system_prompt"
_CONFIG_STEP5_5 = "step5_5_prompt_fragments"
_CONFIG_SWITCH = "step5_5_enabled"


# ──────────────────── 请求模型 ────────────────────


class Step5DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str | None = None
    active_version: int = Field(ge=0)
    include_voice_rules: StrictBool = False
    content: str | None = Field(None, min_length=1)
    model_id: str | None = None
    thinking_enabled: StrictBool | None = None
    reasoning_effort: str | None = None
    web_search_enabled: StrictBool | None = None

    @model_validator(mode='after')
    def valid_changes(self):
        fields = self.model_dump(exclude_unset=True, exclude={"revision","active_version"})
        if not fields or any(value is None for value in fields.values()):
            raise ValueError('请提供需要保存的回复配置')
        if 'content' in fields and not self.content.strip():
            raise ValueError('正文不能为空')
        if 'model_id' in fields and self.model_id not in replies.MODELS:
            raise ValueError('回复型号无效')
        if 'reasoning_effort' in fields:
            if self.reasoning_effort not in replies.EFFORTS:
                raise ValueError('思考档位无效')
            if self.reasoning_effort != 'default' and self.thinking_enabled is False:
                raise ValueError('指定思考强度时需开启思考')
        return self


class Step55FragmentDraftBody(BaseModel):
    content: str = Field(..., min_length=1)


class Step55SwitchDraftBody(BaseModel):
    enabled: bool


class PromptPublishRequest(BaseModel):
    confirm_text: str
    test_passed: bool


class Step5PublishRequest(PromptPublishRequest):
    revision: str | None = None


class PromptRollbackRequest(BaseModel):
    version: int
    confirm_text: str


class Step5HistoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0)
    active_version: int = Field(ge=0)
    revision: str | None = None
    confirm_text: str


class PromptTestRequest(BaseModel):
    test_input: str = Field(..., min_length=1)
    relationship_level: int = Field(1, ge=0, le=3)
    emotion_label: str = Field("平静")
    mock_memories: list[str] = Field(default_factory=list)
    use_draft: bool = False


# ──────────────────── 解析辅助 ────────────────────


def _normalize_switch_enabled(raw: object) -> bool:
    """与 step5_5_service._is_switch_on 语义对齐（简化版，供管理端展示）。"""
    from backend.services.step5_5_service import _is_switch_on

    return _is_switch_on(raw)


def _empty_retrieval_for_test(mem_rows: list[dict]) -> dict:
    return {
        "character_global": [],
        "character_private": [],
        "character_knowledge": [],
        "user": mem_rows,
    }


# ═══════════════════ Step5 System ═══════════════════


@router.get("/prompt/step5", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_prompt(db: AsyncSession = Depends(get_db), admin_user: AdminUser = Depends(get_current_admin)):
    active = await replies.active(db)
    found = await replies.row(db, draft=True)
    draft = replies.draft_view(found)
    if draft and draft["tested"]:
        draft["tested"] = not governance.rejection(replies.unpack(found.config_value),
                                                   await governance.dependencies(db, replies.KEY))
    return ApiResponse.ok(data={**active.fields(), "version": active.version, "has_draft": draft is not None,
                               "draft": draft, "models": replies.MODELS, "baseline_is_builtin": active.version == 0})


@router.get("/prompt/step5/draft", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_draft(db: AsyncSession = Depends(get_db), admin_user: AdminUser = Depends(get_current_admin)):
    return ApiResponse.ok(data=replies.draft_view(await replies.row(db, draft=True)))


@router.put("/prompt/step5/draft", dependencies=[require_role(*_WRITE_ROLES)])
async def put_step5_draft(
    body: Step5DraftBody,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    edits = body.model_dump(exclude_unset=True)
    if edits.get('reasoning_effort', 'default') != 'default':
        edits['thinking_enabled'] = True
    try:
        return ApiResponse.ok(data=await replies.save(db, edits, admin_user.username))
    except replies.InvalidReplyConfig as exc:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message=str(exc))


@router.delete("/prompt/step5/draft", dependencies=[require_role(*_WRITE_ROLES)])
async def delete_step5_draft(
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    await replies.lock_edits(db)
    ok = await admin_config_service.discard_draft(db, _CONFIG_STEP5)
    if not ok:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_NO_DRAFT_DISCARD)
    return ApiResponse.ok(message="草稿已丢弃")


@router.post("/prompt/step5/publish", dependencies=[require_role(*_WRITE_ROLES)])
async def publish_step5(
    body: Step5PublishRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认发布")
    if not body.test_passed:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message="请先测试通过后再发布")

    await replies.lock_edits(db)
    found = await replies.row(db, draft=True, lock=True)
    draft = replies.draft_view(found)
    if draft is None:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_NO_DRAFT_TO_PUBLISH)
    value = replies.unpack(found.config_value)
    error = governance.rejection(value, await governance.dependencies(db, replies.KEY, lock=True))
    if error:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message=error)
    if not draft['tested'] or body.revision != draft['revision']:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message="草稿尚未通过测试或版本已变化，请重新测试")
    selected = replies.resolve(draft['config_value'])
    err = validate_step5_system_content(selected.content)
    if err:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_PLACEHOLDER_MISSING, message=err)
    return ApiResponse.ok(data=await replies.publish(db, selected, admin_user, request, verified=value))


@router.get("/prompt/step5/history", dependencies=[require_role(*_READ_ROLES)])
async def step5_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    result = await admin_config_service.get_version_history(db, _CONFIG_STEP5, page, page_size)
    deps = await governance.dependencies(db, replies.KEY)
    versions = [r["version"] for r in result["list"]]
    values = {r.version:replies.unpack(r.config_value) for r in await db.scalars(select(AdminConfig).where(
        AdminConfig.config_key == _CONFIG_STEP5, AdminConfig.is_draft.is_(False), AdminConfig.version.in_(versions)))}
    for item in result["list"]:
        item["rollback_error"] = governance.rejection(values.get(item["version"],{}), deps)
    return ApiResponse.ok(data=result)


@router.get("/prompt/step5/history/{version}", dependencies=[require_role(*_READ_ROLES)])
async def step5_history_detail(
    version: int,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    stmt = select(AdminConfig).where(
        AdminConfig.config_key == _CONFIG_STEP5,
        AdminConfig.version == version,
        AdminConfig.is_draft == False,  # noqa: E712
    )
    result = await db.execute(stmt)
    row = result.scalars().first()
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND, message=f"版本 V{version} 不存在")
    content = replies.resolve(row.config_value, row.version).fields()
    return ApiResponse.ok(data={
        "version": row.version,
        "is_active": row.is_active,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "content": content,
    })


@router.post("/prompt/step5/rollback", dependencies=[require_role(*_WRITE_ROLES)])
async def step5_rollback(
    body: Step5HistoryRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认回滚")
    await replies.lock_edits(db)
    target = await replies.row(db, version=body.version, lock=True)
    if target is None:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND, message=f"版本 V{body.version} 不存在")
    draft = replies.draft_view(await replies.row(db, draft=True, lock=True))
    if (body.active_version != (await replies.active(db,lock=True)).version
            or body.revision != (draft or {}).get("revision")):
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message=governance.CONFLICT)
    value = replies.unpack(target.config_value)
    error = governance.rejection(value, await governance.dependencies(db, replies.KEY, lock=True))
    if error:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message=error)
    selected = replies.resolve(value, target.version)
    return ApiResponse.ok(data=await replies.publish(db, selected, admin_user, request,
                          rollback_version=target.version, verified=value))


@router.post("/prompt/step5/restore", dependencies=[require_role(*_WRITE_ROLES)])
async def step5_restore(body: Step5HistoryRequest, db: AsyncSession = Depends(get_db),
                        admin_user: AdminUser = Depends(get_current_admin)):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID)
    await replies.lock_edits(db)
    target = await replies.row(db, version=body.version, lock=True)
    if not target:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND)
    value = replies.unpack(target.config_value)
    try:
        edits = dict(replies.resolve(value).fields(), revision=body.revision, active_version=body.active_version)
        saved = await replies.save(db, edits, admin_user.username, restore=value)
    except replies.InvalidReplyConfig as exc:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message=str(exc))
    return ApiResponse.ok(data=saved)


@router.get("/prompt/step5-5/fragments", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_5_fragments(admin_user: AdminUser = Depends(get_current_admin)):
    detail = await admin_config_service.get_active_config_detail(_CONFIG_STEP5_5)
    draft = await admin_config_service.get_draft(_CONFIG_STEP5_5)

    defaults = get_default_step5_5_fragments()
    merged = dict(defaults)
    version = 0

    if detail and detail.get("content") is not None:
        raw = detail["content"]
        if isinstance(raw, dict):
            merged = merge_step5_5_fragments(raw)
        version = int(detail.get("version") or 0)

    return ApiResponse.ok(data={
        "version": version,
        "has_draft": draft is not None,
        "fragments": merged,
        "fragment_keys": list(STEP5_5_FRAGMENT_KEYS),
    })


@router.get("/prompt/step5-5/draft", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_5_draft(admin_user: AdminUser = Depends(get_current_admin)):
    return ApiResponse.ok(data=await admin_config_service.get_draft(_CONFIG_STEP5_5))


@router.put("/prompt/step5-5/draft/{fragment_key}", dependencies=[require_role(*_WRITE_ROLES)])
async def put_step5_5_fragment_draft(
    fragment_key: str,
    body: Step55FragmentDraftBody,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if fragment_key not in STEP5_5_FRAGMENT_KEYS:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_PLACEHOLDER_MISSING, message=f"未知片段 key：{fragment_key}")

    draft = await admin_config_service.get_draft(_CONFIG_STEP5_5)
    if draft and draft.get("config_value"):
        current = draft["config_value"]
        if isinstance(current, str):
            try:
                current = json.loads(current)
            except (json.JSONDecodeError, TypeError):
                current = {}
        if not isinstance(current, dict):
            current = {}
    else:
        active = await admin_config_service.get_active_config(_CONFIG_STEP5_5)
        if isinstance(active, dict):
            current = dict(active)
        else:
            current = {}

    base = merge_step5_5_fragments(current)
    base[fragment_key] = body.content
    payload = json.dumps(base, ensure_ascii=False)

    result = await admin_config_service.save_draft(
        db, _CONFIG_STEP5_5, payload, admin_user.username,
    )
    return ApiResponse.ok(data=result)


@router.delete("/prompt/step5-5/draft", dependencies=[require_role(*_WRITE_ROLES)])
async def delete_step5_5_draft(
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    ok = await admin_config_service.discard_draft(db, _CONFIG_STEP5_5)
    if not ok:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_NO_DRAFT_DISCARD)
    return ApiResponse.ok(message="草稿已丢弃")


@router.post("/prompt/step5-5/publish", dependencies=[require_role(*_WRITE_ROLES)])
async def publish_step5_5(
    body: PromptPublishRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认发布")
    if not body.test_passed:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED, message="请先测试通过后再发布")

    draft = await admin_config_service.get_draft(_CONFIG_STEP5_5)
    if not draft:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_NO_DRAFT_TO_PUBLISH)

    draft_val = draft.get("config_value")
    if not isinstance(draft_val, dict):
        return ApiResponse.fail(ADMIN_ERR_PROMPT_PLACEHOLDER_MISSING, message="Step5.5 草稿格式无效")

    err = validate_step5_5_fragments_dict(draft_val)
    if err:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_PLACEHOLDER_MISSING, message=err)

    config_value = json.dumps(draft_val, ensure_ascii=False)

    stmt = select(AdminConfig).where(
        AdminConfig.config_key == _CONFIG_STEP5_5,
        AdminConfig.is_active == True,   # noqa: E712
        AdminConfig.is_draft == False,    # noqa: E712
    )
    active_result = await db.execute(stmt)
    active_config = active_result.scalars().first()
    before_value = active_config.config_value if active_config else None

    result = await admin_config_service.publish_config(
        db=db,
        config_key=_CONFIG_STEP5_5,
        config_value=config_value,
        admin_user=admin_user,
        before_value=before_value,
        request=request,
        target_description="发布 Step5.5 六段模板（step5_5_prompt_fragments）",
    )
    return ApiResponse.ok(data=result)


@router.get("/prompt/step5-5/history", dependencies=[require_role(*_READ_ROLES)])
async def step5_5_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    result = await admin_config_service.get_version_history(db, _CONFIG_STEP5_5, page, page_size)
    return ApiResponse.ok(data=result)


@router.get("/prompt/step5-5/history/{version}", dependencies=[require_role(*_READ_ROLES)])
async def step5_5_history_detail(
    version: int,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    stmt = select(AdminConfig).where(
        AdminConfig.config_key == _CONFIG_STEP5_5,
        AdminConfig.version == version,
        AdminConfig.is_draft == False,  # noqa: E712
    )
    result = await db.execute(stmt)
    row = result.scalars().first()
    if row is None:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND, message=f"版本 V{version} 不存在")
    try:
        content = json.loads(row.config_value) if row.config_value else {}
    except (json.JSONDecodeError, TypeError):
        content = row.config_value
    return ApiResponse.ok(data={
        "version": row.version,
        "is_active": row.is_active,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "content": content,
    })


@router.post("/prompt/step5-5/rollback", dependencies=[require_role(*_WRITE_ROLES)])
async def step5_5_rollback(
    body: PromptRollbackRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认回滚")
    try:
        result = await admin_config_service.rollback_config(
            db=db,
            config_key=_CONFIG_STEP5_5,
            version=body.version,
            admin_user=admin_user,
            request=request,
        )
    except ValueError as e:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND, message=str(e))
    return ApiResponse.ok(data=result)


# ═══════════════════ Step5.5 总开关 ═══════════════════


@router.get("/prompt/step5-5-switch", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_5_switch(admin_user: AdminUser = Depends(get_current_admin)):
    detail = await admin_config_service.get_active_config_detail(_CONFIG_SWITCH)
    draft = await admin_config_service.get_draft(_CONFIG_SWITCH)

    enabled = False
    version = 0
    if detail and detail.get("content") is not None:
        enabled = _normalize_switch_enabled(detail["content"])
        version = int(detail.get("version") or 0)

    draft_enabled = None
    if draft and draft.get("config_value") is not None:
        draft_enabled = _normalize_switch_enabled(draft["config_value"])

    return ApiResponse.ok(data={
        "version": version,
        "has_draft": draft is not None,
        "enabled": enabled,
        "draft_enabled": draft_enabled,
    })


@router.get("/prompt/step5-5-switch/draft", dependencies=[require_role(*_READ_ROLES)])
async def get_step5_5_switch_draft(admin_user: AdminUser = Depends(get_current_admin)):
    return ApiResponse.ok(data=await admin_config_service.get_draft(_CONFIG_SWITCH))


@router.put("/prompt/step5-5-switch/draft", dependencies=[require_role(*_WRITE_ROLES)])
async def put_step5_5_switch_draft(
    body: Step55SwitchDraftBody,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    payload = json.dumps({"enabled": body.enabled}, ensure_ascii=False)
    result = await admin_config_service.save_draft(
        db, _CONFIG_SWITCH, payload, admin_user.username,
    )
    return ApiResponse.ok(data=result)


@router.delete("/prompt/step5-5-switch/draft", dependencies=[require_role(*_WRITE_ROLES)])
async def delete_step5_5_switch_draft(
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    ok = await admin_config_service.discard_draft(db, _CONFIG_SWITCH)
    if not ok:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_NO_DRAFT_DISCARD)
    return ApiResponse.ok(message="草稿已丢弃")


@router.post("/prompt/step5-5-switch/publish", dependencies=[require_role(*_WRITE_ROLES)])
async def publish_step5_5_switch(
    body: PromptPublishRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认发布")
    # 布尔开关：不要求先跑主链 LLM 测试，以确认弹窗为准

    draft = await admin_config_service.get_draft(_CONFIG_SWITCH)
    if not draft:
        return ApiResponse.fail(ADMIN_ERR_PROMPT_NO_DRAFT_TO_PUBLISH)

    draft_val = draft.get("config_value")
    config_value = (
        json.dumps(draft_val, ensure_ascii=False)
        if isinstance(draft_val, (dict, list))
        else (draft_val if isinstance(draft_val, str) else json.dumps(draft_val))
    )

    stmt = select(AdminConfig).where(
        AdminConfig.config_key == _CONFIG_SWITCH,
        AdminConfig.is_active == True,   # noqa: E712
        AdminConfig.is_draft == False,    # noqa: E712
    )
    active_result = await db.execute(stmt)
    active_config = active_result.scalars().first()
    before_value = active_config.config_value if active_config else None

    result = await admin_config_service.publish_config(
        db=db,
        config_key=_CONFIG_SWITCH,
        config_value=config_value,
        admin_user=admin_user,
        before_value=before_value,
        request=request,
        target_description="发布 Step5.5 总开关（step5_5_enabled）",
    )
    return ApiResponse.ok(data=result)


@router.get("/prompt/step5-5-switch/history", dependencies=[require_role(*_READ_ROLES)])
async def step5_5_switch_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    result = await admin_config_service.get_version_history(db, _CONFIG_SWITCH, page, page_size)
    return ApiResponse.ok(data=result)


@router.post("/prompt/step5-5-switch/rollback", dependencies=[require_role(*_WRITE_ROLES)])
async def step5_5_switch_rollback(
    body: PromptRollbackRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    if body.confirm_text != "CONFIRM":
        return ApiResponse.fail(ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, message="请输入CONFIRM确认回滚")
    try:
        result = await admin_config_service.rollback_config(
            db=db,
            config_key=_CONFIG_SWITCH,
            version=body.version,
            admin_user=admin_user,
            request=request,
        )
    except ValueError as e:
        return ApiResponse.fail(ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND, message=str(e))
    return ApiResponse.ok(data=result)


# ═══════════════════ 在线测试：主链 Prompt ═══════════════════


@router.post("/prompt/test", dependencies=[require_role(*_WRITE_ROLES)])
async def test_prompt(
    body: PromptTestRequest,
    db: AsyncSession = Depends(get_db),
    admin_user: AdminUser = Depends(get_current_admin),
):
    """
    使用 PromptBuilder.build_chat_prompt 拼装与线上一致的 Step5 主链 Prompt，
    再调用 LLM（Step5 JSON 解析）。
    """
    relationship_info = SimpleNamespace(
        level=body.relationship_level,
        growth_value=0,
        last_interaction_at=datetime.utcnow(),
        consecutive_login_days=1,
        relation_description=None,
        user_description=None,
        user_hobby_name=None,
        user_real_name=None,
        character_purpose=None,
        character_attitude=None,
    )

    memories = [{"content": m, "score": 0.9} for m in body.mock_memories]

    td = _generate_time_description()
    ad = await get_activity_description()
    round_ctx = _build_round_context(relationship_info, td, ad)

    revision = test_run = None
    if body.use_draft:
        snapshot = await replies.start_test(db)
        if snapshot is None:
            return ApiResponse.fail(ADMIN_ERR_PROMPT_NO_DRAFT_TO_PUBLISH, message='没有已保存的 Step 5 草稿')
        selected, revision, test_run = snapshot
    else:
        selected = await replies.active(db)

    builder = PromptBuilder(db=db)
    full_prompt = await builder.build_legacy_mock_prompt(
        user_id=1,
        user_input=body.test_input,
        memories=memories,
        recent_conversations=[],
        relationship_info=relationship_info,
        emotion_context={"label": body.emotion_label, "confidence": 0.85},
        round_context=round_ctx,
        retrieval_results=_empty_retrieval_for_test(memories),
        system_prompt_override=governance.protocol.derive(selected.content, selected.version).text,
    )

    await db.commit()  # Finish all snapshot reads before the provider call.
    info = dict(source="draft" if body.use_draft else "active", version=selected.version if not body.use_draft else None,
                revision=revision, request_model=selected.model_id, thinking_enabled=selected.thinking_enabled,
                reasoning_effort=selected.reasoning_effort, web_search_enabled=selected.web_search_enabled,
                web_search_count=None, search_sources=[],
                provider_model=None, reasoning_tokens=None, success=False, publish_ready=False, error=None)
    try:
        result = await llm_client.chat_completion(full_prompt, model=selected.model_id, thinking=selected.thinking_enabled,
                                                  reasoning_effort=selected.reasoning_effort,
                                                  web_search_enabled=selected.web_search_enabled)
        info['provider_model'] = result.get('model')
        usage = result.get('usage') or {}
        info['reasoning_tokens'] = (usage.get('completion_tokens_details') or {}).get('reasoning_tokens')
        info['web_search_count'] = search_count(result)
        if info['provider_model'] != selected.model_id:
            raise ValueError('provider_model_mismatch')
        message = result['choices'][0]['message']
        info['search_sources'] = search_sources(message)
        parsed = parse_step5_output(message['content'])
        ai_reply = "\n".join(m.content for m in parsed.messages)
        info['success'] = True
        if body.use_draft and not governance.valid_step5_reply(message["content"]):
            info["error"] = "本次返回不符合普通聊天协议，请核对语音选择、收听动作和加工判断"
        elif body.use_draft and selected.web_search_enabled and not info['web_search_count']:
            info['error'] = '草稿需要实际搜索回执。请用明确要求查询公开资料的问题测试，并核对豆包搜索 Custom 开通状态。'
        elif body.use_draft:
            info['publish_ready'] = await replies.finish_test(db, revision, test_run, info['provider_model'],
                                                              search_count=info['web_search_count'])
            if not info['publish_ready']:
                info['error'] = '草稿已变化或有更新的测试，请重新测试'
    except httpx.HTTPStatusError as exc:
        code = None
        try:
            code = exc.response.json()['error']['code']
        except (KeyError, TypeError, ValueError):
            pass
        info['error'] = f'模型调用失败（HTTP {exc.response.status_code}，{str(code or "provider_error")[:80]}）'
    except httpx.TimeoutException:
        info['error'] = '模型调用超时'
    except (Step5ParseError, KeyError, IndexError, TypeError, AttributeError):
        info['error'] = '模型最终正文未通过 Step 5 解析'
    except ValueError:
        info['error'] = '模型响应或返回型号无效'
    except httpx.RequestError:
        info['error'] = '模型连接失败'
    if not info['success']:
        return ApiResponse.ok(data={'test_result': info, 'ai_reply': '', 'full_prompt': full_prompt,
                                   'token_estimate': round(len(full_prompt) * 1.5)})

    redis = await get_redis()
    style_keywords = await admin_config_service._get_keywords(redis, "style_violation_keywords")
    boundary_keywords = await admin_config_service._get_keywords(redis, "persona_boundary_keywords")

    style_score, style_violations = admin_config_service._score_style(ai_reply, style_keywords)
    boundary_score, boundary_violations = admin_config_service._score_boundary(ai_reply, boundary_keywords)
    emotion_score = admin_config_service._score_emotion(ai_reply, body.emotion_label)

    total_score = round(style_score * 0.4 + boundary_score * 0.4 + emotion_score * 0.2)

    if total_score >= 80:
        level = "高"
    elif total_score >= 60:
        level = "中"
    else:
        level = "低"

    all_violations = style_violations + boundary_violations

    banned_keywords = await admin_config_service._get_keywords(redis, "banned_keywords")
    hit_banned = [kw for kw in banned_keywords if kw in ai_reply]
    is_safe = len(hit_banned) == 0
    safety_reason = f"命中违禁词：{'、'.join(hit_banned)}" if hit_banned else ""

    token_estimate = round(len(full_prompt) * 1.5)

    return ApiResponse.ok(data={
        "test_result": info,
        "full_prompt": full_prompt,
        "ai_reply": ai_reply,
        "persona_match": {
            "total_score": total_score,
            "level": level,
            "style_score": style_score,
            "boundary_score": boundary_score,
            "emotion_score": emotion_score,
            "violations": all_violations,
        },
        "content_safety": {
            "is_safe": is_safe,
            "reason": safety_reason,
        },
        "token_estimate": token_estimate,
    })
