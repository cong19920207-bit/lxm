"""用临时 SQLite 或指定的本机一次性 MySQL 实例执行同一组迁移和读写。"""
import os
from uuid import UUID

import pytest
import pytest_asyncio
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import URL, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.models.entry_copy import EntryCopyGroup as Group
from backend.schemas.entry_copy import EntryCopyInput as Pair
from backend.services.entry_copy import create_group, edit_group

SCHEMA = "v10z_entry_copy_001"
SCRIPTS = ScriptDirectory.from_config(Config("alembic.ini"))
LIMITS = {"first_text": "一二三四五六七？", "second_text": "一二三四五六七八九！"}


def migrate(conn, revision, direction="upgrade"):
    with Operations.context(MigrationContext.configure(conn)):
        getattr(SCRIPTS.get_revision(revision).module, direction)()


@pytest_asyncio.fixture
async def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    port = os.getenv("ENTRY_TEST_MYSQL_PORT")
    url = (URL.create("mysql+asyncmy", username="entry_fixture", password=os.environ["ENTRY_TEST_PASSWORD"],
                      host="127.0.0.1", port=int(port), database="entry_v2_fixture")
           if port else "sqlite+aiosqlite:///" + str(tmp_path / "entry.sqlite"))
    engine = create_async_engine(url)
    assert SCRIPTS.get_revision(SCHEMA).down_revision == "v10y_star_wish_rate_001"
    async with engine.begin() as conn:
        assert not await conn.run_sync(lambda c: inspect(c).has_table(Group.__tablename__))
        await conn.run_sync(migrate, SCHEMA)
        assert not (await conn.execute(select(Group))).all()
    try:
        yield async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(migrate, SCHEMA, "downgrade")
            assert not await conn.run_sync(lambda c: inspect(c).has_table(Group.__tablename__))
        await engine.dispose()


def snapshot(group):
    return group.id, group.first_text, group.second_text, group.enabled


@pytest.mark.asyncio
async def test_pair_roundtrip_and_interrupted_transaction(storage):
    async with storage.begin() as db:
        group = await create_group(db, Pair(first_text=" 你好。", second_text="你好呀！"))
        gid = str(UUID(group.id))
    async with storage.begin() as db:
        saved = await db.get(Group, gid)
        assert snapshot(saved) == (gid, " 你好。", "你好呀！", False)
        saved.enabled = True
    async with storage.begin() as db:
        await edit_group(db, await db.get(Group, gid), Pair(**LIMITS))
    expected = (gid, "一二三四五六七？", "一二三四五六七八九！", True)
    with pytest.raises(RuntimeError, match="interrupt"):
        async with storage.begin() as db:
            original = await db.get(Group, gid)
            assert snapshot(original) == expected
            await edit_group(db, original, Pair(first_text="未提交", second_text="丢弃"))
            assert (await db.scalar(select(Group.second_text))) == "丢弃"
            raise RuntimeError("interrupt after flush")
    async with storage() as db:
        assert snapshot(await db.get(Group, gid)) == expected
        print("commit + rollback", expected)


@pytest.mark.asyncio
async def test_invalid_pair_rejected_before_mutation(storage):
    async with storage.begin() as db:
        group = await create_group(db, Pair(**LIMITS))
        group.enabled = True
    for field in LIMITS:
        for value in (None, "", "  \t　", LIMITS[field] + "。"):
            fields = {**LIMITS, field: value}
            async with storage.begin() as db:
                with pytest.raises(ValidationError) as exc:
                    await edit_group(db, await db.get(Group, group.id), Pair(**fields))
                assert exc.value.errors()[0]["loc"] == (field,)
        with pytest.raises(ValidationError):
            Pair(**{k: v for k, v in LIMITS.items() if k != field})
    for extra in ({"id": "new"}, {"enabled": True}, {"deleted": True}):
        with pytest.raises(ValidationError):
            Pair(**LIMITS, **extra)
    async with storage() as db:
        assert snapshot((await db.scalars(select(Group))).one()) == (
            group.id, LIMITS["first_text"], LIMITS["second_text"], True
        )
    assert Pair(first_text="🌧" * 8, second_text="……").first_text == "🌧" * 8


SEED = "v11a_entry_seed_001"
# PRD v2 §6.6. Compare the text pairs, independent of database order and IDs.
RELEASE = [
    ("又是雨点？", "哦，是你敲的呀。"), ("你好。", "你好呀！"),
    ("我在思考。", "好吧，在发呆。"), ("请说暗号。", "刚才那一敲就算啦。"),
    ("想坐哪儿？", "窗边还有个空位。"), ("有个小问题。", "云会恐高吗？"),
    ("你在吗？", "啊，问晚了。"), ("欢迎光临。", "哎，我又没开店。"),
    ("未来有多远？", "大概就隔一块屏幕。"), ("想好开场白了。", "……刚才还记得。"),
    ("我这边在下雨。", "你那边呢？"), ("聊点什么呢？", "先坐会儿也行。"),
]


def differences(pairs):
    from collections import Counter
    expected, actual = Counter(RELEASE), Counter(pairs)
    return ([(i, pair) for i, pair in enumerate(RELEASE, 1) if pair in expected - actual],
            list((actual - expected).elements()))


def test_review_detects_swapped_or_missing_punctuation():
    wrong = RELEASE.copy()
    wrong[:2] = [(RELEASE[0][0], RELEASE[1][1]), (RELEASE[1][0], RELEASE[0][1])]
    assert differences(wrong) == ([(1, RELEASE[0]), (2, RELEASE[1])], wrong[:2])
    wrong = RELEASE.copy()
    wrong[9] = ("想好开场白了。", "…刚才还记得。")
    assert differences(wrong) == ([(10, RELEASE[9])], [wrong[9]])


@pytest.mark.asyncio
async def test_first_import_and_no_revival(storage):
    assert SCRIPTS.get_revision(SEED).down_revision == SCHEMA
    async with storage.begin() as db:
        await (await db.connection()).run_sync(migrate, SEED)
    async with storage.begin() as db:
        rows = (await db.scalars(select(Group))).all()
        assert len({UUID(row.id) for row in rows}) == 12
        assert all(row.enabled and not row.deleted for row in rows)
        assert differences([(r.first_text, r.second_text) for r in rows]) == ([], [])
        for r in rows:
            Pair(first_text=r.first_text, second_text=r.second_text)
            r.enabled = False
        await edit_group(db, rows[0], Pair(first_text="已修改", second_text="应当保留"))
        added = await create_group(db, Pair(first_text="另加", second_text="未启用"))
        assert not added.enabled
    async with storage.begin() as db:
        await (await db.connection()).run_sync(migrate, SEED)
        after = (await db.scalars(select(Group))).all()
        assert len(after) == 13 and not any(r.enabled for r in after)
        assert (await db.get(Group, rows[0].id)).first_text == "已修改"
        await (await db.connection()).run_sync(migrate, SEED, "downgrade")
        assert len((await db.scalars(select(Group))).all()) == 13
