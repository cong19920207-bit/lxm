"""星语 STEP-001。MySQL 使用专用临时实例里的旧链头纯结构副本。"""

import os
from contextlib import contextmanager
from datetime import date, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from backend.models.conversation_log import ConversationLog
from backend.models.daily_star_private import (
    StarAccountSign,
    StarPersonalMessage,
    StarTarotDayUse,
    StarTarotDraw,
    StarWish,
    StarWishDayActor,
    StarWishDayCount,
)
from backend.models.user import User

PARENT = "v10g_chat_unread_001"
PRIVATE = "v10h_star_private_001"
DAY = date(2026, 11, 29)
PERSONAL_TABLES = {
    "star_account_sign",
    "star_personal_message",
    "star_tarot_draw",
    "star_tarot_day_use",
    "star_wish",
    "star_wish_day_actor",
}


@contextmanager
def disposable_parent_copy(port):
    # 固定回环地址、测试凭据和模板库，目标库由本次用例生成。
    url = sa.URL.create(
        "mysql+pymysql",
        username="root",
        password="isolated-star-test",
        host="127.0.0.1",
        port=int(port),
        database="star_previous_check",
    )
    name = "star_test_" + uuid4().hex
    template = sa.create_engine(url)
    target = sa.create_engine(url.set(database=name))
    try:
        with template.begin() as source:
            assert source.scalar(sa.text("SELECT version_num FROM alembic_version")) == PARENT
            source.exec_driver_sql(
                f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
            with target.begin() as dest:
                dest.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
                for table in sa.inspect(source).get_table_names():
                    quoted = source.dialect.identifier_preparer.quote_identifier(table)
                    ddl = source.exec_driver_sql(f"SHOW CREATE TABLE {quoted}").one()[1]
                    dest.exec_driver_sql(ddl)
                dest.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")
                dest.execute(sa.text("INSERT INTO alembic_version VALUES (:parent)"), {"parent": PARENT})
        yield target
    finally:
        target.dispose()
        with template.begin() as source:
            source.exec_driver_sql(f"DROP DATABASE IF EXISTS `{name}`")
        template.dispose()


def check_schema_and_seed(engine):
    inspector = sa.inspect(engine)
    for name in PERSONAL_TABLES:
        (owner,) = inspector.get_foreign_keys(name)
        assert (
            owner["constrained_columns"],
            owner["referred_table"],
            owner["referred_columns"],
            owner["options"]["ondelete"],
        ) == (["user_id"], "users", ["id"], "CASCADE")
    for name, key in (
        ("star_account_sign", ["user_id"]),
        ("star_personal_message", ["user_id", "business_date"]),
        ("star_tarot_draw", ["user_id", "business_date"]),
    ):
        assert inspector.get_pk_constraint(name)["constrained_columns"] == key
    assert {c["name"] for c in inspector.get_columns("star_tarot_day_use")} == {"user_id", "business_date"}
    assert {c["name"] for c in inspector.get_columns("star_wish_day_count")} == {
        "business_date",
        "event_type",
        "event_count",
        "participant_count",
    }
    with engine.begin() as db:
        for uid in (401, 402):
            db.execute(sa.insert(StarAccountSign).values(user_id=uid, sign="aries"))
            db.execute(
                sa.insert(StarPersonalMessage).values(
                    user_id=uid,
                    business_date=DAY,
                    status="generated",
                    body="测试寄语",
                    model_version="m1",
                    prompt_version="p2",
                    elapsed_ms=36,
                    input_tokens=9,
                    output_tokens=4,
                )
            )
            db.execute(sa.insert(StarTarotDayUse).values(user_id=uid, business_date=DAY))
            db.execute(
                sa.insert(StarTarotDraw).values(
                    user_id=uid,
                    business_date=DAY,
                    request_id="same-key",
                    card_id="fool",
                    direction="upright",
                    meaning_snapshot={"text": "测试牌义"},
                    asset_version="a1",
                    deck_version="d1",
                )
            )
            db.execute(
                sa.insert(StarWish).values(
                    id=uid + 100,
                    user_id=uid,
                    request_id="wish-key",
                    body="测试心愿",
                    status="realized",
                    archived=True,
                    created_at=datetime(2026, 11, 1),
                    realized_at=datetime(2026, 11, 28),
                    reflection="测试感想",
                )
            )
            db.execute(
                sa.insert(StarWishDayActor).values(user_id=uid, business_date=DAY, event_type="archive")
            )
        db.execute(
            sa.insert(StarWishDayCount).values(
                business_date=DAY, event_type="archive", event_count=3, participant_count=2
            )
        )


def check_uniqueness_and_retention(engine):
    with engine.begin() as db:
        for model, extra in (
            (StarAccountSign, {"sign": "pisces"}),
            (StarPersonalMessage, {"business_date": DAY, "status": "new"}),
            (
                StarTarotDraw,
                {
                    "business_date": DAY,
                    "request_id": "different",
                    "card_id": "sun",
                    "direction": "reversed",
                    "meaning_snapshot": {},
                    "asset_version": "v2",
                    "deck_version": "v2",
                },
            ),
        ):
            with pytest.raises(sa.exc.IntegrityError), db.begin_nested():
                db.execute(sa.insert(model).values(user_id=401, **extra))

        wish = StarWish.__table__
        message = StarPersonalMessage.__table__
        wish_fields = sa.select(
            wish.c.status, wish.c.archived, wish.c.created_at, wish.c.realized_at, wish.c.reflection
        ).where(wish.c.id == 501)
        realized = ("realized", True, datetime(2026, 11, 1), datetime(2026, 11, 28), "测试感想")
        assert tuple(db.execute(wish_fields).one()) == realized
        db.execute(wish.update().where(wish.c.id == 501).values(archived=False))
        assert tuple(db.execute(wish_fields).one()) == (realized[0], False, *realized[2:])
        mine = (message.c.user_id == 401) & (message.c.business_date == DAY)
        db.execute(message.update().where(mine).values(body=None))
        assert tuple(
            db.execute(
                sa.select(
                    message.c.body,
                    message.c.status,
                    message.c.model_version,
                    message.c.prompt_version,
                    message.c.elapsed_ms,
                    message.c.input_tokens,
                    message.c.output_tokens,
                ).where(mine)
            ).one()
        ) == (None, "generated", "m1", "p2", 36, 9, 4)
        draw = StarTarotDraw.__table__
        db.execute(draw.delete().where(draw.c.user_id == 401))
        assert (
            db.scalar(
                sa.select(StarTarotDayUse.user_id).where(
                    StarTarotDayUse.user_id == 401, StarTarotDayUse.business_date == DAY
                )
            )
            == 401
        )


def check_cascade(engine):
    metadata = sa.MetaData()
    tables = [sa.Table(name, metadata, autoload_with=engine) for name in sorted(PERSONAL_TABLES)]
    with engine.begin() as db:
        # 再放入本人的可读牌面，与其他账号的同日记录分别验证级联。
        db.execute(
            sa.insert(StarTarotDraw).values(
                user_id=401,
                business_date=DAY,
                request_id="cascade",
                card_id="sun",
                direction="reversed",
                meaning_snapshot={"text": "测试牌义"},
                asset_version="a1",
                deck_version="d1",
            )
        )
        before = [db.execute(t.select().where(t.c.user_id == 402)).one() for t in tables]
        db.execute(sa.delete(User).where(User.id == 401))
        for table, other in zip(tables, before):
            assert db.execute(table.select().where(table.c.user_id == 401)).first() is None
            assert db.execute(table.select().where(table.c.user_id == 402)).one() == other
        assert tuple(
            db.execute(
                sa.select(StarWishDayCount.event_count, StarWishDayCount.participant_count).where(
                    StarWishDayCount.business_date == DAY, StarWishDayCount.event_type == "archive"
                )
            ).one()
        ) == (3, 2)


def roundtrip(engine, upgrade, downgrade):
    old = set(sa.inspect(engine).get_table_names())
    with engine.begin() as db:
        for uid in (401, 402):
            db.execute(sa.insert(User).values(id=uid, username=f"star-{uid}", password_hash="test"))
        db.execute(
            sa.insert(ConversationLog).values(id=700, user_id=402, role="user", content="迁移前测试消息")
        )
    upgrade()
    assert set(sa.inspect(engine).get_table_names()) - old == PERSONAL_TABLES | {"star_wish_day_count"}
    check_schema_and_seed(engine)
    check_uniqueness_and_retention(engine)
    check_cascade(engine)
    downgrade()
    assert set(sa.inspect(engine).get_table_names()) == old
    with engine.connect() as db:
        assert db.scalar(sa.select(User.username).where(User.id == 402)) == "star-402"
        assert (
            db.scalar(sa.select(ConversationLog.content).where(ConversationLog.id == 700)) == "迁移前测试消息"
        )


def test_private_schema_roundtrip_sqlite():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql("PRAGMA foreign_keys=ON")
        User.__table__.create(db)
        ConversationLog.__table__.create(db)
    revision = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(PRIVATE)
    assert revision.down_revision == PARENT

    def run(fn):
        with engine.begin() as db, Operations.context(MigrationContext.configure(db)):
            fn()

    try:
        roundtrip(engine, lambda: run(revision.module.upgrade), lambda: run(revision.module.downgrade))
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.getenv("STAR_MIGRATION_MYSQL_PORT"), reason="需要专用 MySQL 的本机端口")
def test_private_schema_from_existing_mysql_head(monkeypatch):
    with disposable_parent_copy(os.environ["STAR_MIGRATION_MYSQL_PORT"]) as engine:
        monkeypatch.setattr(
            "backend.config.get_mysql_sync_migration_url",
            lambda: engine.url.render_as_string(hide_password=False),
        )
        config = Config("alembic.ini")

        def migrate(operation, target):
            operation(config, target)
            with engine.connect() as db:
                assert MigrationContext.configure(db).get_current_revision() == target

        roundtrip(
            engine, lambda: migrate(command.upgrade, PRIVATE), lambda: migrate(command.downgrade, PARENT)
        )
