"""M3 real MySQL integration: a uniquely named disposable database, never business tables.

Run explicitly: RUN_M3_MYSQL_TESTS=1 PYTHONPATH=. .venv-step001/bin/python -m pytest ...
Root credentials are read locally and never printed. Only lxm_m3_test_<uuid> is created/dropped.
"""
import asyncio
import os
import uuid
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.skipif(os.getenv("RUN_M3_MYSQL_TESTS") != "1", reason="explicit isolated MySQL test opt-in required")


@pytest_asyncio.fixture
async def mysql_sessions():
    from backend.database import Base
    import backend.models
    from backend.models.memory_config import MEMORY_CONFIG_TABLE_NAMES
    from backend.models.memory_control import MEMORY_CONTROL_TABLE_NAMES
    from backend.models.memory_maintenance import MEMORY_MAINTENANCE_TABLE_NAMES
    from backend.models.memory_backfill import MEMORY_BACKFILL_TABLE_NAMES
    from backend.models.chat_lifecycle import CHAT_LIFECYCLE_TABLE_NAMES
    managed = {"memory_diagnostic_run", "future_consumption"} | CHAT_LIFECYCLE_TABLE_NAMES | MEMORY_CONFIG_TABLE_NAMES | MEMORY_CONTROL_TABLE_NAMES | MEMORY_MAINTENANCE_TABLE_NAMES | MEMORY_BACKFILL_TABLE_NAMES
    from alembic import command
    from alembic.config import Config

    dbname = "lxm_m3_test_" + uuid.uuid4().hex
    args = dict(username="root", password=os.getenv("MYSQL_ROOT_PASSWORD", "root123456"),
                host="127.0.0.1", port=int(os.getenv("M3_TEST_MYSQL_PORT","3306")))
    root = create_engine(URL.create("mysql+pymysql", **args), poolclass=NullPool)
    with root.connect() as conn:
        conn.execute(text(f"CREATE DATABASE `{dbname}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
        conn.commit()
    sync = create_engine(URL.create("mysql+pymysql", database=dbname, **args), poolclass=NullPool)
    engine = create_async_engine(URL.create("mysql+asyncmy", database=dbname, **args), poolclass=NullPool)
    try:
        # Existing schema fixture, then execute the actual new migration, not ORM-created new tables.
        with sync.begin() as conn:
            # Freeze the actual pre-v9d shape: do not create cleared_run/FK
            # from current ORM and then mistake it for a tested migration.
            from sqlalchemy import MetaData
            legacy = MetaData()
            for n,t in Base.metadata.tables.items():
                if n not in managed:t.to_metadata(legacy)
            call=legacy.tables['voice_call']
            for constraint in list(call.constraints):
                if any(getattr(c,'name',None)=='cleared_run_id' for c in getattr(constraint,'columns',[])):
                    call.constraints.remove(constraint)
            for index in list(call.indexes):
                if 'cleared_run_id' in [c.name for c in index.columns]:call.indexes.remove(index)
            for fk in list(call.foreign_keys):
                if fk.parent.name=='cleared_run_id':call.foreign_keys.remove(fk)
            call._columns.remove(call.c.cleared_run_id)
            conv=legacy.tables['conversation_log']
            for constraint in list(conv.constraints):
                if constraint.name=='uq_conversation_user_id':conv.constraints.remove(constraint)
            rel=legacy.tables['relationship']
            rel._columns.remove(rel.c.future_slot_version)
            agent=legacy.tables['agent_message']
            for constraint in list(agent.constraints):
                if constraint.name=='uq_agent_message_user_id':agent.constraints.remove(constraint)
            legacy.create_all(conn)
            from sqlalchemy import inspect
            assert 'cleared_run_id' not in {c['name'] for c in inspect(conn).get_columns('voice_call')}
            from alembic.migration import MigrationContext
            from alembic.operations import Operations
            import importlib.util
            for filename in ("v9a_memory_config_publication.py", "v9b_memory_control.py", "v9c_memory_maintenance_event.py", "v9d_memory_backfill_reset.py", "v9e_chat_lifecycle.py", "v9f_future_consumption.py", "v9g_memory_diagnostic.py", "v9y_dialogue_router.py"):
                spec = importlib.util.spec_from_file_location("m3_migration", "alembic/versions/" + filename)
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(MigrationContext.configure(conn)):
                    migration.upgrade()
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        sync.dispose()
        with root.connect() as conn:
            conn.execute(text(f"DROP DATABASE `{dbname}`"))
            conn.commit()
        root.dispose()


@pytest.mark.asyncio
async def test_mysql_concurrent_first_publish_preserves_dirty_fields(mysql_sessions):
    from backend.services.memory_config_publication import publish, read, get_or_create_publish_id
    from backend.services.memory_config_schema import merge_vector

    async def save(route, value):
        async with mysql_sessions() as db:
            return await publish(db, "vector_retrieval_config", {"routes": {route: {"dense_top_k": value}}},
                                 1, get_or_create_publish_id(), merge_vector, session_factory=mysql_sessions, cache=AsyncMock())
    receipts = await asyncio.gather(*(save(route, 23+i) for i, route in enumerate(("cg", "cp", "ck", "user"))))
    assert [r["commit_state"] for r in receipts] == ["committed"] * 4
    assert sorted(r["committed_version"] for r in receipts) == [1, 2, 3, 4]
    async with mysql_sessions() as db:
        value = await read(db, "vector_retrieval_config")
        assert value["version"] == 4
        assert [value["raw"]["routes"][r]["dense_top_k"] for r in ("cg", "cp", "ck", "user")] == [23, 24, 25, 26]


@pytest.mark.asyncio
async def test_mysql_original_receipt_survives_later_publications(mysql_sessions):
    from backend.services.memory_config_publication import publish, read, get_receipt, get_or_create_publish_id
    from backend.services.memory_config_schema import merge_prompt
    original_id = get_or_create_publish_id()
    async with mysql_sessions() as db:
        original = await publish(db, "prompt_token_config", {"memory": 1000}, 1, original_id, merge_prompt, session_factory=mysql_sessions, cache=AsyncMock())
    for value in (1001, 1000):
        async with mysql_sessions() as db:
            await publish(db, "prompt_token_config", {"memory": value}, 2, get_or_create_publish_id(), merge_prompt, session_factory=mysql_sessions, cache=AsyncMock())
    async with mysql_sessions() as db:
        receipt = await get_receipt(db, 1, original_id)
        assert receipt["committed_version"] == original["committed_version"] == 1
        assert (await read(db, "prompt_token_config"))["version"] == 3
        assert await get_receipt(db, 2, original_id) is None
