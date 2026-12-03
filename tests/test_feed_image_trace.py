"""朋友圈配图追溯（STEP-002）。通过真实迁移和独立会话读回批次。"""

from datetime import datetime
import os
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.models.admin_config import AdminConfig
from backend.models.feed_post import FeedPost
from backend.services import feed_image_trace as trace


def post(text="原正文"):
    return FeedPost(content_text=text, scheduled_publish_time=datetime(2026, 12, 2),
                    generation_status="generating", city="杭州", season="冬", emotion="平静",
                    base_likes=1, like_multiplier=1, dedup_hash="fixture")


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    server = None
    port = os.environ.get("FEED_TRACE_TEST_PORT")
    if port:
        name = "feed_trace_test_" + uuid4().hex
        url = URL.create("mysql+pymysql", username="root", password="feed-v15-isolated-local",
                         host="127.0.0.1", port=int(port), database="feed_verification")
        server = create_engine(url)
        with server.begin() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
        engine = create_async_engine(url.set(drivername="mysql+asyncmy", database=name))
    else:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'trace.db'}")
        @event.listens_for(engine.sync_engine, "connect")
        def foreign_keys(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

    from alembic.config import Config
    from alembic.script import ScriptDirectory
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("v10w_feed_image_001").module
    def setup(conn):
        FeedPost.__table__.create(conn)
        AdminConfig.__table__.create(conn)
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(setup)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as conn:
            def teardown(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    migration.downgrade()
                assert set(inspect(sync).get_table_names()) == {"feed_post", "admin_config"}
            await conn.run_sync(teardown)
        await engine.dispose()
        if server:
            with server.begin() as conn:
                conn.exec_driver_sql(f"DROP DATABASE `{name}`")
            server.dispose()


async def batch(db, post_id, **kwargs):
    return await trace.create_batch(db, post_id, entry="admin_text", body_source="direct",
        inputs={"text": "原正文", "post_version": 1, "target": 2, "image_enabled": True,
                "scene": {"city": "杭州"}, "description_state": "not_applicable"}, **kwargs)


@pytest.mark.asyncio
async def test_history_is_independent_of_edits_and_configuration_cleanup(store):
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        b = await batch(db, p.id)
        snap = {"model": "模型1", "prompt": "草稿原文", "prompt_version": 3, "model_version": 2}
        config = AdminConfig(config_key="配图测试", config_value=snap["prompt"], version=3)
        db.add(config)
        await trace.fix_stage(db, b.id, "route", snap)
        await trace.finish_stage(db, b.id, "route", {"image_type": "daily"})
        p.content_text, p.post_version = "修改后的正文", 2
        config.config_value = "新配置"
        await db.flush()
        await db.delete(config)
    async with store() as db:
        record = await trace.read_batch(db, p.id, b.id)
        assert record["inputs"]["text"] == "原正文"
        assert record["inputs"]["post_version"] == 1
        assert record["stages"]["route"]["snapshot"] == snap
        assert record["stages"]["route"]["result"] == {"image_type": "daily"}
        assert (await db.scalars(select(AdminConfig))).all() == []


@pytest.mark.asyncio
async def test_frozen_and_closed_reject_changes(store):
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        b = await batch(db, p.id)
        await trace.fix_stage(db, b.id, "route", {"version": 1})
        with pytest.raises(trace.TraceConflict):
            await trace.fix_stage(db, b.id, "route", {"version": 2})
        await trace.finish_stage(db, b.id, "route", {"image_type": "daily"})
        with pytest.raises(trace.TraceConflict):
            await trace.finish_stage(db, b.id, "route", {"image_type": "selfie"})
        await trace.close_batch(db, b.id, "partial")
        with pytest.raises(trace.TraceConflict):
            await trace.add_image(db, b.id, 1, status="stored", url="/late.webp")


@pytest.mark.asyncio
async def test_select_by_post_batch_and_trial(store):
    async with store.begin() as db:
        p, other = post(), post()
        db.add_all([p, other])
        await db.flush()
        a, b = await batch(db, p.id), await batch(db, p.id)
        trials = [await batch(db, p.id, kind="trial", source_batch_id=a.id) for _ in range(2)]
        with pytest.raises(trace.TraceConflict):
            await batch(db, other.id, kind="trial", source_batch_id=a.id)
        assert await trace.read_batch(db, other.id, a.id) is None
    async with store() as db:
        history = await trace.post_history(db, p.id)
        assert set(history["formal"]) == {a.id, b.id}
        assert set(history["trial"]) == {t.id for t in trials}
        detail = await trace.read_batch(db, p.id, trials[0].id)
        assert detail["source_batch_id"] == a.id and detail["kind"] == "trial"
        assert (await trace.post_history(db, other.id))["record_state"] == "no_history"
        assert (await trace.post_history(db, other.id))["formal_totals"] is None


@pytest.mark.asyncio
async def test_no_image_source_facts(store):
    async with store.begin() as db:
        manual, auto, old = post(), post(), post()
        db.add_all([manual, auto, old])
        await db.flush()
        await trace.save_origin(db, manual.id, "admin_text", "direct", "manual_unchecked",
                                {"description_state": "not_applicable"})
        await trace.save_origin(db, auto.id, "scheduled", "generated", "auto_zero",
                                {"target": 0, "weights": [100, 0, 0, 0]})
    async with store() as db:
        for p, reason in [(manual, "manual_unchecked"), (auto, "auto_zero")]:
            item = await trace.post_history(db, p.id)
            assert item["record_state"] == "origin_only" and item["origin"]["reason"] == reason
            assert item["formal"] == []
            assert item["formal_totals"] == {"manual_retries": 0, "failed_batches": 0}
        assert (await trace.post_history(db, old.id))["origin"] is None


@pytest.mark.asyncio
async def test_provider_usage_preserves_unit_zero_missing_and_error(store):
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        for status, value, unit in [("known", 2.5, "积分"), ("zero", 0, "积分"),
                                    ("not_provided", None, None), ("read_failed", None, None)]:
            b = await batch(db, p.id)
            await trace.fix_request(db, b.id, {"provider": "测试", "model": "模型", "prompt": "实际描述"})
            await trace.set_usage(db, b.id, status, value, unit)
            detail = await trace.read_batch(db, p.id, b.id)
            assert detail["request"]["usage"] == {"status": status, "value": value, "unit": unit}


@pytest.mark.asyncio
async def test_trace_redacts_signed_urls_inside_provider_error_messages(store):
    from backend.models.feed_image_trace import FeedImageRequest

    public = "https://assets.example/公园（清晨）.png?view=大，图&tag=A%2bB"
    signed = public + "&X-Tos-Credential=test-id&X-Tos-Signature=test-signature"
    other = "https://cdn.example/b.png"
    message = f"下载失败（{signed}），另一路 {other}。"
    expected = f"下载失败（{public}），另一路 {other}。"
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        b = await batch(db, p.id)
        await trace.fix_request(db, b.id, {"prompt": "保留原来的业务描述", "image": public})
        # 模拟历史批次保存过供应商原始失败项。详情读取也要保护这样的记录。
        req = await db.get(FeedImageRequest, b.id)
        req.returned = [{"error": {"message": message}}]
        await trace.add_image(db, b.id, 1, status="provider_failed", detail={"message": message})
    async with store() as db:
        record = await trace.read_batch(db, p.id, b.id)
        assert record["request"]["returned"][0]["error"]["message"] == expected
        assert record["images"][0]["detail"]["message"] == expected
        assert record["request"]["payload"] == {"prompt": "保留原来的业务描述", "image": public}
