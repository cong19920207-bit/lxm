"""用已保存的逐图计划渲染 Seedream 请求模板。块标记独占一行，数据只替换一次。"""
import re

from sqlalchemy import select

from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin, FeedImageStage
from backend.models.feed_post import FeedPost
from backend.services.feed_image_plan import branch_for, validate_chinese_framing
from backend.services.feed_image_trace import safe_fields


_BLOCK = re.compile(r"\{\{([#/])(person|shared|frames)\}\}")
_VARIABLE = re.compile(r"\{\{([a-z_]+)\}\}")
_GLOBAL_KEYS = {"target", "summary_zh", "shared"}
_FRAME_KEYS = {"position", "content_zh", "angle", "shot", "composition"}


def chinese_request_template(template):
    """兼容已保存的旧模板。保留自定义画面要求，旧请求快照不经过此处。"""
    legacy = "{{description_en}}"
    if not isinstance(template, str) or legacy not in template:
        return template
    def update_frames(match):
        body = match.group(1)
        has_chinese_scene = "{{content_zh}}" in body
        lines = []
        for line in body.splitlines(keepends=True):
            if legacy not in line:
                lines.append(line)
                continue
            line = re.sub(r"(?:英文(?:画面|场景)?(?:描述)?|English(?: description)?)\s*[:：]\s*(?=\{\{description_en\}\})",
                          "", line, flags=re.IGNORECASE)
            if has_chinese_scene and line.strip() == legacy:
                continue
            replacement = "" if "{{content_zh}}" in line else "{{content_zh}}"
            lines.append(line.replace(legacy, replacement))
        return "{{#frames}}" + "".join(lines) + "{{/frames}}"

    return re.sub(r"\{\{#frames\}\}(.*?)\{\{/frames\}\}", update_frames, template, flags=re.DOTALL)


def _check_chinese_prose(text):
    # 中文描述可以带品牌、焦段等拉丁字符，独立的英文章节不进入新请求。
    for sentence in re.split(r"[\n。！？]", text):
        if re.search(r"[A-Za-z]", sentence) and not re.search(r"[\u3400-\u9fff]", sentence):
            raise ValueError("生图提示词请使用中文描述画面")


def parse_template(template):
    if not isinstance(template, str) or not template.strip():
        raise ValueError("生图请求模板不能为空")
    if len(template.encode("utf-8")) > 65535:
        raise ValueError("生图请求模板超过数据库可保存的 65535 字节")
    sections = []
    block, lines = None, []
    applies_to_all = False
    for number, line in enumerate(template.split("\n"), 1):
        marker = _BLOCK.fullmatch(line.strip())
        if marker:
            action, name = marker.groups()
            if (action == "#" and block) or (action == "/" and block != name):
                raise ValueError(f"第 {number} 行的模板块嵌套或结束位置错误")
            if lines:
                sections.append((block, lines))
            block, lines = (name if action == "#" else None), []
            continue
        plain = _VARIABLE.sub("", line)
        if "{{" in plain or "}}" in plain:
            raise ValueError(f"第 {number} 行模板标记无效，块标记须独占一行")
        keys = set(_VARIABLE.findall(line))
        allowed = _GLOBAL_KEYS | _FRAME_KEYS if block == "frames" else _GLOBAL_KEYS
        if keys - allowed:
            raise ValueError(f"第 {number} 行含未知或位置错误的变量：{', '.join(sorted(keys - allowed))}")
        _check_chinese_prose(_VARIABLE.sub("画面", line))
        # 无人单图可能没有 shared，其余分支只会在此基础上增加内容。
        if block in (None, "frames") and (plain.strip() or keys - {"shared"}):
            applies_to_all = True
        lines.append(line)
    if block:
        raise ValueError(f"模板块 {block} 缺少结束标记")
    if not applies_to_all:
        raise ValueError("生图请求模板须为没有共同约束的环境单图提供内容")
    if lines:
        sections.append((None, lines))
    return sections


def render_prompt(template, count, person, plan):
    # 已保存的老提炼可能含英文取景。只有拼装新请求时才在此复核。
    for position, frame in enumerate(plan["plans"], 1):
        validate_chinese_framing(frame, position)
    shared = plan.get("shared")
    if isinstance(shared, dict):
        shared = "\n".join(f"{key}：{value}" for key, value in shared.items())
    context = {"target": count, "summary_zh": plan["summary_zh"], "shared": shared or ""}
    result = []
    for block, lines in parse_template(template):
        if (block == "person" and not person) or (block == "shared" and not shared):
            continue
        for frame in plan["plans"] if block == "frames" else ({},):
            values = {**frame, **context}
            result.extend(_VARIABLE.sub(lambda match: str(values[match[1]]), line) for line in lines)
    prompt = "\n".join(result)
    _check_chinese_prose(prompt)
    return prompt


async def preview(db, post_id, source_batch_id=None, template_source="active", provider=None):
    """仅读取指定帖子的正式提炼结果，使用与新正式请求一致的字段构造器。"""
    from backend.services.feed_image_config import request_template
    from backend.services.feed_image_history import current_posts
    from backend.services.feed_seedream_provider import SeedreamImageProvider

    query = current_posts(select(FeedPost, FeedImageOrigin, FeedImageBatch).select_from(FeedPost))
    row = (await db.execute(query.where(FeedPost.id == post_id))).one_or_none()
    if row is None:
        raise LookupError("未找到目标帖子")
    post, origin, batch = row
    if source_batch_id is not None:
        batch = await db.get(FeedImageBatch, source_batch_id)
        if batch is None or batch.post_id != post.id or batch.kind != "formal":
            raise LookupError("未找到对应帖子的正式批次")
    if batch is None or post.media_kind == "video" or (origin and origin.reason == "uploaded_media"):
        raise ValueError("该帖子缺少可用于生图调试的正式配图批次")
    visited = set()
    while True:
        if batch.status == "save_failed":
            raise ValueError("正式批次存在保存异常，请在恢复后调试")
        if batch.id in visited:
            raise ValueError("正式批次的来源记录存在循环")
        visited.add(batch.id)
        stage = await db.get(FeedImageStage, (batch.id, "extract"))
        if stage is not None or batch.inputs.get("image_run") != "retry" or not batch.source_batch_id:
            break
        batch = await db.get(FeedImageBatch, batch.source_batch_id)
        if batch is None or batch.post_id != post.id or batch.kind != "formal":
            raise ValueError("缺少同一帖子的来源正式批次")
    if not stage or stage.status != "success" or not isinstance(stage.result, dict):
        raise ValueError("所选正式批次缺少已保存的成功提炼结果")
    facts = batch.inputs
    if not isinstance(facts, dict) or not isinstance(facts.get("text"), str):
        raise ValueError("所选正式批次缺少原始上下文")
    branch = branch_for(batch.image_type, facts.get("target"))
    if branch != batch.branch or (stage.result.get("branch") and stage.result["branch"] != branch):
        raise ValueError("正式提炼分支与原始类型或张数不一致")
    inputs = {**facts, "image_type": batch.image_type, "branch": branch}
    template, version = await request_template(db, template_source)
    adapter = provider or SeedreamImageProvider()
    try:
        payload = adapter.prepare_preview(inputs, stage.result, template=template)
    except (KeyError, TypeError) as exc:
        raise ValueError("所选正式批次的提炼结果字段不完整") from exc
    payload["template_version"] = version
    return {"payload": safe_fields(payload), "template_version": version, "template_source": template_source}
