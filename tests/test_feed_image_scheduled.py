from datetime import date
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.database import Base
from backend.models.feed_image_trace import FeedImageOrigin, FeedImageBatch
from backend.models.feed_post import FeedPost
from backend.models.life_plan import LifePlan
from backend.models.worldview_snapshot import WorldviewSnapshot
from backend.services import feed_publish_service as scheduled
from backend.services.feed_image_plan import target_count
from backend.tasks.life_feed_task import daily_feed_publish_task
from tests.test_feed_image_pipeline import capture, flows, receiver, store
from tests.test_step013_feed_publish import _scene, _draft


@pytest.mark.asyncio
@pytest.mark.parametrize("weights,draw,expected,manual", [
    ((0,1,0,0),0,1,1), ((4,3,2,1),0,0,1), ((1,0,0,0),0.9,0,1)])
async def test_scheduled_task_writes_origin_and_runs_only_positive_target(
        store, flows, monkeypatch, weights, draw, expected, manual):
    from backend.services.feed_image_plan import COUNT_KEYS
    cfg = dict(zip((pair[0] for pair in COUNT_KEYS.values()), weights))
    async def read(key, default):
        return cfg.get(key, default)
    monkeypatch.setattr(scheduled, "async_session_maker", store)
    monkeypatch.setattr(scheduled, "get_life_feed_config", read)
    monkeypatch.setattr(scheduled, "feed_image_pipeline", flows[0])
    monkeypatch.setattr(scheduled.feed_content_service, "generate_post_text", AsyncMock(return_value=_draft()))
    monkeypatch.setattr("backend.services.feed_image_plan.random.random", lambda: draw)
    tables = [LifePlan.__table__, WorldviewSnapshot.__table__]
    async with store.kw["bind"].begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    try:
        async with store.begin() as db:
            db.add(LifePlan(plan_date=date.today(), scenes=[_scene(1,"08:00-09:00")],gen_status="ready"))
        seen = []
        async with capture(monkeypatch, receiver(seen)):
            await daily_feed_publish_task()
        async with store() as db:
            post = (await db.scalars(select(FeedPost))).one()
            origin = await db.get(FeedImageOrigin, post.id)
            batch = await db.scalar(select(FeedImageBatch))
            assert post.generation_status == "ready" and post.actual_publish_time is None
            assert origin.facts["target"] == expected and origin.facts["text"] == _draft()["post_text"]
            assert origin.entry == "scheduled" and origin.body_source == "generated"
            if expected:
                assert post.image_urls and batch.outcome == "complete" and origin.reason is None
                assert [s[0] for s in seen] == ["route","env_single"] and len(flows[1].submitted) == 1
            else:
                assert origin.reason == "auto_zero" and batch is None and not seen and not flows[1].submitted
        assert (await target_count("admin_text", read=read))["target"] == manual
    finally:
        async with store.kw["bind"].begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.drop_all(c,tables=tables))
