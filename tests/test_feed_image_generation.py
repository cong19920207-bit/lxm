"""STEP-008。可控时间和替身供应商，结果按批次、顺序与地址核实。"""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from backend.services import feed_image_trace as trace
from backend.services.feed_image_generation import ProviderResult, run_images
from tests.test_feed_image_trace import post, store


class Vendor:
    def __init__(self):
        self.now = datetime(2026,12,2,9,57)
        self.submitted = []
        self.queried = []
        self.answer = ProviderResult(False)
        self.task = "original-uuid"

    def clock(self):
        return self.now

    def prepare(self, inputs, plan):
        return {"provider":"fixture", "model":"known", "prompt":"一个总请求",
                "negative_state":"not_submitted", "parameters":{"N":inputs["target"],"signature":"SHOULD_BE_REMOVED"}}

    @asynccontextmanager
    async def slot(self):
        self.now += timedelta(minutes=3)
        yield

    async def submit(self, payload):
        self.submitted.append(payload)
        return self.task

    async def query(self, task_id):
        self.queried.append(task_id)
        return self.answer


async def image_batch(db, post_id):
    b = await trace.create_batch(db, post_id, entry="admin_text", body_source="direct",
                                 inputs={"target":3,"text":"在公园拾叶"})
    await trace.fix_stage(db,b.id,"extract",{"purpose":"env_group"})
    await trace.finish_stage(db,b.id,"extract",{"plans":["近景","中景","远景"]})
    return b


async def start(store):
    async with store.begin() as db:
        p = post()
        db.add(p)
        await db.flush()
        b = await image_batch(db,p.id)
    return b


async def transfer(url, key):
    return "stored", "https://cdn.invalid/"+key


@pytest.mark.asyncio
async def test_two_batches_three_items_distinct_storage_paths_and_failure(store):
    b = await start(store)
    async with store.begin() as db:
        c = await image_batch(db,b.post_id)
    async def store_item(url, key):
        if url.endswith("/bad"):
            return "upload_failed",None
        return await transfer(url,key)
    for row in (b,c):
        v=Vendor()
        urls=["https://fixture/first","https://fixture/bad" if row is c else "https://fixture/middle","https://fixture/last"]
        v.answer=ProviderResult(True,[{"id":str(i),"url":u} for i,u in enumerate(urls)], "known", 3, "积分")
        result=await run_images(store,row.id,v,store_item,clock=v.clock)
        assert result.result["successful"] == (2 if row is c else 3)
        assert result.result["returned"] == result.result["target"] == 3
        async with store() as db:
            doc=await trace.read_batch(db,b.post_id,row.id)
            assert doc["request"]["payload"]==v.submitted[0] and "signature" not in str(v.submitted)
            assert [i["provider_id"] for i in doc["images"]]==["0","1","2"]
            expected=[f"https://cdn.invalid/lxm/posts/{b.post_id}/{row.id}/{n:02d}.webp" for n in (1,2,3)]
            if row is c:
                expected[1]=None
            assert [i["url"] for i in doc["images"]]==expected
            if row is c:
                assert doc["images"][1]["status"]=="upload_failed"
            assert doc["request"]["usage"]=={"status":"known","value":3,"unit":"积分"}


@pytest.mark.asyncio
@pytest.mark.parametrize("partial,task",[(True,"job"),(False,"job"),(False,None)])
async def test_deadline_freezes_persisted_subset_and_never_resubmits(store,partial,task):
    b=await start(store)
    v=Vendor()
    v.task=task
    if partial:
        v.answer=ProviderResult(False,[{"id":"A","url":"https://fixture/early"}])
    run=lambda: run_images(store,b.id,v,transfer,clock=v.clock)
    assert (await run()).status=="pending"
    v.now=datetime(2026,12,2,10,17)
    v.answer=ProviderResult(True,[{"id":"late","url":"https://fixture/late"}])
    outcome=(await run()).result
    assert outcome["outcome"]=="provider_unconfirmed"
    assert outcome["successful"]==int(partial) and (await run()).result==outcome
    assert len(v.submitted)==1 and v.queried==([task] if task else [])
    async with store.begin() as db:
        rec=await trace.read_batch(db,b.post_id,b.id)
        assert rec["request"]["first_submit_at"]==datetime(2026,12,2,10)
        assert rec["request"]["deadline"]==datetime(2026,12,2,10,15)
        assert rec["request"]["task_id"]==task
        with pytest.raises(trace.TraceConflict):
            await trace.add_image(db,b.id,2,status="stored",url="/late")


@pytest.mark.asyncio
async def test_confirmed_before_deadline_allows_slow_transfer_and_preserves_failed_items(store):
    b=await start(store)
    v=Vendor()
    run=lambda sink:run_images(store,b.id,v,sink,clock=v.clock)
    assert (await run(transfer)).status=="pending"
    v.now=datetime(2026,12,2,10,14)
    v.answer=ProviderResult(True,[{"url":"https://fixture/ok"},{"error":"上游拒绝"},{"url":"https://fixture/third"}])
    async def slow(url,key):
        v.now=datetime(2026,12,2,10,16)
        return await transfer(url,key)
    outcome=(await run(slow)).result
    assert (outcome["outcome"],outcome["successful"])==("partial",2)
    async with store() as db:
        doc=await trace.read_batch(db,b.post_id,b.id)
        assert doc["request"]["terminal_at"]==datetime(2026,12,2,10,14)
        assert [(x["position"],x["status"]) for x in doc["images"]]==[(1,"stored"),(2,"provider_failed"),(3,"stored")]


@pytest.mark.asyncio
async def test_request_save_failure_no_submission_or_start_time(store,monkeypatch):
    b=await start(store)
    v=Vendor()
    with monkeypatch.context() as mp:
        mp.setattr(trace,"fix_request",AsyncMock(side_effect=OperationalError("save",{},Exception())))
        out=await run_images(store,b.id,v,transfer,clock=v.clock)
    assert out.status=="save_failed" and not v.submitted
    async with store() as db:
        doc=await trace.read_batch(db,b.post_id,b.id)
        assert doc["request"] is None and doc["resume_at"]=="image_save"
    v.answer=ProviderResult(True,error="任务失败，原因由供应商提供")
    assert (await run_images(store,b.id,v,transfer,clock=v.clock)).result["provider_error"]==v.answer.error


@pytest.mark.asyncio
async def test_task_id_survives_a_transient_write_and_query_failure_at_deadline(store,monkeypatch):
    from backend.services import feed_image_generation as gen
    from datetime import timedelta
    b=await start(store)
    vendor=Vendor()
    save=gen._save_task_id
    attempts=[]
    async def transient(sessions,bid,task_id):
        attempts.append(task_id)
        if len(attempts)==1:
            raise OperationalError("write task_id",{},Exception("transient"))
        await save(sessions,bid,task_id)
    monkeypatch.setattr(gen,"_save_task_id",transient)
    async def timed_out(task_id):
        vendor.queried.append(task_id)
        vendor.now+=timedelta(minutes=15)
        raise TimeoutError
    vendor.query=timed_out
    answer=await run_images(store,b.id,vendor,transfer,clock=vendor.clock)
    assert answer.result["outcome"]=="provider_unconfirmed" and len(vendor.submitted)==1
    assert attempts==[vendor.task,vendor.task] and vendor.queried==[vendor.task]
    async with store() as db:
        doc=await trace.read_batch(db,b.post_id,b.id)
        assert doc["request"]["task_id"]==vendor.task and doc["request"]["status"]=="deadline"
