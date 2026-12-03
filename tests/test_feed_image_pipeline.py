"""M3 跨 STEP。用 HTTP 接收端、数据库以及供应商替身走真正的建帖、恢复和收尾。"""
import asyncio
from datetime import datetime
import json
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from backend.constants.feed_image_prompts import MODEL_KEYS, PROMPT_KEYS, PURPOSES
from backend.models.admin_config import AdminConfig
from backend.models.feed_image_trace import FeedImageBatch
from backend.models.feed_post import FeedPost
from backend.services import feed_image_trace as trace
from backend.services.feed_image_generation import ProviderResult
from backend.services.feed_image_pipeline import FeedImagePipeline, create_post_batch
from tests.test_feed_image_generation import Vendor, transfer
from tests.test_feed_image_plan import route_body, frame_body
from tests.test_feed_image_text import capture, reply
from tests.test_feed_image_trace import post, store


@pytest_asyncio.fixture
async def flows(store):
    async with store.begin() as db:
        for name in PURPOSES:
            for key, value in ((PROMPT_KEYS[name],"P-"+name),(MODEL_KEYS[name],"M-"+name)):
                db.add(AdminConfig(config_key=key,config_value=value,version=1))
    v=Vendor()
    v.answer=ProviderResult(True,[{"id":"A","url":"https://fixture/one"}])
    return FeedImagePipeline(store,v,transfer,v.clock),v


async def create(store, entry="admin_text", *, body="我吃的面里有笋", manual=None, target=3, reader=None):
    async with store.begin() as db:
        p=post(body)
        b=await create_post_batch(db,p,entry=entry,body_source="direct" if entry=="admin_text" else "generated",
            image_enabled=True,scene={"city":"杭州"},manual_type=manual,explicit=target,count_reader=reader)
    return b


def receiver(seen):
    async def response(req):
        payload=json.loads(req.content)
        name=payload["model"].removeprefix("draft-").removeprefix("M-")
        inp=json.loads(payload["messages"][1]["content"])
        seen.append((name,inp,payload["messages"][0]["content"]))
        if name=="route":
            person="新发型" in inp["text"]
            return reply(route_body((0.7,0.2) if person else (0.1,0.9),(0.8,0.1,0.1)))
        scene_phrases = {
            "在同一公园捡银杏叶":"手指捏住一片扇形金黄银杏叶",
            "去公园看棋":"石桌棋盘旁，棋子排在交叉点",
            "在家想起海边":"家中窗边看着一张海边旧照片",
        }
        return reply(frame_body(inp["target"],scene_phrases.get(inp["text"],inp["text"])))
    return response


@pytest.mark.asyncio
async def test_process_stops_after_creation_for_all_entries_then_scan_resumes(store,flows,monkeypatch):
    pipeline,v=flows
    batches=[await create(store,k) for k in ("scheduled","admin_text","admin_ai")]
    async with store.begin() as db:
        for b in batches:
            row=await db.get(FeedPost,b.post_id)
            assert row.generation_status=="generating" and b.inputs["target"]==3
        row=await db.get(FeedPost,batches[1].post_id)
        row.content_text="运营编辑"; row.post_version+=1
    seen=[]
    async with capture(monkeypatch,receiver(seen)):
        await pipeline.recover()
        await pipeline.recover()
    assert len(v.submitted)==3 and len(seen)==6
    async with store() as db:
        for b in batches:
            doc=await trace.read_batch(db,b.post_id,b.id)
            p=await db.get(FeedPost,b.post_id)
            assert p.generation_status=="ready" and p.image_urls==[f"https://cdn.invalid/lxm/posts/{p.id}/{b.id}/01.webp"]
            assert doc["outcome"]=="partial" and doc["inputs"]["text"]=="我吃的面里有笋"
            assert doc["branch"]=="env_group" and doc["stages"]["image"]["result"]["target"]==3
        assert (await db.get(FeedPost,batches[1].post_id)).content_text=="运营编辑"


@pytest.mark.asyncio
async def test_live_worker_and_scanner_do_not_duplicate_and_resume_zero_weights(store,flows,monkeypatch):
    runner,v=flows
    b=await create(store,target=None,reader=AsyncMock(return_value=0))
    assert b.inputs["target"]==1 and b.inputs["weights"]=={"1":0,"2-3":0,"4":0}
    seen=[]
    entered, release=asyncio.Event(),asyncio.Event()
    async def handle(req):
        entered.set()
        await release.wait()
        return await receiver(seen)(req)
    async with capture(monkeypatch,handle):
        task=asyncio.create_task(runner.run(b.id))
        await asyncio.wait_for(entered.wait(),5)
        try:
            await asyncio.wait_for(runner.recover(),5)
            async with store() as db:
                assert (await db.get(FeedPost,b.post_id)).generation_status=="generating"
        finally:
            release.set()
        assert (await task).status=="closed"
    assert [x[0] for x in seen]==["route","env_single"] and len(v.submitted)==1


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_at",["route","extract","image"])
async def test_storage_fault_blocks_only_following_stage_and_resumes_exact_batch(store,flows,monkeypatch,failed_at):
    runner,v=flows
    b=await create(store)
    seen=[]
    finish=trace.finish_stage
    async def reject(db,bid,name,*args,**kwargs):
        if name==failed_at:
            raise OperationalError("save",{},Exception("注入"))
        return await finish(db,bid,name,*args,**kwargs)
    async with capture(monkeypatch,receiver(seen)):
        with monkeypatch.context() as mp:
            if failed_at=="image":
                mp.setattr(trace,"fix_request",AsyncMock(side_effect=OperationalError("save",{},Exception())))
            else:
                mp.setattr(trace,"finish_stage",reject)
            assert (await runner.run(b.id)).status=="save_failed"
        assert [x[0] for x in seen]==(["route"] if failed_at=="route" else ["route","env_group"])
        assert not v.submitted
        async with store() as db:
            doc=await trace.read_batch(db,b.post_id,b.id)
            assert doc["resume_at"]==failed_at+"_save"
            assert (await db.get(FeedPost,b.post_id)).generation_status=="generating"
        await runner.recover()
    assert len(seen)==2 and len(v.submitted)==1


@pytest.mark.asyncio
async def test_route_exhausted_and_extract_exhausted_have_no_images(store,flows,monkeypatch):
    runner,v=flows
    a=await create(store)
    b=await create(store,manual="selfie")
    received=[]
    async def bad(req):
        received.append(json.loads(req.content)["model"])
        return reply("{}")
    async with capture(monkeypatch,bad):
        assert (await runner.run(a.id)).result["outcome"]=="route_failed"
        assert (await runner.run(b.id)).result["outcome"]=="extract_failed"
    assert received==["M-route"]*2+["M-person_group"]*4 and not v.submitted
    async with store() as db:
        assert (await db.get(FeedPost,b.post_id)).image_type=="selfie"
        assert (await db.get(FeedPost,a.post_id)).image_urls is None
        assert (await trace.read_batch(db,b.post_id,b.id))["stages"]["route"]["attempts"]==0


@pytest.mark.asyncio
@pytest.mark.parametrize("corrected", [True, False])
async def test_invalid_framing_is_retried_at_extraction(store, flows, monkeypatch, corrected):
    runner, vendor = flows
    batch = await create(store, manual="selfie", target=1)
    valid = frame_body(1)
    invalid = json.loads(valid)
    invalid["plans"][0]["shot"] = "medium close-up, half-body"
    responses = [json.dumps(invalid), valid] if corrected else [json.dumps(invalid)] * 4
    calls = AsyncMock(side_effect=[reply(raw) for raw in responses])
    async with capture(monkeypatch, calls):
        await runner.run(batch.id)
    async with store() as db:
        doc = await trace.read_batch(db, batch.post_id, batch.id)
    assert [a["status"] for a in doc["attempts"]] == (["invalid", "accepted"] if corrected else ["invalid"] * 4)
    assert "shot" in json.loads(doc["attempts"][0]["response"])["validation_error"]
    if corrected:
        assert len(vendor.submitted) == 1 and doc["outcome"] == "complete"
    else:
        assert doc["outcome"] == "extract_failed" and doc["request"] is None and not vendor.submitted
        assert "shot" in doc["stages"]["extract"]["result"]["validation_error"]


@pytest.mark.asyncio
async def test_recover_frozen_english_plan_preserves_extraction_and_stops_before_submission(store, flows, monkeypatch):
    from backend.services.feed_seedream_provider import SeedreamImageProvider
    from backend.services import feed_image_history

    runner, _ = flows
    monkeypatch.setattr(feed_image_history, "publication_state", AsyncMock(return_value="public"))
    runner.provider = SeedreamImageProvider()
    monkeypatch.setattr(runner.provider, "configuration", lambda: {"configured": True})
    monkeypatch.setattr(runner.provider, "submit", AsyncMock(side_effect=AssertionError("unexpected submission")))
    monkeypatch.setenv("FEED_IMAGE_REFERENCE_PUBLIC_URL", "https://cdn.example.test/reference.jpg")
    batch = await create(store, manual="selfie", target=1)
    saved = json.loads(frame_body(1))
    saved["plans"][0].update(position=1, angle="selfie angle", shot="medium close-up", composition="subject on the left")
    async with store.begin() as db:
        await trace.fix_stage(db, batch.id, "extract", {"purpose": "person_single", "prompt_version": 1})
        await trace.finish_stage(db, batch.id, "extract", saved)
        (await db.get(FeedImageBatch, batch.id)).resume_at = "awaiting_provider"
    await runner.recover()
    await runner.recover()
    async with store() as db:
        doc = await trace.read_batch(db, batch.post_id, batch.id)
        assert doc["outcome"] == "extract_failed" and doc["closed_at"] and doc["request"] is None
        assert doc["stages"]["extract"]["result"] == saved
        reason = doc["stages"]["image"]["result"]["validation_error"]
        assert all(field in reason for field in ("angle", "shot", "composition"))
        detail = await feed_image_history.detail(db, batch.post_id)
        assert detail["can_retry_pipeline"] and not detail["can_retry_image"]
        assert detail["selected_summary"]["stages"]["extract"] == "invalid_plan"
    runner.provider.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_branch_markers_and_semantic_input_in_controlled_plans(store,flows,monkeypatch):
    runner,v=flows
    v.answer=ProviderResult(True,[{"error":"不可用","id":"F"}])
    seen=[]
    cases=[("我吃的面里有笋",None,1,"env_single"),("我到公园试了新发型",None,1,"person_single"),
           ("在同一公园捡银杏叶","selfie",3,"person_group"),("去公园看棋","scenery",3,"env_group"),
           ("在家想起海边","daily",1,"env_single")]
    async with capture(monkeypatch,receiver(seen)):
        for body,manual,target,branch in cases:
            b=await create(store,body=body,manual=manual,target=target)
            assert (await runner.run(b.id)).result["outcome"]=="images_failed"
            async with store() as db:
                doc=await trace.read_batch(db,b.post_id,b.id)
                assert doc["branch"]==branch
                detail=doc["stages"]["extract"]["result"]["plans"][0]["content_zh"]
                anchor={"在同一公园捡银杏叶":"扇形金黄银杏叶","去公园看棋":"棋盘","在家想起海边":"家中窗边"}.get(body,body)
                assert anchor in detail
                assert doc["images"][0]["provider_id"]=="F" and doc["images"][0]["status"]=="provider_failed"
            assert seen[-1][0]==branch and seen[-1][1]["text"]==body and seen[-1][2]=="P-"+branch


@pytest.mark.asyncio
async def test_deadline_finalizes_once_and_public_reader_respects_schedule(store,flows,monkeypatch):
    from backend.database import Base
    from backend.models.feed_video import FEED_VIDEO_TABLE_NAMES
    from backend.services import feed_service as public
    runner,v=flows
    engine=store.kw["bind"]
    tables=[t for t in Base.metadata.sorted_tables if t.name in FEED_VIDEO_TABLE_NAMES]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c:Base.metadata.create_all(c,tables=tables))
    monkeypatch.setattr(public,"get_life_feed_config",AsyncMock(return_value="7d"))
    b=await create(store,target=1)
    scheduled=datetime(2026,12,2,10,30)
    async with store.begin() as db:
        (await db.get(FeedPost,b.post_id)).scheduled_publish_time=scheduled
    async def visible(at):
        async with store() as db:
            return await db.scalar(select(FeedPost.id).where(FeedPost.id==b.post_id,await public.visible_post_condition(at)))
    v.answer=ProviderResult(False,[])
    async with capture(monkeypatch,receiver([])):
        assert (await runner.run(b.id)).status=="pending"
        assert await visible(scheduled) is None
        v.now=datetime(2026,12,2,10,17)
        await runner.recover()
        assert await visible(v.now) is None and await visible(scheduled)==b.post_id
        v.answer=ProviderResult(True,[{"url":"https://fixture/late"}])
        await runner.recover()
    async with store() as db:
        doc=await trace.read_batch(db,b.post_id,b.id)
        assert doc["outcome"]=="provider_unconfirmed" and not doc["images"]
    assert len(v.submitted)==1 and len(v.queried)==1
    async with engine.begin() as conn:
        await conn.run_sync(lambda c:Base.metadata.drop_all(c,tables=tables))
