"""方舟同步回执、请求次数和恢复以可观察的请求及入库图片断言。"""
import asyncio
import json
from datetime import timedelta

import httpx
import pytest

from backend.services import feed_image_trace as trace
from backend.services.feed_image_generation import run_images
from backend.services.feed_seedream_provider import SeedreamImageProvider
from tests.test_feed_image_generation import Vendor, start, transfer
from tests.test_feed_image_trace import store


REF = "https://public.example/ref.png"
ITEM_URL = "https://example.tos-cn-beijing.volces.com/1.jpeg?X-Tos-Signature=private"


def provider(handler, monkeypatch):
    monkeypatch.setenv("VOLC_ACCESS_KEY", "local-fixture")
    monkeypatch.setenv("VOLC_ENDPOINT", "https://ark.cn-beijing.volces.com/api/v3")
    monkeypatch.setenv("FEED_IMAGE_REFERENCE_PUBLIC_URL", REF)
    return SeedreamImageProvider(transport=httpx.MockTransport(handler))


def prepared(adapter, count=1, person=False):
    branch = ("person" if person else "env") + ("_single" if count == 1 else "_group")
    frames = [{"position": n, "content_zh": f"画面{n}", "description_en": f"frame {n}",
               "angle": "侧面", "shot": "中景", "composition": "三分法"} for n in range(1, count+1)]
    return adapter.prepare({"target":count, "branch":branch},
                           {"summary_zh":"两人下棋", "shared":"同一棋桌", "plans":frames})


@pytest.mark.asyncio
@pytest.mark.parametrize("count,person", [(1, False), (1, True), (2, False), (3, True), (4, False)])
async def test_native_body_receipt_and_order(monkeypatch, count, person):
    sent=[]
    def handle(req):
        j=json.loads(req.content)
        sent.append(j)
        items=[{"size":j["size"], "url":ITEM_URL}] + [{"error":{"code":"blocked"}}]*(count-1)
        model="doubao-seedream-4-0-260415" if count>1 else j["model"]
        return httpx.Response(200,headers={"x-request-id":"real-http-id"},json={
            "model":model, "data":items, "usage":{"generated_images":1,"output_tokens":54}})
    adapter=provider(handle,monkeypatch)
    payload=prepared(adapter,count,person)
    reply=await adapter.submit(payload)
    assert sent == [payload["parameters"]]
    body=sent[0]
    assert body["model"] == ("doubao-seedream-5-5-261028" if count==1 else "doubao-seedream-4-0-20260415")
    assert body["size"] == ("864x1152" if count==1 else "1728x2304")
    assert body.get("image")== (REF if person else None)
    assert body["watermark"] is False and "negative_prompt" not in body
    if count>1:
        assert body["sequential_image_generation"]=="auto" and body["sequential_image_generation_options"]=={"max_images":count}
    else:
        assert "sequential_image_generation" not in body
    assert "frame " not in body["prompt"]
    assert all(f"第 {n} 张：画面{n}" in body["prompt"] for n in range(1,count+1))
    assert reply.terminal and len(reply.items)==count and reply.items[0]["url"]==ITEM_URL
    assert all(i["error"]["code"]=="blocked" for i in reply.items[1:])
    assert (reply.usage_status,reply.usage_value,reply.usage_unit)==("known",1,"张")
    assert reply.receipt["request_id"]=="real-http-id" and reply.receipt["usage"]["output_tokens"]==54


@pytest.mark.asyncio
@pytest.mark.parametrize("usage,expected", [({}, "not_provided"), (None, "not_provided"),
    ({"generated_images":0},"zero"), ({"generated_images":"1"},"read_failed")])
async def test_usage_is_never_derived_from_item_count(monkeypatch, usage, expected):
    adapter=provider(lambda req:httpx.Response(200,json={"model":"doubao-seedream-5-5-261028",
                              "data":[{"url":ITEM_URL}], "usage":usage}),monkeypatch)
    result=await adapter.submit(prepared(adapter))
    assert result.usage_status==expected
    assert result.usage_value==(0 if expected=="zero" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("code,body,terminal", [
    (400, {"error":{"code":"InvalidParameter","message":"invalid size"}}, True),
    (504, {"error":{"message":"gateway timeout"}}, False),
    (200, {"model":"unexpected","data":[{"url":ITEM_URL}]}, True),
    (200, {"model":"doubao-seedream-5-5-261028"}, False),
])
async def test_failed_or_ambiguous_receipt_has_no_download(monkeypatch, code, body, terminal):
    adapter=provider(lambda req:httpx.Response(code,json=body,headers={"x-request-id":"ark-id"}),monkeypatch)
    reply=await adapter.submit(prepared(adapter))
    assert reply.terminal==terminal and reply.error and reply.items==[]
    assert reply.receipt["request_id"]=="ark-id"


@pytest.mark.asyncio
async def test_unusable_and_extra_returned_items_keep_positions(monkeypatch):
    adapter=provider(lambda req:httpx.Response(200,json={"model":"doubao-seedream-4-0-260415",
        "data":[{"url":"https://unrelated.example/file"}, {"url":ITEM_URL}, {"url":ITEM_URL}]}),monkeypatch)
    reply=await adapter.submit(prepared(adapter,2))
    assert "error" in reply.items[0] and reply.items[1]["url"]==ITEM_URL
    assert len(reply.items)==3 and "超过" in reply.items[2]["error"] and "url" not in reply.items[2]


@pytest.mark.asyncio
async def test_interrupted_sync_call_keeps_deadline_and_never_resubmits(store,monkeypatch):
    v=Vendor()
    b=await start(store)
    calls=[]
    def interrupt(req):
        calls.append(req.url)
        raise asyncio.CancelledError
    adapter=provider(interrupt,monkeypatch)
    body=prepared(adapter,3)
    monkeypatch.setattr(adapter,"prepare",lambda inputs,plan,**kwargs:body)
    with pytest.raises(asyncio.CancelledError):
        await run_images(store,b.id,adapter,transfer,clock=v.clock)
    assert (await run_images(store,b.id,adapter,transfer,clock=v.clock)).status=="pending"
    v.now+=timedelta(minutes=15)
    result=await run_images(store,b.id,None,transfer,clock=v.clock)
    assert result.result["outcome"]=="provider_unconfirmed" and result.result["successful"]==0
    async with store() as db:
        saved=await trace.read_batch(db,b.post_id,b.id)
        assert len(calls)==1 and saved["request"]["task_id"] is None
        assert saved["request"]["deadline"]-saved["request"]["first_submit_at"]==timedelta(minutes=15)


@pytest.mark.asyncio
async def test_interrupted_transfer_reuses_receipt_and_prior_image(store,monkeypatch):
    calls=[]
    def receive(req):
        calls.append(req.url)
        return httpx.Response(200,headers={"x-tt-logid":"req-345"},json={
            "model":"doubao-seedream-4-0-20260415","data":[{"url":ITEM_URL},{"url":ITEM_URL},{"error":"policy"}],
            "usage":{"generated_images":2,"output_tokens":22}})
    b=await start(store)
    adapter=provider(receive,monkeypatch)
    body=prepared(adapter,3)
    monkeypatch.setattr(adapter,"prepare",lambda inputs,plan,**kwargs:body)
    keys=[]
    async def interrupted(url,key):
        keys.append(key)
        if len(keys)==2:
            raise asyncio.CancelledError
        return await transfer(url,key)
    with pytest.raises(asyncio.CancelledError):
        await run_images(store,b.id,adapter,interrupted)
    outcome=await run_images(store,b.id,None,interrupted)
    assert outcome.result["outcome"]=="partial" and outcome.result["successful"]==2
    assert len(calls)==1 and [k.split("/")[-1] for k in keys]==["01.webp","02.webp","02.webp"]
    async with store() as db:
        record=await trace.read_batch(db,b.post_id,b.id)
        assert [i["status"] for i in record["images"]]==["stored","stored","provider_failed"]
        assert record["request"]["task_id"] is None and "Signature" not in str(record)
        assert record["stages"]["image"]["result"]["provider_receipt"]["request_id"]=="req-345"
