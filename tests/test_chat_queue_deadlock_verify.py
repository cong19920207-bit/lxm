"""已受理的在途输入、过期生成与观察超时。"""
import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from tests.test_chat import (async_session_test, setup_db, client, auth_token, mock_auth_redis,
                             _admit_text, bundle)
from backend.services import chat_lifecycle as life


async def _seed_open_window(user_id: int, user_count: int, *, delivery: str, with_assistant: bool = True):
    """在最后一条 assistant 之后插入 user_count 条 user 行。"""
    from backend.constants import DELIVERY_STATUS_DELIVERED, DELIVERY_STATUS_PENDING_LLM
    from backend.models.conversation_log import ConversationLog
    from backend.services.timeline_seq_service import allocate_sort_seq

    async with async_session_test() as db:
        seq = 0
        if with_assistant:
            seqs = await allocate_sort_seq(user_id, 1, db=db)
            db.add(
                ConversationLog(
                    user_id=user_id,
                    role="assistant",
                    content="此前已回复",
                    sort_seq=seqs[0],
                    delivery_status=None,
                )
            )
            seq = seqs[0]
        if delivery == DELIVERY_STATUS_PENDING_LLM:
            await db.commit()
            for i in range(user_count):
                last = await _admit_text("用户消息%d" % (i + 1))
            return last
        for i in range(user_count):
            seqs = await allocate_sort_seq(user_id, 1, db=db)
            assert seqs[0] > seq
            db.add(
                ConversationLog(
                    user_id=user_id,
                    role="user",
                    content="用户消息%d" % (i + 1),
                    sort_seq=seqs[0],
                    delivery_status=delivery,
                    skipped_in_prompt=False,
                    persona_risk_flag=False,
                )
            )
            seq = seqs[0]
        await db.commit()


class TestQueueFullDeadlockVerify:
    """复现用户场景：≥5 条 pending_llm、无 failed_* → 10104 / 无法 resend。"""

    @pytest.mark.asyncio
    async def test_five_pending_no_bang_blocks_quota(self):
        from backend.constants import DELIVERY_STATUS_PENDING_LLM
        from backend.services import chat_service

        await _seed_open_window(1, 5, delivery=DELIVERY_STATUS_PENDING_LLM)

        async with async_session_test() as db:
            open_rows = await chat_service.fetch_open_window_user_rows(db, 1)
            assert len(open_rows) == 5
            assert chat_service.open_window_has_bang(open_rows) is False
            assert chat_service._should_block_new_send(open_rows) is True
            assert await chat_service.check_send_quota(1, db) is True

    @pytest.mark.asyncio
    async def test_api_send_returns_10104_when_queue_full(self, client: AsyncClient, auth_token: str):
        from backend.constants import DELIVERY_STATUS_PENDING_LLM, ERR_CHAT_QUEUE_FULL

        await _seed_open_window(1, 5, delivery=DELIVERY_STATUS_PENDING_LLM)

        resp = await client.post(
            "/api/chat/send",
            json={"content": "第6条应被拒绝"},
            headers={"Authorization": "Bearer " + auth_token},
        )
        body = resp.json()
        assert body["code"] == ERR_CHAT_QUEUE_FULL

    @pytest.mark.asyncio
    async def test_resend_10107_when_only_pending_no_bang(self, client: AsyncClient, auth_token: str):
        from backend.constants import DELIVERY_STATUS_PENDING_LLM, ERR_CHAT_NOTHING_TO_RESEND

        await _seed_open_window(1, 5, delivery=DELIVERY_STATUS_PENDING_LLM)

        resp = await client.post(
            "/api/chat/resend",
            json={},
            headers={"Authorization": "Bearer " + auth_token},
        )
        body = resp.json()
        assert body["code"] == ERR_CHAT_NOTHING_TO_RESEND


class TestGenerationStaleDiscardVerify:
    @pytest.mark.asyncio
    async def test_gen_mismatch_after_llm_keeps_pending_no_assistant(self, bundle):
        from backend.models.conversation_log import ConversationLog
        from backend.routers.chat import _execute_llm_bundle
        from tests.test_chat import _step5_output_for_tests

        generation = await _seed_open_window(1, 2, delivery="pending_llm")
        async def handover(*args):
            await _admit_text("新一代")
            return _step5_output_for_tests()
        bundle.side_effect = handover
        await _execute_llm_bundle(1, generation)
        bundle.assert_awaited_once()
        async with async_session_test() as db:
            rows = list(await db.scalars(select(ConversationLog)))
            assert [r.content for r in rows if r.role == "assistant"] == ["此前已回复"]
            assert [r.delivery_status for r in rows if r.role == "user"] == ["pending_llm"] * 3
            assert (await db.get(life.ChatGeneration, generation)).state == "superseded"


class TestSseTimeoutVsDbVerify:
    """验证：Future 等待超时只返回 error payload，不自动写 failed 到 DB。"""

    @pytest.mark.asyncio
    async def test_await_bundle_timeout_returns_error_without_db_side_effect(self):
        import asyncio

        from backend.constants import DELIVERY_STATUS_PENDING_LLM, ERR_LLM_FAILED
        from backend.models.conversation_log import ConversationLog
        from backend.services import chat_service

        await _seed_open_window(1, 1, delivery=DELIVERY_STATUS_PENDING_LLM)

        gen = "timeout-gen-%s" % uuid.uuid4().hex
        # 注册永不完成的 Future
        await chat_service._get_or_create_bundle_future(gen)

        with patch.object(chat_service, "BUNDLE_WAIT_TIMEOUT_SEC", 0.05):
            payload = await chat_service.await_bundle_payload(gen)

        assert payload.get("error") is True
        assert payload.get("code") == 10110 and payload.get("message") == "结果待核实"

        async with async_session_test() as db:
            u = (
                await db.execute(
                    select(ConversationLog).where(
                        ConversationLog.user_id == 1,
                        ConversationLog.role == "user",
                    )
                )
            ).scalar_one()
            assert u.delivery_status == DELIVERY_STATUS_PENDING_LLM


class TestFailedBlockedNoBangVerify:
    """N71：已终结的失败不占在途名额，旧窗口辅助函数保留兼容。"""

    @pytest.mark.asyncio
    async def test_failed_blocked_is_terminal_without_bang(self):
        from backend.constants import DELIVERY_STATUS_FAILED_BLOCKED
        from backend.services import chat_service

        await _seed_open_window(1, 5, delivery=DELIVERY_STATUS_FAILED_BLOCKED)

        async with async_session_test() as db:
            open_rows = await chat_service.fetch_open_window_user_rows(db, 1)
            assert len(open_rows) == 5
            assert chat_service.open_window_has_bang(open_rows) is False
            assert chat_service._should_block_new_send(open_rows) is True
            assert await chat_service.check_send_quota(1, db) is False
