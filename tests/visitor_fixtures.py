"""Disposable visitor schemas. A supplied port must belong to the local test MySQL."""
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
import os

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.engine import URL


def visitor_migration(conn):
    script = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    with Operations.context(MigrationContext.configure(conn)):
        # The migration also works with Alembic's normal EnvironmentContext.
        from unittest.mock import patch
        for revision in ("v10f_visitor_analytics_001", "v10q_visitor_coverage_001", "v10r_visitor_page_001",
                         "v10s_visitor_duration_001", "v10t_visitor_cohort_001", "v10u_visitor_chat_001",
                         "v10v_star_usage_001"):
            migration = script.get_revision(revision).module
            with patch.object(migration.context, "is_offline_mode", return_value=False):
                migration.upgrade()


@contextmanager
def isolated_schema():
    port = os.environ.get("VISITOR_TEST_MYSQL_PORT")
    if not port:
        engine = create_engine("sqlite://")
        try:
            yield engine
        finally:
            engine.dispose()
        return
    admin = create_engine(URL.create("mysql+pymysql", username="root", password=os.getenv("VISITOR_TEST_MYSQL_PASSWORD","isolated-visitor-test"),
                                     host="127.0.0.1", port=int(port)))
    name = "visitor_test_" + uuid4().hex
    engine = create_engine(admin.url.set(database=name))
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP DATABASE IF EXISTS `{name}`")
        admin.dispose()
