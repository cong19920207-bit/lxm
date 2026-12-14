"""Isolated fixtures for OpenAPI star tests."""

from backend.database import Base
from backend.models.chat_lifecycle import ChatGeneration as G
from backend.models.chat_lifecycle import ChatGenerationMessage as M
from backend.models.chat_lifecycle import ChatSubmission as S
from backend.models.chat_lifecycle import ChatSubmissionMessage as SM
from backend.models.conversation_log import ConversationLog as L
from backend.models.realtime_voice import VoiceCall
from backend.models.realtime_voice import VoiceCallTurn
from backend.models.realtime_voice import VoiceMemoryJob
import pytest_asyncio


@pytest_asyncio.fixture
async def history_store(star_store):
    sessions, _ = star_store
    async with sessions.kw["bind"].begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[m.__table__ for m in (L, G, M, S, SM, VoiceCall, VoiceCallTurn, VoiceMemoryJob)]
            )
        )
    return sessions
