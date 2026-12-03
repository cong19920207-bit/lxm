"""在同一次数据库读取中固定指定用途的 Prompt、模型及各自版本。"""

import re

from sqlalchemy import or_, select

from backend.constants.feed_image_prompts import DEFAULT_REQUEST_PROMPT, MODEL_KEYS, PROMPT_KEYS, REQUEST_PROMPT_KEY
from backend.models.admin_config import AdminConfig
from backend.services.feed_image_request_prompt import chinese_request_template, parse_template


def config_error(key, value):
    if not isinstance(value, str) or not value.strip():
        return "配图配置必须为非空文本"
    if key == REQUEST_PROMPT_KEY:
        try:
            parse_template(value)
        except ValueError as exc:
            return str(exc)
    if key in MODEL_KEYS.values() and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value):
        return "文本模型标识格式无效"
    if key in PROMPT_KEYS.values() and re.search(r"\{\{\s*[\w.]+\s*\}\}", value):
        return "配图变量通过 JSON 用户消息传入，不支持模板占位符"
    return None


async def config_details(db, keys):
    rows = await db.scalars(select(AdminConfig).where(
        AdminConfig.config_key.in_(keys), or_(AdminConfig.is_active.is_(True), AdminConfig.is_draft.is_(True))
    ).order_by(AdminConfig.id))
    values = {key: {"active": None, "active_version": None, "draft": None, "draft_version": None,
                    "has_draft": False} for key in keys}
    for row in rows:
        target = values[row.config_key]
        value = chinese_request_template(row.config_value) if row.config_key == REQUEST_PROMPT_KEY else row.config_value
        if row.is_draft:
            target.update(draft=value, has_draft=True,
                          draft_version=f"{row.id}.{row.draft_revision or 1}")
        else:
            target.update(active=value, active_version=row.version)
    if REQUEST_PROMPT_KEY in values and values[REQUEST_PROMPT_KEY]["active_version"] is None:
        values[REQUEST_PROMPT_KEY].update(active=DEFAULT_REQUEST_PROMPT, active_version="builtin-v2")
    return values


async def request_template(db, source):
    if source not in ("active", "draft"):
        raise ValueError("请选择生效模板或已保存草稿")
    detail = (await config_details(db, (REQUEST_PROMPT_KEY,)))[REQUEST_PROMPT_KEY]
    value = detail[source]
    if not isinstance(value, str) or not value.strip():
        raise ValueError("缺少已保存的生图请求草稿" if source == "draft" else "生效模板内容为空")
    return value, detail[source + "_version"]


async def text_snapshot(db, purpose, source, inputs):
    if purpose not in PROMPT_KEYS or source not in ("active", "draft"):
        raise ValueError("无效的配图用途或配置来源")
    prompt_key, model_key = PROMPT_KEYS[purpose], MODEL_KEYS[purpose]
    pair = await config_details(db, (prompt_key, model_key))
    snap = {"purpose": purpose, "source": source, "inputs": inputs}
    for label, key in (("prompt", prompt_key), ("model", model_key)):
        value = pair[key][source]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"缺少{'已保存草稿' if source == 'draft' else '生效配置'}：{key}")
        snap[label] = value
        snap[label + "_key"] = key
        snap[label + "_version"] = pair[key][source + "_version"]
    return snap
