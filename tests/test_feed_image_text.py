"""STEP-004。在 HTTP 传输边界记录请求，不调用外部提供商。"""
import asyncio
import json

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from backend.constants.feed_image_prompts import PURPOSES
from backend.services import feed_image_text as text, feed_image_trace as trace
from backend.utils import deepseek_client as transport
from tests.test_feed_image_trace import batch, post, store


def snap(purpose="route", source="active", mark="old"):
    return {"purpose": purpose, "source": source, "model": "model-" + mark, "model_version": 2,
            "prompt": "prompt-" + mark, "prompt_version": 3, "inputs": {"text": "原正文", "target": 2}}


async def make(store, kind="formal"):
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        return await batch(db, p.id, kind=kind)


def reply(content="ok"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def validate(raw, _):
    if raw != "ok":
        raise ValueError("无效")
    return {"valid": True}


def capture(monkeypatch, func):
    client = httpx.AsyncClient(transport=httpx.MockTransport(func))
    monkeypatch.setattr(transport.deepseek_client, "_client", client)
    monkeypatch.setattr(transport, "get_deepseek_base_url", lambda: "https://test.invalid")
    monkeypatch.setattr(transport, "get_deepseek_api_key", lambda: "fixture")
    return client


@pytest.mark.asyncio
async def test_transport_stops_after_success_and_pins_next_stage_independently(store, monkeypatch):
    b = await make(store)
    bodies = []
    async def handle(request):
        bodies.append(json.loads(request.content))
        assert request.extensions["timeout"]["read"] == 90
        return reply("bad" if len(bodies) == 1 else "ok")
    async with capture(monkeypatch, handle):
        assert (await text.run_text(store, b.id, "route", snap(), validate)).status == "success"
        assert (await text.run_text(store, b.id, "route", snap(mark="new"), validate)).status == "success"
        assert (await text.run_text(store, b.id, "extract", snap("env_group", mark="new"), validate)).status == "success"
    assert [(body["model"], body["messages"][0]["content"]) for body in bodies] == [
        ("model-old", "prompt-old"), ("model-old", "prompt-old"), ("model-new", "prompt-new")]
    async with store() as db:
        history = await trace.read_batch(db, b.post_id, b.id)
        assert [a["status"] for a in history["attempts"]] == ["invalid", "accepted", "accepted"]


@pytest.mark.asyncio
async def test_transport_absolute_timeout_with_virtual_clock(store, monkeypatch):
    b = await make(store)
    calls = []
    loop = asyncio.get_running_loop()
    real_time = loop.time
    offset = 0
    monkeypatch.setattr(loop, "time", lambda: real_time()+offset)
    async def handle(request):
        nonlocal offset
        calls.append(request.extensions["timeout"]["read"])
        offset += 90
        # 等到调用器的绝对时限取消传输；单纯的 HTTP 分段超时不会触发本断言。
        await asyncio.Future()
    async with capture(monkeypatch, handle):
        out = await text.run_text(store, b.id, "extract", snap("env_group"), validate)
    assert out.status == "exhausted" and out.result == {"last_error": "timeout", "attempts": 4}
    assert calls == [90] * 4


@pytest.mark.asyncio
async def test_interrupted_business_call_and_http_retries_share_budget(store, monkeypatch):
    b = await make(store)
    bodies = []
    async def handle(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(503)
    save = text._save_receipt
    async def interrupt_after_receipt(*args):
        await save(*args)
        raise asyncio.CancelledError
    async with capture(monkeypatch, handle):
        with monkeypatch.context() as mp:
            mp.setattr(text, "_save_receipt", interrupt_after_receipt)
            with pytest.raises(asyncio.CancelledError):
                await text.run_text(store, b.id, "route", snap(), validate)
        for _ in range(2):
            assert (await text.run_text(store, b.id, "route", snap(mark="changed"), validate)).status == "exhausted"
        assert (await text.run_text(store, b.id, "extract", snap("person_group"), validate)).status == "exhausted"
    assert len(bodies) == 6 and {body["model"] for body in bodies} == {"model-old"}
    async with store() as db:
        stages = (await trace.read_batch(db, b.post_id, b.id))["stages"]
        assert (stages["route"]["attempts"], stages["extract"]["attempts"]) == (2, 4)


@pytest.mark.asyncio
async def test_every_formal_and_draft_purpose_uses_actual_supplied_values(store, monkeypatch):
    sent = []
    async def handle(request):
        sent.append(json.loads(request.content))
        return reply()
    async with capture(monkeypatch, handle):
        for source, kind in (("draft", "trial"), ("active", "formal")):
            for purpose in PURPOSES:
                b = await make(store, kind)
                conf = snap(purpose, source, mark=source+purpose)
                out = await text.run_text(store, b.id, "route" if purpose == "route" else "extract", conf, validate)
                assert out.status == "success"
                assert sent[-1]["model"] == conf["model"]
                assert sent[-1]["messages"][0]["content"] == conf["prompt"]
                assert json.loads(sent[-1]["messages"][1]["content"]) == conf["inputs"]
    assert len(sent) == 10


@pytest.mark.asyncio
async def test_saving_failure_resumes_durable_result_without_another_http_call(store, monkeypatch):
    b = await make(store)
    calls = []
    async def handle(request):
        calls.append(1)
        return reply()
    async def fail(*args):
        raise OperationalError("test_save", {}, Exception("注入短暂存储错误"))
    async with capture(monkeypatch, handle):
        with monkeypatch.context() as mp:
            mp.setattr(trace, "finish_stage", fail)
            assert (await text.run_text(store, b.id, "route", snap(), validate)).status == "save_failed"
        async with store() as db:
            rec = await trace.read_batch(db, b.post_id, b.id)
            assert rec["resume_at"] == "route_save"
            assert rec["stages"]["route"]["result"] is None
        assert (await text.run_text(store, b.id, "route", snap(mark="changed"), validate)).result == {"valid": True}
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_config_publication_during_route_only_changes_unstarted_extraction(store, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend.constants.feed_image_prompts import PROMPT_KEYS, MODEL_KEYS
    from backend.models.admin_config import AdminConfig
    from backend.models.admin_operation_log import AdminOperationLog
    from backend.services import admin_config_service as configs
    from backend.services.feed_image_config import text_snapshot

    b = await make(store)
    engine = store.kw["bind"]
    async with engine.begin() as conn:
        await conn.run_sync(AdminOperationLog.__table__.create)
    actor = SimpleNamespace(username="trainer", id=1, role="ai_trainer")
    monkeypatch.setattr(configs, "get_redis", AsyncMock(return_value=AsyncMock()))
    async with store.begin() as db:
        for purpose in ("route", "env_group"):
            for key in (PROMPT_KEYS[purpose], MODEL_KEYS[purpose]):
                db.add(AdminConfig(config_key=key, config_value="old:"+key, version=1))
    async with store() as db:
        first = await text_snapshot(db, "route", "active", {"text":"最终正文"})
    sent = []
    async def handle(request):
        sent.append(json.loads(request.content))
        if len(sent) == 1:
            async with store.begin() as db:
                for purpose in ("route", "env_group"):
                    for key in (PROMPT_KEYS[purpose], MODEL_KEYS[purpose]):
                        await configs.admin_config_service.publish_config(db, key, "new:"+key, actor)
            return reply("")
        return reply()
    async with capture(monkeypatch, handle):
        assert (await text.run_text(store, b.id, "route", first, validate)).status == "success"
        async with store() as db:
            second = await text_snapshot(db, "env_group", "active", {"text":"最终正文"})
        assert (await text.run_text(store, b.id, "extract", second, validate)).status == "success"
    assert [r["model"] for r in sent] == ["old:"+MODEL_KEYS["route"]]*2 + ["new:"+MODEL_KEYS["env_group"]]
    assert [r["messages"][0]["content"] for r in sent] == [
        "old:"+PROMPT_KEYS["route"], "old:"+PROMPT_KEYS["route"], "new:"+PROMPT_KEYS["env_group"]]
    assert (first["prompt_version"], second["model_version"]) == (1, 2)
    async with engine.begin() as conn:
        await conn.run_sync(AdminOperationLog.__table__.drop)
