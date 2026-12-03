import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Header, HTTPException
from sqlalchemy import func, select

from backend.database import Base, get_db
from backend.models import AdminUser, FeedPost
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin
from backend.models.feed_video import FEED_VIDEO_TABLE_NAMES
from backend.routers.admin import feed_mgmt as api
from backend.services import feed_service, feed_publish_service
from backend.utils.admin_auth import get_current_admin
from tests.test_feed_image_pipeline import flows, store, capture, receiver


@pytest_asyncio.fixture
async def web(store, flows, monkeypatch):
    names = FEED_VIDEO_TABLE_NAMES | {"admin_users", "admin_operation_logs"}
    extra = [t for t in Base.metadata.sorted_tables if t.name in names]
    engine = store.kw["bind"]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=extra))
    roles = ["super_admin", "ai_trainer", "ops_admin", "observer", "tech_ops"]
    actors = [AdminUser(id=i+1, role=r, username=r, password_hash="test") for i,r in enumerate(roles)]
    async with store.begin() as db:
        db.add_all(actors)
    async def db_dep():
        async with store() as db:
            yield db
    async def role(x_role: str = Header("super_admin")):
        if x_role not in roles:
            raise HTTPException(401, "请登录")
        return actors[roles.index(x_role)]
    values = {}
    async def read(key, default):
        return values.get(key,default)
    for mod in (api, feed_service, feed_publish_service):
        monkeypatch.setattr(mod,"get_life_feed_config",read)
    pipeline, vendor = flows
    monkeypatch.setattr(api,"feed_image_pipeline",pipeline)
    generator = AsyncMock(return_value={"post_text":"生成后的正文","emotion":"平静","dedup_hash":"sample","hashtags":[]})
    monkeypatch.setattr(api.feed_content_service, "generate_post_text", generator)
    app = FastAPI()
    app.include_router(api.router,prefix="/api/admin")
    app.dependency_overrides.update({get_db:db_dep,get_current_admin:role})
    seen = []
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            async with capture(monkeypatch, receiver(seen)):
                yield SimpleNamespace(client=client, values=values, body_model=generator, seen=seen,
                                      pipeline=pipeline, vendor=vendor, app=app)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.drop_all(c,tables=extra))


ROOT = "/api/admin/feed/posts"


async def send(web,mode="upload", **kwargs):
    data = {"content_text":"  正文逐字保留。\n"} if mode=="upload" else {"description":"  创作描述  "}
    return await web.client.post(ROOT,json={"mode":mode,**data,**kwargs})


@pytest.mark.asyncio
async def test_immediate_post_is_public_up_to_end_of_second(store, web, monkeypatch):
    now = datetime(2026, 12, 2, 12, 0, 35, 900000)
    monkeypatch.setattr(api, "feed_now", lambda: now)
    created = (await send(web)).json()["data"]
    assert created["public"] and created["publication_state"] == "public"
    async with store() as db:
        saved = await db.get(FeedPost, created["id"])
        assert saved.scheduled_publish_time == now.replace(microsecond=0)
        assert saved.scheduled_publish_time.isoformat() == created["scheduled_publish_time"]
    future = now.replace(microsecond=0) + timedelta(seconds=1)
    planned = (await send(web, scheduled_publish_time=future.isoformat())).json()["data"]
    assert not planned["public"] and planned["publication_state"] == "scheduled"


@pytest.mark.asyncio
async def test_legacy_sources_and_contradictions(store, web):
    for mode, extra, reason in (("upload",{}, "manual_unchecked"),("upload",{"image_type":"selfie"},"manual_unchecked"),
        ("upload",{"image_urls":["https://fixture/a"]},"uploaded_media"),("ai_generate",{},"manual_unchecked")):
        resp=(await send(web,mode,**extra)).json()
        assert resp["code"]==0 and resp["data"]["batch_id"] is None and resp["data"]["public"]
        async with store() as db:
            origin=await db.get(FeedImageOrigin,resp["data"]["id"])
            assert origin.reason==reason and origin.body_source==("direct" if mode=="upload" else "generated")
            if mode=="upload":
                assert origin.facts["text"]=="  正文逐字保留。\n" and origin.facts["description_state"]=="not_applicable"
            else:
                assert origin.facts["description"]=="  创作描述  " and origin.facts["text"]=="生成后的正文"
    assert not web.seen and len(web.vendor.submitted)==0 and web.body_model.await_count==1
    for mode in ("upload","ai_generate"):
        for extra in ({"image_enabled":True,"selection":"auto","image_type":"daily"},
                      {"image_enabled":True,"image_urls":["uploaded"]},{"image_enabled":False,"target_count":1}):
            assert (await send(web,mode,**extra)).json()["code"]!=0
    assert (await send(web,"ai_generate",image_type="bad")).json()["code"]!=0
    web.body_model.side_effect=api.FeedContentError("失败")
    assert (await send(web,"ai_generate",image_enabled=True)).json()["code"]!=0
    async with store() as db:
        assert await db.scalar(select(func.count(FeedPost.id)))==4
    assert not web.seen


@pytest.mark.asyncio
async def test_creation_count_source_routing_and_retry(store,web,monkeypatch):
    monkeypatch.setattr("backend.services.feed_image_plan.random.random",lambda:0.5)
    for mode in ("upload","ai_generate"):
        for weights, expected in ((None,None),((0,4,0),3),((0,0,0),1)):
            keys=("feed_image_count_1_weight","feed_image_count_2_3_weight","feed_image_count_4_weight")
            web.values.clear()
            if weights:
                web.values.update(zip(keys,weights))
            targets=[]
            for manual in (False,True):
                before=len(web.seen)
                data=(await send(web,mode,image_enabled=True,selection="manual" if manual else "auto",
                                 **({"image_type":"daily"} if manual else {}))).json()["data"]
                assert data["generation_status"]=="generating" and not data["public"] and data["batch_id"]
                async with store() as db:
                    b=await db.get(FeedImageBatch,data["batch_id"])
                    targets.append(b.inputs["target"])
                    assert b.inputs["text"]==("  正文逐字保留。\n" if mode=="upload" else "生成后的正文")
                    assert b.image_type=="daily" and b.closed_at and 1<=targets[-1]<=4
                    if expected:
                        assert targets[-1]==expected
                    if weights==(0,0,0):
                        assert b.inputs["rule"]=="zero_weights" and b.inputs["reason"]
                assert len(web.seen)-before==(1 if manual else 2)
            assert targets[0]==targets[1]
    assert web.body_model.await_count==6
    legacy=(await send(web,"ai_generate",image_type="selfie",request_id=str(uuid4()))).json()["data"]
    assert legacy["id"] and legacy["current_stage"]=="extract"
    # 同个幂等键的并发 AI 发帖仅生成一次正文；冲突复用能识别。
    ident=str(uuid4())
    before=web.body_model.await_count
    rows=await asyncio.gather(*(send(web,"ai_generate",request_id=ident) for _ in range(2)))
    assert rows[0].json()["data"]["id"]==rows[1].json()["data"]["id"] and web.body_model.await_count==before+1
    assert (await send(web,"ai_generate",request_id=ident,description="另一条描述")).status_code==409


@pytest.mark.asyncio
async def test_commit_precedes_worker_and_manual_explicit_overrides(store,web,monkeypatch):
    original=web.pipeline.run
    stopped=AsyncMock()
    monkeypatch.setattr(web.pipeline,"run",stopped)
    web.values.update(feed_image_count_1_weight=0,feed_image_count_2_3_weight=0,feed_image_count_4_weight=0)
    for mode in ("upload","ai_generate"):
        reply=(await send(web,mode,image_enabled=True,target_count=4)).json()["data"]
        async with store() as db:
            b=await db.get(FeedImageBatch,reply["batch_id"])
            assert b.inputs["rule"]=="explicit" and b.inputs["target"]==4 and b.post_id==reply["id"]
    assert stopped.await_count==2 and not web.seen
    monkeypatch.setattr(web.pipeline,"run",original)
    await web.pipeline.recover()
    assert len(web.vendor.submitted)==2 and len(web.seen)==4
