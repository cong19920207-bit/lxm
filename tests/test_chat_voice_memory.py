"""B10/N16/N17. Local encoder, local SQL truth, controlled ASR and model output."""
from dataclasses import replace
from datetime import datetime
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from backend.services import chat_step6, memory_llm_service as memory
from backend.services.memory_bm25 import get_encoder
from backend.services.memory_hybrid_retrieval import CandidateValidator, retrieve_route
from backend.services.memory_index_worker import MemoryIndexWorker
from backend.services.memory_prompt_builder import render_entry
from backend.services.memory_query_router import render_router_input
from backend.services.query_rewrite_service import _build_step1_5_prompt, parse_memory_queries
from backend.utils.memory_vector_client import QueryResult
from tests.chat_voice_memory_support import ENVIRONMENT, TARGET, memory_store
from tests.chat_voice_prompt_support import Counter, cfg, freeze
from tests.test_chat_voice_context import sample
from tests.test_chat_voice_decision import submit, prepare, mysql, case, success

pytestmark = pytest.mark.asyncio


async def test_transcript_and_correction_only_as_ordered_text(monkeypatch):
    bodies = ("我周四去面试", "是周三，不是周四")
    raw = sample(bodies)
    counter = Counter()
    async with counter._client:
        context = await freeze(raw, counter)
    assert "关键否定不清时先澄清" in context.modules["chat_voice"]
    query_args = dict(persona_text="测试", round_context={}, recent_conversations=[NS(role="user", content="旧失败内容样本")],
                      rewrite_input=context.current_input, shared_history=context.history)
    for prompt in (render_router_input(context), _build_step1_5_prompt(**query_args)):
        assert chat_step6.QUERY_RULES in prompt
        assert prompt.index(bodies[0]) < prompt.index(bodies[1])
        assert all(t not in prompt for t in ("旧失败内容样本", "[语音]", "悲伤", "0–100ms", "原文长度"))
    assert chat_step6.QUERY_RULES not in _build_step1_5_prompt(**query_args, source="step8")
    assert len(memory.Step6MemoryOutput.model_fields) == len(chat_step6.defaults()["task_fields"]) == 11
    assert len(chat_step6.defaults()) == 6
    assert chat_step6.VERSION not in str(memory.STEP6_PROMPT_DEFAULT)
    hot = AsyncMock()
    monkeypatch.setattr(memory.admin_config_service, "get_active_config", hot)
    long = ("我想告诉你" + "摘星"*385 + "原话结尾", "面试改成周三了")
    raw = sample(long, max_total=1024)
    counter = Counter()
    async with counter._client:
        clipped = await freeze(raw, counter)
    assert clipped.voice_plan.dropped
    pack = [NS(id=m.id, sort_seq=i+1, content=m.body, created_at=datetime.utcnow())
            for i, m in enumerate(raw.voice.inputs)]
    with pytest.raises(ValueError):
        chat_step6.freeze("g", pack[::-1], clipped.voice_plan)
    material = chat_step6.freeze("g", pack, clipped.voice_plan)
    prompt = await memory.build_step6_prompt(persona_text="", level_name="", relation_description=None,
        user_real_name=None, user_hobby_name=None, user_description=None, character_purpose=None,
        character_attitude=None, recent_conversations=[NS(role="assistant",content="上轮实际交付")],
        step5_messages=[NS(content="合并原稿")], user_input="绕过入包的文字", chat_material=material)
    hot.assert_not_awaited()
    assert chat_step6.VERSION in prompt and "上轮实际交付" in prompt
    assert material.render(["合并原稿"]) in prompt
    assert tuple(i.body for i in material.current) == long
    assert all(t not in prompt for t in ("绕过入包", "悲伤", "技术回退稿", "分句线索"))


async def remember(store, encoder, body):
    store.writer.config.encoder_version = store.writer.mutations.encoder_version = encoder.encoder_version
    output = memory.Step6MemoryOutput(UserSettings="生活-饮茶-偏好：" + body)
    report = await memory.upsert_step6_vectors(output, 1, writer=store.writer, round_id="turn")
    item, = report["items"]
    assert item["source_result"] == "confirmed"
    worker = MemoryIndexWorker(store.sessions, store.remote, encoder, ENVIRONMENT, 1, TARGET, allow_isolated=True)
    try:
        assert (await worker.process(item["task_id"]))["state"] == "completed"
    finally:
        await worker.stop()
    assert store.remote.calls[-1]["fields"]["last_write_source"] == "text"


async def lookup(store, encoder, question, user):
    # CPU local vector transport. No history, hard-coded candidate ID or external inference.
    async def sparse(partition, vector, *, top_k, filter):
        assert filter == f"type='user' AND user_id={user}"
        docs = []
        for (p, _), doc in store.remote.documents.items():
            if p != partition or doc["fields"]["user_id"] != user:
                continue
            weights = {int(k): v for k, v in doc["sparse_vector"].items()}
            score = sum(v * weights.get(int(k), 0) for k,v in vector.items())
            if score > 0:
                docs.append(dict(doc, score=score))
        docs.sort(key=lambda d: -d["score"])
        return QueryResult("confirmed", tuple(docs[:top_k]))
    store.remote.query_sparse = sparse
    query = parse_memory_queries(json.dumps({"UserProfileQueryQuestion": question,
        "UserProfileQueryKeywords": question}), question).routes["user"]
    result = await retrieve_route("user", query, user_id=user, partition="default",
        config=replace(cfg(), encoder_version=encoder.encoder_version, target_fingerprint=TARGET.hex()),
        remote=store.remote, encoder=encoder, embed=AsyncMock(side_effect=RuntimeError("local only")),
        validator=CandidateValidator(store.sessions, ENVIRONMENT, allow_isolated=True))
    assert result.bm25_status == ("ok" if user == 1 else "no_match")
    return tuple(render_entry(item) for item in result.candidates)


@mysql
@pytest.mark.parametrize("voice_first", [True, False])
async def test_real_sparse_recall_across_input_modes_without_history(case, memory_store, voice_first):
    handle, first = await prepare(case, await submit(case, "我喝茶最喜欢茉莉花茶", voice=voice_first))
    await success(case, handle)
    encoder = get_encoder()
    await remember(memory_store, encoder, first.turn.inputs[0].body)
    _, second = await prepare(case, await submit(case, "我喜欢喝什么茶", 1, voice=not voice_first))
    assert (first.turn.inputs[0].message_type == "voice") == voice_first
    assert (second.turn.inputs[0].message_type == "voice") != voice_first
    question = second.turn.inputs[0].body
    assert "茉莉" not in question
    assert not await lookup(memory_store, encoder, question, 2)
    hit, = await lookup(memory_store, encoder, question, 1)
    assert "茉莉花茶" in hit and "[语音]" not in hit

async def test_retrieval_does_not_depend_on_chat_history(memory_store):
    encoder = get_encoder()
    await remember(memory_store, encoder, "我喝茶最喜欢茉莉花茶")
    assert not await lookup(memory_store, encoder, "我喜欢喝什么茶", 2)
    hit, = await lookup(memory_store, encoder, "我喜欢喝什么茶", 1)
    assert "茉莉花茶" in hit
