"""Execute the pet migration against temporary databases, preserving pre-existing users."""
import importlib.util
import os
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, inspect, select

from backend.database import Base
from backend.models.pet import PET_TABLE_NAMES
from backend.models.pet_admin import PET_ADMIN_TABLE_NAMES
from backend.models.pet_config import PET_CONFIG_TABLE_NAMES
from backend.models.pet_rule_job import PET_RULE_JOB_TABLE_NAMES
from backend.models.pet_interaction import PET_INTERACTION_TABLE_NAMES
from backend.models.user import User
from backend.models.pet_activity import PET_ACTIVITY_TABLE_NAMES
from backend.models.pet_budget import PET_BUDGET_TABLE_NAMES
from backend.models.pet_generation import PET_GENERATION_TABLE_NAMES
from backend.models.pet_return import PET_RETURN_TABLE_NAMES
from backend.models.pet_lifecycle import PET_LIFECYCLE_TABLE_NAMES


ROOT = Path(__file__).resolve().parents[1]


def migration(filename="v9i_pet_foundation.py"):
    spec = importlib.util.spec_from_file_location("pet_migration", ROOT / "alembic/versions" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('filename,table_names', [
    ('v9i_pet_foundation.py', PET_TABLE_NAMES),
    ('v9j_pet_admin.py', PET_ADMIN_TABLE_NAMES),
    ('v9k_pet_config.py', PET_CONFIG_TABLE_NAMES),
    ('v9l_pet_rule_job.py', PET_RULE_JOB_TABLE_NAMES),
    ('v9m_pet_interaction.py', PET_INTERACTION_TABLE_NAMES),
    ('v9n_pet_activity.py', PET_ACTIVITY_TABLE_NAMES),
    ('v9o_pet_budget.py', PET_BUDGET_TABLE_NAMES),
    ('v9p_pet_generation.py', PET_GENERATION_TABLE_NAMES),
    ('v9q_pet_return.py', PET_RETURN_TABLE_NAMES),
    ('v9r_pet_lifecycle.py', PET_LIFECYCLE_TABLE_NAMES),
    ('v9s_pet_health.py', {'pet_job_health'}),
    ('v9t_pet_text_visibility.py', {'pet_text_visibility'}),
    ('v9w_pet_photo_oss.py', {'pet_photo_asset','pet_photo_delete_job'}),
])
def test_migration_roundtrip_preserves_existing_users_and_matches_runtime_schema(filename, table_names):
    engine = create_engine(os.getenv("PET_TEST_MYSQL_SYNC_URL", "sqlite:///:memory:"))
    # The current config model includes the draft table and validation_error
    # added by v9x. Verify both migrations, including the intervening v9k shape.
    module = migration(filename)
    drafts = migration("v9x_pet_config_drafts.py") if filename == "v9k_pet_config.py" else None
    try:
        with engine.begin() as connection:
            User.__table__.create(connection)
            connection.execute(User.__table__.insert().values(id=7, username="retained-user", password_hash="fixture"))
            prerequisites=PET_TABLE_NAMES|PET_ADMIN_TABLE_NAMES if filename=='v9k_pet_config.py' else (PET_TABLE_NAMES if filename=='v9l_pet_rule_job.py' else set())
            if filename=='v9m_pet_interaction.py':prerequisites=PET_TABLE_NAMES|PET_ADMIN_TABLE_NAMES|PET_CONFIG_TABLE_NAMES
            if filename in {'v9t_pet_text_visibility.py','v9w_pet_photo_oss.py'}:prerequisites=PET_TABLE_NAMES
            if filename=='v9n_pet_activity.py':prerequisites=PET_TABLE_NAMES
            if filename=='v9o_pet_budget.py':prerequisites=PET_TABLE_NAMES|PET_CONFIG_TABLE_NAMES|PET_ADMIN_TABLE_NAMES|PET_ACTIVITY_TABLE_NAMES
            if filename=='v9p_pet_generation.py':prerequisites=PET_TABLE_NAMES|PET_CONFIG_TABLE_NAMES|PET_ADMIN_TABLE_NAMES|PET_ACTIVITY_TABLE_NAMES|PET_BUDGET_TABLE_NAMES
            if filename=='v9q_pet_return.py':prerequisites=PET_TABLE_NAMES|PET_CONFIG_TABLE_NAMES|PET_ADMIN_TABLE_NAMES|PET_ACTIVITY_TABLE_NAMES|PET_BUDGET_TABLE_NAMES|PET_GENERATION_TABLE_NAMES
            prerequisite_tables=[t for t in Base.metadata.sorted_tables if t.name in prerequisites]
            for table in prerequisite_tables:table.create(connection)
            baseline={'users'}|prerequisites
            with Operations.context(MigrationContext.configure(connection)):
                module.upgrade()
                if drafts:
                    before_drafts = inspect(connection)
                    assert set(before_drafts.get_table_names()) == baseline | (table_names - {"pet_config_draft_revision"})
                    assert "validation_error" not in {c["name"] for c in before_drafts.get_columns("pet_config_head")}
                    drafts.upgrade()
                actual = inspect(connection)
                assert set(actual.get_table_names()) == baseline | table_names
                for name in table_names:
                    table = Base.metadata.tables[name]
                    expected_columns=set(table.c.keys())
                    if name=="pet_resource":expected_columns-={"capabilities"} # Added by v9v.
                    if name=="pet_generation_task":expected_columns-={"created_at","updated_at"} # Added by v9u, tested separately.
                    if name=="pet_request_attempt":expected_columns-={"finished_at"}
                    assert {c["name"] for c in actual.get_columns(name)} == expected_columns
                    actual_unique = {tuple(x["column_names"]) for x in actual.get_unique_constraints(name)}
                    from sqlalchemy import UniqueConstraint
                    expected_unique = {tuple(c.name for c in x.columns) for x in table.constraints if isinstance(x, UniqueConstraint)}
                    assert actual_unique == expected_unique
                    actual_fk = {(tuple(x["constrained_columns"]), x["referred_table"], tuple(x["referred_columns"]),
                                  x["options"].get("ondelete", "RESTRICT")) for x in actual.get_foreign_keys(name)}
                    expected_fk = {(tuple(x.column_keys), x.referred_table.name,
                                    tuple(e.column.name for e in x.elements), x.ondelete) for x in table.foreign_key_constraints}
                    assert actual_fk == expected_fk
                # A downgraded module must leave unrelated data intact, then be reusable.
                if drafts:
                    drafts.downgrade()
                    assert "pet_config_draft_revision" not in inspect(connection).get_table_names()
                    assert "validation_error" not in {c["name"] for c in inspect(connection).get_columns("pet_config_head")}
                module.downgrade()
                assert set(inspect(connection).get_table_names()) == baseline
                assert connection.scalar(select(User.username).where(User.id == 7)) == "retained-user"
                module.upgrade()
                if drafts:
                    drafts.upgrade()
                assert set(inspect(connection).get_table_names()) == baseline | table_names
                if drafts:
                    drafts.downgrade()
                module.downgrade()
            for table in reversed(prerequisite_tables):table.drop(connection)
            User.__table__.drop(connection)
    finally:
        engine.dispose()


def test_pet_migration_is_registered_after_current_head():
    scripts = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    assert scripts.get_current_head() is not None
    assert scripts.get_revision("v9i_pet_foundation_001") is not None
    assert scripts.get_revision("v9i_pet_foundation_001").down_revision == "v9h_bgm_001"
    assert scripts.get_revision("v10x_pet_request_key_001").down_revision == "v10w_feed_image_001"


@pytest.mark.asyncio
async def test_startup_refuses_missing_pet_migration_without_creating_pet_tables(tmp_path, monkeypatch):
    from datetime import datetime
    from sqlalchemy.ext.asyncio import create_async_engine
    import backend.database as database
    from backend.models.feed_image_trace import TRACE_TABLES
    from backend.models.feed_video import FEED_VIDEO_TABLE_NAMES
    from backend.models.feed_video_upload import UPLOAD_TABLE_NAMES
    from backend.models.visitor import VISITOR_TABLE_NAMES, VisitorActivation

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'startup.sqlite'}")
    monkeypatch.setattr(database, "engine", engine)
    try:
        # Startup checks visitor activation and feed migrations before pets.
        required = VISITOR_TABLE_NAMES | FEED_VIDEO_TABLE_NAMES | UPLOAD_TABLE_NAMES | TRACE_TABLES
        async with engine.begin() as conn:
            await conn.run_sync(lambda db: Base.metadata.create_all(db, tables=[Base.metadata.tables[n] for n in required]))
            await conn.execute(VisitorActivation.__table__.insert().values(id=1, enabled_at=datetime(2026, 1, 1)))
        with pytest.raises(RuntimeError, match="养宠数据库迁移未完成"):
            await database.create_all_tables()
        async with engine.connect() as connection:
            names = await connection.run_sync(lambda c: inspect(c).get_table_names())
        assert not any(name.startswith("pet_") for name in names)
    finally:
        await engine.dispose()
