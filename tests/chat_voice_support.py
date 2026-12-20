"""聊天语音用例只使用内存库或新建的本机随机测试库。"""
from contextlib import asynccontextmanager
from datetime import datetime
import os
from uuid import uuid4

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models import VoiceUsage, VoiceCleanup, ChatVoiceMessage, VoiceDraft, ChatGroupAttempt, ChatSendIntent, ConversationLog, User
from backend.services.memory_reset_policy import POLICIES


def migrate(conn, revision, action="upgrade"):
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(revision)
    with Operations.context(MigrationContext.configure(conn)):
        getattr(script.module, action)()


def seed_legacy(conn):
    # 仅按原 S15 登记范围构造前置库，不把新增表用 ORM 提前建出。
    meta = sa.MetaData()
    for name in POLICIES:
        if name not in {"chat_voice_message", "chat_voice_listening", "chat_send_intent", "chat_group_attempt", "chat_voice_draft",
                        "chat_voice_admin_grant", "chat_voice_admin_audit", "chat_voice_usage", "chat_voice_alert", "chat_voice_cleanup"}:
            Base.metadata.tables[name].to_metadata(meta)
    table = meta.tables["conversation_log"]
    for constraint in list(table.constraints):
        if constraint.name == "ck_conversation_message_type":
            table.constraints.remove(constraint)
    for index in list(table.indexes):
        if index.name == "uq_conversation_voice_owner":
            table.indexes.remove(index)
    table._columns.remove(table.c.message_type)
    meta.create_all(conn)
    conn.execute(User.__table__.insert(), [
        dict(id=i, username=f"test{i}", password_hash="synthetic") for i in (1, 2)
    ])
    conn.execute(table.insert().values(id=1, user_id=1, role="user", content="历史", sort_seq=1))


@asynccontextmanager
async def isolated_db(mysql=False):
    root = None
    name = "lxm_chat_voice_test_" + uuid4().hex
    if mysql:
        args = dict(host="127.0.0.1", port=3306, username="root",
                    password=os.getenv("MYSQL_ROOT_PASSWORD", "root123456"))
        root = sa.create_engine(URL.create("mysql+pymysql", **args))
        with root.begin() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        engine = create_async_engine(URL.create("mysql+asyncmy", database=name, **args))
    else:
        engine = create_async_engine("sqlite+aiosqlite://")
        @sa.event.listens_for(engine.sync_engine, "connect")
        def enable_fk(dbapi, record):
            dbapi.execute("PRAGMA foreign_keys=ON")
    try:
        yield engine
    finally:
        await engine.dispose()
        if root is not None:
            with root.begin() as conn:
                conn.exec_driver_sql(f"DROP DATABASE `{name}`")
            root.dispose()


@pytest_asyncio.fixture
async def voice_db(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    async with isolated_db() as engine:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[
                User.__table__, ConversationLog.__table__, ChatVoiceMessage.__table__, VoiceUsage.__table__,
                VoiceCleanup.__table__, VoiceDraft.__table__, ChatGroupAttempt.__table__, ChatSendIntent.__table__]))
            await conn.execute(User.__table__.insert(), [
                dict(id=i, username=f"test{i}", password_hash="synthetic") for i in (1, 2)
            ])
        yield async_sessionmaker(engine, expire_on_commit=False)


def resource(message, **changes):
    key = str(uuid4())
    params = dict(audio_id=key, user_id=message.user_id, conversation_id=message.id,
                  role=message.role, object_key=f"chat-voice/test/{message.role}/2026/12/19/{key}.mp3",
                  byte_size=10, duration_ms=6000, sha256="a"*64, created_at=datetime(2026, 12, 19),
                  source="asr" if message.role == "user" else "tts",
                  voice_version="test" if message.role == "assistant" else None)
    return ChatVoiceMessage(**{**params, **changes})
