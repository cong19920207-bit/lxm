import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from backend.models.admin_operation_log import AdminOperationLog
from backend.models.feed_post import FeedPost
from tests.test_feed_image_entries import ROOT, flows, store, web
from tests.test_feed_image_pipeline import create
from tests.test_feed_seedream_provider import ITEM_URL, provider


@pytest.mark.asyncio
async def test_image_actions_preserve_post_and_only_send_explicit_requests(store, web, monkeypatch):
    submitted = []
    def respond(request):
        body = json.loads(request.content)
        submitted.append(body)
        if len(submitted) == 1:
            return httpx.Response(400, json={"error": {"message": "输入文本审核失败"}})
        return httpx.Response(200, json={"model": body["model"], "data": [{"url": ITEM_URL}]})
    web.pipeline.provider = provider(respond, monkeypatch)
    batch = await create(store, manual="selfie", target=1)
    await web.pipeline.run(batch.id)
    original = submitted[0]
    texts = list(web.seen)
    base = f"{ROOT}/{batch.post_id}"
    source = {"source_batch_id": batch.id}
    async with store() as db:
        initial = await db.get(FeedPost, batch.post_id)
        post_fields = (initial.content_text, initial.scheduled_publish_time, initial.is_visible)

    template = {**source, "template_source": "active"}
    preview = await web.client.post(base + "/image-request/preview", json=template)
    assert preview.status_code == 200
    assert preview.json()["data"]["payload"]["parameters"] == original
    assert len(submitted) == 1
    debug = {**template, "request_id": str(uuid4()), "expected_prompt": original["prompt"],
             "expected_request_hash": preview.json()["data"]["request_hash"], "prompt": "独立测试画面"}
    retry = {**source, "request_id": str(uuid4())}
    for role in ("observer", "ops_admin", "tech_ops"):
        for action, data in (("/image-retry", retry), ("/image-pipeline-retry", retry), ("/image-request/debug", debug),
                             ("/image-request/preview", template)):
            assert (await web.client.post(base+action, json=data, headers={"x-role":role})).status_code == 403
    assert (await web.client.post(base+"/image-request/debug", json={**debug,"expected_prompt":"过期预览"})).status_code == 409
    assert (await web.client.post(base+"/image-retry", json={**retry,"prompt":"改写旧请求"})).status_code == 422
    assert len(submitted) == 1

    response = await web.client.post(base+"/image-request/debug", json=debug)
    assert response.status_code == 200, response.text
    debug_id = response.json()["data"]["id"]
    assert submitted[-1] == {**original, "prompt":"独立测试画面"}
    assert (await web.client.post(base+"/image-request/debug", json=debug)).json()["data"]["id"] == debug_id
    assert (await web.client.post(base+"/image-request/debug", json={**debug,"prompt":"其他画面"})).status_code == 409
    assert len(submitted) == 2
    current = (await web.client.get(base+"/image-trace")).json()["data"]
    assert current["current"]["batch_id"] == batch.id and current["image_debugs"] == [debug_id]
    trial = (await web.client.get(base+"/image-trace", params={"batch_id":debug_id})).json()["data"]["record"]
    assert trial["kind"] == "image_debug" and trial["images"][0]["url"]
    assert trial["inputs"]["template_source"] == "active" and trial["inputs"]["prompt_edited"]
    assert trial["inputs"]["template_version"] == preview.json()["data"]["template_version"]
    async with store() as db:
        assert not (await db.get(FeedPost, batch.post_id)).image_urls

    response = await web.client.post(base+"/image-retry", json=retry)
    assert response.status_code == 200, response.text
    rerun = response.json()["data"]["id"]
    assert rerun not in (debug_id, batch.id)
    assert (await web.client.post(base+"/image-retry", json=retry)).json()["data"]["id"] == rerun
    assert (await web.client.post(base+"/image-retry", json={**retry,"request_id":str(uuid4())})).status_code == 409
    assert submitted == [original, {**original, "prompt":"独立测试画面"}, original]
    assert web.seen == texts and not web.body_model.await_count
    current = (await web.client.get(base+"/image-trace")).json()["data"]
    assert current["current"]["batch_id"] == rerun and current["current"]["successful"] == 1
    old = (await web.client.get(base+"/image-trace", params={"batch_id":batch.id})).json()["data"]["record"]
    assert old["outcome"] == "images_failed" and old["request"]["payload"]["parameters"] == original
    async with store() as db:
        saved = await db.get(FeedPost, batch.post_id)
        assert len(saved.image_urls) == 1
        assert (saved.content_text, saved.scheduled_publish_time, saved.is_visible) == post_fields
        actions = list(await db.scalars(select(AdminOperationLog.action)))
        assert actions.count("feed_image_retry") == actions.count("feed_image_debug") == 1


@pytest.mark.asyncio
async def test_full_retry_builds_new_stages_and_image_only_uses_their_request(store, web, monkeypatch):
    submitted = []
    def respond(request):
        submitted.append(json.loads(request.content))
        if len(submitted) < 3:
            return httpx.Response(400, json={"error": {"message": "测试失败"}})
        return httpx.Response(200, json={"model": submitted[-1]["model"], "data": [{"url": ITEM_URL}]})
    web.pipeline.provider = provider(respond, monkeypatch)
    first = await create(store, target=1)
    await web.pipeline.run(first.id)
    base = f"{ROOT}/{first.post_id}"
    async def detail(batch_id=None):
        response = await web.client.get(base + "/image-trace", params={"batch_id": batch_id} if batch_id else {})
        return response.json()["data"]
    async with store.begin() as db:
        post = await db.get(FeedPost, first.post_id)
        post.content_text = "今天去公园试了新发型"
        times = (post.actual_publish_time, post.scheduled_publish_time)
    old = (await detail())["record"]
    assert old["branch"] == "env_single" and old["outcome"] == "images_failed"
    args = {"source_batch_id": first.id, "request_id": str(uuid4())}
    retry = await web.client.post(base + "/image-pipeline-retry", json=args)
    assert retry.status_code == 200, retry.text
    full_id = retry.json()["data"]["id"]
    assert full_id != first.id
    full = await detail()
    assert full["record"]["source_batch_id"] == first.id and full["record"]["id"] == full_id
    assert full["record"]["branch"] == "person_single" and full["reused_text"] is None
    assert full["record"]["inputs"]["text"] == "今天去公园试了新发型"
    assert set(full["record"]["stages"]) == {"route", "extract", "image"}
    assert [stage for stage, _, _ in web.seen] == ["route", "env_single", "route", "person_single"]
    assert full["formal_totals"] == {"manual_retries": 1, "failed_batches": 2}
    assert len(submitted) == 2 and submitted[0]["prompt"] != submitted[1]["prompt"]
    assert "新发型" in submitted[1]["prompt"]
    assert (await web.client.post(base + "/image-pipeline-retry", json=args)).json()["data"]["id"] == full_id
    assert (await web.client.post(base + "/image-retry", json=args)).status_code == 409
    assert not (await detail(first.id))["can_retry_pipeline"]
    image = await web.client.post(base + "/image-retry", json={"source_batch_id": full_id, "request_id": str(uuid4())})
    assert image.status_code == 200, image.text
    last = await detail()
    assert last["reused_text"]["batch_id"] == full_id and last["reused_text"]["pipeline_retry"]
    assert last["reused_text"]["stages"]["extract"]["result"] == full["record"]["stages"]["extract"]["result"]
    assert set(last["record"]["stages"]) == {"image"} and last["record"]["outcome"] == "complete"
    assert last["formal_totals"] == {"manual_retries": 2, "failed_batches": 2}
    assert submitted[2] == submitted[1] and len(web.seen) == 4 and not web.body_model.await_count
    assert (await detail(first.id))["record"] == old
    async with store() as db:
        post = await db.get(FeedPost, first.post_id)
        assert post.content_text == "今天去公园试了新发型" and len(post.image_urls) == 1
        assert (post.actual_publish_time, post.scheduled_publish_time) == times
        logs = list(await db.scalars(select(AdminOperationLog.action)))
        assert logs.count("feed_pipeline_retry") == 1
        assert all(len(action) <= AdminOperationLog.__table__.c.action.type.length for action in logs)
