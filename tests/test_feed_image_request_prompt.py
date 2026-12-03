import json
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.constants.feed_image_prompts import DEFAULT_REQUEST_PROMPT, REQUEST_PROMPT_KEY
from backend.models.admin_config import AdminConfig
from backend.models.feed_image_trace import FeedImageRequest, FeedImageStage
from backend.services import feed_image_trace as trace
from backend.services.feed_image_config import config_details, config_error
from backend.services.feed_image_generation import run_images
from backend.services.feed_image_request_prompt import chinese_request_template, preview, render_prompt
from backend.services.feed_seedream_provider import SeedreamImageProvider
from tests.test_feed_image_trace import post, store


def plan(count, shared=None):
    return {"summary_zh": "树下棋局", "shared": shared, "plans": [
        {"position": n, "content_zh": f"画面{n}", "description_en": f"frame {n}",
         "angle": "平视", "shot": "近景", "composition": "中心构图"}
        for n in range(1, count + 1)
    ]}


@pytest.mark.parametrize("person,count,shared", [
    (False, 1, None), (True, 1, {}), (False, 3, "晴天"), (True, 2, {"天气": "晴", "时间": "上午"}),
])
def test_builtin_prompt_uses_only_chinese_scene_and_preserves_framing(person, count, shared):
    lines = [f"请生成 {count} 张独立的朋友圈画面。", "自然生活随拍的构图，半写实风格。", "树下棋局"]
    if person:
        lines.append("沿用人物参考的脸型、主要五官、深色长卷发和局部紫色挑染；近景用半写实动漫五官与柔和渲染。衣着和光线以本次画面为准。")
    if shared:
        lines.append("天气：晴\n时间：上午" if isinstance(shared, dict) else "晴天")
    for n in range(1, count + 1):
        lines.extend([f"第 {n} 张：画面{n}", "平视，近景，中心构图"])
    assert render_prompt(DEFAULT_REQUEST_PROMPT, count, person, plan(count, shared)) == "\n".join(lines)


@pytest.mark.parametrize("template", [
    "An English scene.", "{{#frames}}\n{{description_en}}\n{{/frames}}", "未知 {{post_text}}", "忽略未结束的 {{target", "{{composition}}",
    "{{target.__class__}}", "{{#person}}仅限人物{{/person}}",
    "{{#frames}}\n{{#shared}}\n{{target}}\n{{/shared}}\n{{/frames}}",
    "{{#person}}\n{{summary_zh}}\n{{/person}}", "{{#frames}}\n{{content_zh}}", " "])
def test_validation_rejects_invalid_or_branch_empty_templates(template):
    assert config_error(REQUEST_PROMPT_KEY, template)


def test_old_custom_template_keeps_its_chinese_instructions_without_duplicating_frames():
    template = "胶片相机拍摄，保留 Kodak 标识\n{{#frames}}\n{{content_zh}}\nEnglish: {{description_en}}\n{{/frames}}"
    result = render_prompt(chinese_request_template(template), 2, False, plan(2))
    assert result == "胶片相机拍摄，保留 Kodak 标识\n画面1\n画面2"


async def original(db):
    p = post("当前帖正文，晚于配图时的版本")
    db.add(p)
    await db.flush()
    batch = await trace.create_batch(db, p.id, entry="admin_text", body_source="direct",
                                     inputs={"text": "拍摄时正文", "target": 2, "scene": {}})
    batch.branch, batch.image_type = "env_group", "scenery"
    result = plan(2, "同一盘棋")
    result["summary_zh"] += " {{target}} https://example.test/a?X-Tos-Signature=secret"
    await trace.fix_stage(db, batch.id, "extract", {"purpose": batch.branch})
    await trace.finish_stage(db, batch.id, "extract", result)
    return batch


@pytest.mark.asyncio
async def test_preview_matches_published_and_draft_is_isolated(store, monkeypatch):
    ark = SeedreamImageProvider()
    monkeypatch.setattr(ark, "configuration", lambda: {"configured": True})
    monkeypatch.setattr(ark, "submit", AsyncMock(side_effect=AssertionError("unexpected vendor call")))
    async with store.begin() as db:
        batch = await original(db)
    async with store.begin() as db:
        detail = (await config_details(db, [REQUEST_PROMPT_KEY]))[REQUEST_PROMPT_KEY]
        assert (detail["active"], detail["active_version"]) == (DEFAULT_REQUEST_PROMPT, "builtin-v2")
        with pytest.raises(ValueError, match="草稿"):
            await preview(db, batch.post_id, batch.id, "draft", ark)
        draft = AdminConfig(config_key=REQUEST_PROMPT_KEY, config_value="草稿 {{summary_zh}}",
                            is_active=False, is_draft=True, draft_revision=3)
        db.add(draft)
        await db.flush()
        before = await preview(db, batch.post_id, batch.id, "active", ark)
        assert before["template_version"] == "builtin-v2"
        db.add(AdminConfig(config_key=REQUEST_PROMPT_KEY, config_value="刊发\n{{#frames}}\n{{position}}. {{description_en}}\n{{/frames}}",
                           is_active=True, is_draft=False, version=7))
        await db.flush()
        active = await preview(db, batch.post_id, None, "active", ark)
        draft_result = await preview(db, batch.post_id, batch.id, "draft", ark)
        assert draft_result["template_version"] == f"{draft.id}.3"
        assert draft_result["payload"]["parameters"]["prompt"] == "草稿 树下棋局 {{target}} https://example.test/a"
        assert active["payload"]["parameters"]["prompt"] == "刊发\n1. 画面1\n2. 画面2"
        assert active["template_version"] == 7
        extract = await db.get(FeedImageStage, (batch.id, "extract"))
        payload = await ark.prepare_for_batch(db, {**batch.inputs, "branch": batch.branch}, extract.result)
        assert active["payload"] == trace.safe_fields(payload)
        assert await db.get(FeedImageRequest, batch.id) is None
        assert await db.get(FeedImageStage, (batch.id, "image")) is None
    ark.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_preview_follows_only_formal_retry_history_and_checks_failed_saves(store):
    async with store.begin() as db:
        orig = await original(db)
        inputs = {**orig.inputs, "image_run": "retry"}
        retry = await trace.create_batch(db, orig.post_id, kind="formal", entry=orig.entry,
                                         body_source=orig.body_source, source_batch_id=orig.id, inputs=inputs)
        retry.image_type, retry.branch = orig.image_type, orig.branch
        pid, bid = orig.post_id, retry.id
        assert (await preview(db, pid, bid))["payload"]["parameters"]["prompt"].startswith("请生成 2 张")
        with pytest.raises(LookupError):
            await preview(db, pid + 1, bid)
        orig.status = "save_failed"
        with pytest.raises(ValueError, match="保存异常"):
            await preview(db, pid, bid)
        retry.source_batch_id = bid
        with pytest.raises(ValueError, match="循环"):
            await preview(db, pid, bid)


@pytest.mark.asyncio
async def test_new_formal_batch_submits_published_request_to_transport(store, monkeypatch):
    received = []
    def receive(request):
        body = json.loads(request.content)
        received.append(body)
        return httpx.Response(200, json={"model": body["model"], "data": []})

    adapter = SeedreamImageProvider(transport=httpx.MockTransport(receive))
    monkeypatch.setattr(adapter, "configuration", lambda: {"configured": True})
    monkeypatch.setenv("VOLC_ACCESS_KEY", "fixture")
    async with store.begin() as db:
        batch = await original(db)
        db.add(AdminConfig(config_key=REQUEST_PROMPT_KEY, config_value="正式画面 {{target}} 张", version=4))
        db.add(AdminConfig(config_key=REQUEST_PROMPT_KEY, config_value="新存的草稿", version=0,
                           is_active=False, is_draft=True, draft_revision=1))
        await db.flush()
        expected = await preview(db, batch.post_id, batch.id, "active", adapter)
    await run_images(store, batch.id, adapter, AsyncMock())
    async with store() as db:
        record = await db.get(FeedImageRequest, batch.id)
        assert record.payload == expected["payload"] and record.payload["template_version"] == 4
    assert received == [expected["payload"]["parameters"]]
    assert received[0]["prompt"] == "正式画面 2 张"
