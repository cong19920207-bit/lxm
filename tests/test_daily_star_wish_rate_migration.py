"""Validate the rate window migration independently of the account's private wishes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, inspect, select

from backend.models.daily_star_private import StarWishRateEvent, StarWishReceipt
from backend.models.user import User


def check_rate_migration(conn):
    scripts = ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")))
    revision = scripts.get_revision("v10y_star_wish_rate_001")
    assert revision.down_revision == "v10x_pet_request_key_001"
    User.__table__.create(conn)
    StarWishReceipt.__table__.create(conn)
    conn.execute(User.__table__.insert().values(id=21, username="test-owner", password_hash="fixture"))
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    actions = [("create", 5), ("create", 5), ("edit", 1), ("create", 90)]
    for i, (action, seconds) in enumerate(actions, 1):
        conn.execute(StarWishReceipt.__table__.insert().values(
            user_id=21, request_id=str(i), generation=0, action=action, wish_id=i,
            business_date=now.date(), occurred_at=now - timedelta(seconds=seconds),
        ))

    table = StarWishRateEvent.__tablename__
    with Operations.context(MigrationContext.configure(conn)):
        revision.module.upgrade()
        inspector = inspect(conn)
        columns = {col["name"]: col for col in inspector.get_columns(table)}
        assert set(columns) == {"id", "user_id", "accepted_at"}
        if conn.dialect.name == "mysql":
            assert columns["accepted_at"]["type"].fsp == 6
        assert {tuple(i["column_names"]) for i in inspector.get_indexes(table)} == {
            ("user_id", "accepted_at"), ("accepted_at",)
        }
        assert inspector.get_foreign_keys(table)[0]["options"]["ondelete"] == "CASCADE"
        rows = conn.execute(select(StarWishRateEvent.user_id, StarWishRateEvent.accepted_at)).all()
        assert rows == [(21, now - timedelta(seconds=5))] * 2
        revision.module.downgrade()
        assert table not in inspect(conn).get_table_names()
        assert conn.scalar(select(func.count()).select_from(StarWishReceipt)) == len(actions)


def test_wish_rate_migration_and_rollback():
    with create_engine("sqlite://").begin() as conn:
        check_rate_migration(conn)
