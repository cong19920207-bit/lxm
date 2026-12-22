"""Step6 HTTP and durable effect boundaries. All provider responses are synthetic."""
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.models.chat_lifecycle import ChatLifecycleEffect
from backend.routers import chat
from backend.services import chat_lifecycle as life, memory_business_guard, memory_llm_service as memory
from backend.services import step6_orchestrator as step6
from backend.utils import llm_client as client
from tests.test_chat_voice_facts import audit, case, completed, mysql, runtime, snapshot

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def scenario(monkeypatch):
    monkeypatch.delenv("STEP6_THINKING_MODE", raising=False)
    monkeypatch.delenv("STEP6_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setattr(step6, "_RETRY_BACKOFF_SEC", 0)
    monkeypatch.setattr(client, "LLM_RETRY_BASE_DELAY", 0)
    monkeypatch.setattr(client, "get_volc_endpoint", lambda: "https://fake.invalid")
    monkeypatch.setattr(client, "get_volc_api_key", lambda: "fixture")
    writer = AsyncMock(return_value=object())
    monkeypatch.setattr(memory, "get_memory_writer", writer)
    monkeypatch.setattr(step6, "build_step6_prompt", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(memory_business_guard, "guard_writer_transaction", AsyncMock())
    handle = SimpleNamespace(user_id=1, generation_id=str(uuid4()), owner=str(uuid4()))
    snapshot = step6.Step6Snapshot(1, str(uuid4()), [], "fixture", "fixture", "朋友")
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(ChatLifecycleEffect.__table__.create)
    monkeypatch.setattr(life, "async_session_maker", sessions)
    monkeypatch.setattr(life, "claim_effect", AsyncMock(return_value=True))
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: None)
    monkeypatch.setattr(step6, "async_session_maker", lambda: db)
    db.__aenter__.return_value = db
    requests = []
    replies = []

    async def send(request):
        requests.append((json.loads(request.content), request.extensions["timeout"]["read"]))
        reply = replies.pop(0) if replies else httpx.ReadTimeout("private-provider-data")
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    async def run(kind="step6", override=None):
        async with sessions.begin() as con:
            con.add(ChatLifecycleEffect(id=1, user_id=1, owner_kind="chat", owner_id=handle.generation_id,
                effect_kind=kind, lease_owner=handle.owner, lease_until=datetime.utcnow(), state="running", attempts=1))
        work = override if override is not None else chat.execute_step6(snapshot, raise_on_failure=True)
        await chat._run_chat_effect(handle, kind, work)
        async with sessions() as con:
            return await con.get(ChatLifecycleEffect, 1)

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
            monkeypatch.setattr(step6.llm_client, "_client", http)
            yield SimpleNamespace(run=run, requests=requests, replies=replies, writer=writer, snapshot=snapshot)
    finally:
        await engine.dispose()


async def test_timeout_never_becomes_done_and_has_one_retry_layer(scenario):
    effect = await scenario.run()
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_llm_timeout", None)
    assert effect.lease_until is None and effect.attempts == 1
    assert len(scenario.requests) == 2
    assert scenario.writer.await_count == 1


async def test_overall_request_deadline_also_covers_a_stalled_transport(scenario, monkeypatch):
    monkeypatch.setenv("STEP6_TIMEOUT_SECONDS", "1")
    stalled = asyncio.Event()
    async def wait(*args, **kwargs):
        await stalled.wait()

    model = AsyncMock(side_effect=wait)
    monkeypatch.setattr(step6.llm_client, "chat_sync", model)
    async with asyncio.timeout(4):
        effect = await scenario.run()
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_llm_timeout", None)
    assert model.await_count == 2


async def test_final_provider_error_wins_without_storing_body(scenario):
    scenario.replies.extend([httpx.ReadTimeout("first"), httpx.Response(429, text="private-response")])
    effect = await scenario.run()
    assert (effect.state, effect.last_reason) == ("failed", "step6_llm_http_429")
    assert len(scenario.requests) == 2


async def test_default_step6_options_and_retry_recovery(scenario, monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_CHAT", "90")
    monkeypatch.setenv("LLM_TIMEOUT", "13")
    scenario.replies.extend([httpx.ReadTimeout("first"), '{"UserSettings":"无"}'])
    effect = await scenario.run()
    assert effect.state == "done" and effect.completed_at and effect.last_reason is None
    assert len(scenario.requests) == 2
    for body, seconds in scenario.requests:
        assert seconds == 60
        assert body["thinking"] == {"type": "disabled"}
        assert "reasoning_effort" not in body and "web_search_options" not in body


async def test_low_mode_and_parse_exhaustion(scenario, monkeypatch):
    monkeypatch.setenv("STEP6_THINKING_MODE", "low")
    monkeypatch.setenv("STEP6_TIMEOUT_SECONDS", "38")
    scenario.replies.extend(["bad", "bad"])
    effect = await scenario.run()
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_parse_failed", None)
    assert len(scenario.requests) == 2
    for body, seconds in scenario.requests:
        assert seconds == 38
        assert body["thinking"] == {"type": "enabled"} and body["reasoning_effort"] == "low"


@pytest.mark.parametrize("name,value", [("STEP6_THINKING_MODE", "auto"), ("STEP6_TIMEOUT_SECONDS", "nan"),
    ("STEP6_TIMEOUT_SECONDS", "inf"), ("STEP6_TIMEOUT_SECONDS", "0"), ("STEP6_TIMEOUT_SECONDS", "100")])
async def test_invalid_settings_never_spend(scenario, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    effect = await scenario.run()
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_config_invalid", None)
    assert not scenario.requests


async def test_other_nonstream_calls_keep_their_original_retry_policy(scenario):
    with pytest.raises(httpx.ReadTimeout):
        await step6.llm_client.chat_sync("fixture", stage="another")
    assert len(scenario.requests) == 3
    assert all("thinking" not in b and "reasoning_effort" not in b for b, _ in scenario.requests)


async def test_none_is_valid_only_for_non_memory_post_work(scenario):
    effect = await scenario.run("post_success", AsyncMock(return_value=None)())
    assert effect.state == "done" and effect.completed_at and effect.last_reason is None


@pytest.mark.parametrize("missing", [None, {}, {"items": None}])
async def test_missing_step6_result_is_failed(scenario, missing):
    effect = await scenario.run(override=AsyncMock(return_value=missing)())
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_no_result", None)


async def test_writer_init_error_keeps_controlled_reason(scenario):
    scenario.writer.side_effect = RuntimeError("private-init-error")
    effect = await scenario.run()
    assert (effect.state, effect.last_reason, effect.completed_at) == ("failed", "step6_writer_init_failed", None)
    assert not scenario.requests and scenario.writer.await_count == 1


@pytest.mark.parametrize("source,state,reason", [
    ("failed", "failed", "step6_source_failed"),
    ("unknown", "unverified", "step6_source_unverified"),
    ("pending", "unverified", "step6_source_unverified"),
    ("unexpected", "unverified", "step6_source_unverified"),
    ("confirmed", "done", None),
])
async def test_source_receipts_do_not_replay_extraction_for_index_pending(scenario, source, state, reason):
    write = {"items": [{"source_result": source, "index_result": "pending"}]}
    effect = await scenario.run(override=AsyncMock(return_value=write)())
    assert (effect.state, effect.last_reason) == (state, reason)
    assert bool(effect.completed_at) == (state == "done")
    assert not scenario.requests


async def test_task_cancellation_propagates_and_never_retries(scenario):
    scenario.replies.append(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await scenario.run()
    assert len(scenario.requests) == 1


@mysql
@pytest.mark.parametrize("recovery", [False, True])
async def test_voice_round_keeps_delivery_and_records_only_confirmed_memory(case, monkeypatch, recovery):
    from sqlalchemy import select
    from backend.models.chat_lifecycle import ChatGeneration
    from backend.services import memory_router_records

    writer, remote = await runtime(case, monkeypatch)
    turn = await completed(case, "我喜欢无糖豆浆。", voice=True)
    frozen = snapshot(turn)
    async with case[0]() as db:
        generation = await db.get(ChatGeneration, frozen.chat_material.generation_id)
        handle = SimpleNamespace(user_id=1, generation_id=generation.generation_id, owner=str(uuid4()))
    monkeypatch.setattr(memory, "get_memory_writer", AsyncMock(return_value=writer))
    monkeypatch.setattr(step6, "_RETRY_BACKOFF_SEC", 0)
    result = '{"UserSettings":"饮食偏好-饮品-豆浆：用户喜欢无糖豆浆"}'
    model = AsyncMock(side_effect=[httpx.ReadTimeout("first"), result if recovery else httpx.ReadTimeout("last")])
    monkeypatch.setattr(step6.llm_client, "chat_sync", model)
    for _ in range(2):
        await chat._run_chat_effect(handle, "step6", step6.execute_step6(frozen, raise_on_failure=True))
    assert model.await_count == 2 and "我喜欢无糖豆浆" in model.await_args.args[0]
    async with case[0]() as db:
        detail = await memory_router_records.record_detail(db, handle.generation_id, "observer")
        effect = await db.scalar(select(ChatLifecycleEffect).where(ChatLifecycleEffect.effect_kind == "step6"))
        assert detail["state"] == "success" and detail["round_id"] == turn[0]
        assert effect.attempts == 1 and bool(effect.completed_at) == recovery
    evidence = await audit(case, turn)
    if recovery:
        assert (effect.state, effect.last_reason) == ("done", None)
        assert len(remote.calls) == 1 and evidence["facts"][0]["result"] == "confirmed"
    else:
        assert (effect.state, effect.last_reason) == ("failed", "step6_llm_timeout")
        assert not remote.calls and "facts" not in evidence
