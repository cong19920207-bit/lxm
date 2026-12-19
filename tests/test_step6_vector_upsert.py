# -*- coding: utf-8 -*-
# STEP-014 单元测试：Step6 四路 DashVector 向量写入

from tests.chat_voice_memory_support import memory_store

import pytest

from backend.services.memory_llm_service import (
    Step6MemoryOutput,
    parse_kv_lines,
    upsert_step6_vectors,
)
from backend.utils.character_knowledge_validate import build_doc_id, hash_key

_SAMPLE_KEY = "外貌-体态-细节"
_SAMPLE_KEY2 = "兴趣-偏好-饮品"
_SAMPLE_KEY3 = "价值观-待人-方式"


class TestParseKvLines:
    def test_normal_3_lines(self):
        text = (
            f"{_SAMPLE_KEY}：说话时肩膀略绷紧\n"
            f"{_SAMPLE_KEY2}：学手冲咖啡\n"
            f"{_SAMPLE_KEY3}：先听完再反驳"
        )
        result = parse_kv_lines(text)
        assert len(result) == 3
        assert result[0] == (_SAMPLE_KEY, "说话时肩膀略绷紧")

    def test_line_without_fullwidth_colon_discarded(self):
        text = f"{_SAMPLE_KEY}：说话时肩膀略绷紧\n这行没有全角冒号\n{_SAMPLE_KEY2}：学手冲咖啡"
        result = parse_kv_lines(text)
        assert len(result) == 2


class TestUpsertStep6Vectors:

    @staticmethod
    def _make_output(**overrides) -> Step6MemoryOutput:
        defaults = {
            "InnerMonologue": "",
            "CharacterPublicSettings": "无",
            "CharacterPrivateSettings": "无",
            "CharacterKnowledges": "无",
            "UserSettings": "无",
            "UserRealName": "无",
            "UserHobbyName": "无",
            "UserDescription": "无",
            "CharacterPurpose": "无",
            "CharacterAttitude": "无",
            "RelationDescription": "无",
        }
        defaults.update(overrides)
        return Step6MemoryOutput(**defaults)

    @pytest.mark.asyncio
    async def test_character_public_3_lines(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        output = self._make_output(
            CharacterPublicSettings=(
                f"{_SAMPLE_KEY}：说话时肩膀略绷紧\n"
                f"{_SAMPLE_KEY2}：学手冲咖啡\n"
                f"{_SAMPLE_KEY3}：先听完再反驳"
            )
        )
        counts = (await upsert_step6_vectors(output, user_id=1, writer=writer))["counts"]

        assert counts["character_global"] == 3
        assert len(calls) == 3
        for call in calls:
            doc_id = call["id"]
            assert doc_id.endswith("_0")
            assert call["fields"]["user_id"] == 0
            assert call["fields"]["stable_key"]

    @pytest.mark.asyncio
    async def test_invalid_two_layer_key_skipped(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        output = self._make_output(
            CharacterPublicSettings="外貌-体态：两层 key 应跳过\n兴趣-偏好-饮品：合法三层"
        )
        counts = (await upsert_step6_vectors(output, user_id=1, writer=writer))["counts"]

        assert counts["character_global"] == 1
        assert len(calls) == 1
        assert calls[-1]["fields"]["stable_key"] == "兴趣-偏好-饮品"

    @pytest.mark.asyncio
    async def test_character_private_with_user_id(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        key = "用户-信任-试探"
        output = self._make_output(
            CharacterPrivateSettings=f"{key}：信任在下降"
        )
        counts = (await upsert_step6_vectors(output, user_id=42, writer=writer))["counts"]

        assert counts["character_private"] == 1
        kwargs = calls[-1]
        assert kwargs["id"] == build_doc_id("character_private", key, 42)
        assert kwargs["fields"]["user_id"] == 42

    @pytest.mark.asyncio
    async def test_same_key_overwrite_same_doc_id(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        text = f"{_SAMPLE_KEY}：旧描述"
        await upsert_step6_vectors(
            self._make_output(CharacterPublicSettings=text), user_id=1, writer=writer
        )
        await upsert_step6_vectors(
            self._make_output(CharacterPublicSettings=f"{_SAMPLE_KEY}：新描述"), user_id=1, writer=writer
        )

        ids = [c["id"] for c in calls]
        assert ids[0] == ids[1] == build_doc_id("character_global", _SAMPLE_KEY)

    @pytest.mark.asyncio
    async def test_content_and_stable_key_fields(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        output = self._make_output(
            CharacterPublicSettings=f"{_SAMPLE_KEY}：说话时肩膀略绷紧"
        )
        await upsert_step6_vectors(output, user_id=1, writer=writer)

        fields = calls[-1]["fields"]
        assert fields["content"] == f"{_SAMPLE_KEY}：说话时肩膀略绷紧"
        assert fields["stable_key"] == _SAMPLE_KEY

    @pytest.mark.asyncio
    async def test_doc_id_uses_hash_not_raw_key(self, memory_store):
        writer, calls = memory_store.writer, memory_store.remote.calls

        await upsert_step6_vectors(
            self._make_output(CharacterPublicSettings=f"{_SAMPLE_KEY}：描述"),
            user_id=1, writer=writer,
        )
        doc_id = calls[-1]["id"]
        assert _SAMPLE_KEY not in doc_id
        assert hash_key(_SAMPLE_KEY) in doc_id
