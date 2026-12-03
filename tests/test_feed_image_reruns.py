import asyncio
import json
import multiprocessing
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin, FeedImageRequest
from backend.models.feed_post import FeedPost
from backend.services import feed_image_history, feed_image_reruns as reruns, feed_image_trace as trace
from backend.services.feed_image_generation import ProviderResult
from backend.services.feed_service import visible_post_condition
from tests.test_feed_image_entries import web
from tests.test_feed_image_pipeline import create, flows, store


async def failed_source(store, web):
    row = await create(store, target=1)
    web.vendor.answer = ProviderResult(True, error="明确拒绝", receipt={"request_id": "source"})
    assert (await web.pipeline.run(row.id)).result["outcome"] == "images_failed"
    return row


async def accept(store, source, kind="retry", *, request_id=None, payload=None):
    async with store.begin() as db:
        return await reruns.accept(db, source.post_id, source.id, kind, "trainer", request_id or uuid4(), payload)


@pytest.mark.asyncio
async def test_retry_preserves_visible_post_and_submits_the_frozen_payload_once(store, web, monkeypatch):
    prepare = AsyncMock(return_value={"provider": "fixture", "target": 1, "parameters": {
        "model": "original-model", "prompt": "原提示词逐字保留。\nThe same historical scene.", "watermark": False}})
    monkeypatch.setattr(web.vendor, "prepare_for_batch", prepare, raising=False)
    source = await failed_source(store, web)
    text_calls = len(web.seen)
    when = datetime(2026, 12, 2, 12)
    async with store.begin() as db:
        post = await db.get(FeedPost, source.post_id)
        post.actual_publish_time = when - timedelta(hours=2)
        await db.flush()
        await db.refresh(post)
        timestamps = (post.scheduled_publish_time, post.actual_publish_time, post.created_at, post.updated_at)
        old = await trace.read_batch(db, post.id, source.id)
        version = post.post_version
    key = uuid4()
    first, duplicate = await asyncio.gather(
        accept(store, source, request_id=key), accept(store, source, request_id=key))
    assert first.id == duplicate.id and {first.image_run_created, duplicate.image_run_created} == {False, True}
    with pytest.raises(reruns.RunConflict):
        await accept(store, source)
    web.vendor.answer = ProviderResult(False)
    for phase in ("accepted", "pending", "closed"):
        if phase == "pending":
            assert (await web.pipeline.run(first.id)).status == "pending"
        elif phase == "closed":
            web.vendor.answer = ProviderResult(True, [{"url": "https://fixture/new"}], "known", 1, "张")
            await web.pipeline.recover()
            await web.pipeline.recover()
        async with store() as db:
            visible = await db.scalar(select(FeedPost).where(FeedPost.id == post.id,
                                                               await visible_post_condition(when)))
            assert visible is not None and visible.generation_status == "ready"
            assert (visible.scheduled_publish_time, visible.actual_publish_time,
                    visible.created_at, visible.updated_at) == timestamps
            assert bool(visible.image_urls) == (phase == "closed")
            assert visible.post_version == version + (phase == "closed")
    async with store() as db:
        current = await feed_image_history.detail(db, post.id)
        assert current["record"]["id"] == first.id and current["record"]["kind"] == "formal"
        assert current["formal_totals"] == {"manual_retries": 1, "failed_batches": 1}
        assert not current["can_retry_image"] and current["record"]["source_batch_id"] == source.id
        assert current["selected_summary"]["stages"] == {"route":"skipped","extract":"skipped","image":"complete"}
        assert current["record"]["request"]["usage"]["value"] == 1
        assert await trace.read_batch(db, post.id, source.id) == old
    assert prepare.await_count == 1 and len(web.seen) == text_calls
    assert web.vendor.submitted == [old["request"]["payload"]] * 2
    assert not (await accept(store, source, request_id=key)).image_run_created


@pytest.mark.asyncio
async def test_only_new_failed_formal_batch_is_retryable_and_parallel_distinct_keys_conflict(store, web):
    source = await failed_source(store, web)
    attempts = await asyncio.gather(accept(store, source), accept(store, source), return_exceptions=True)
    row, = [result for result in attempts if isinstance(result, FeedImageBatch)]
    assert sum(isinstance(result, reruns.RunConflict) for result in attempts) == 1
    await web.pipeline.recover()
    async with store() as db:
        current = await feed_image_history.detail(db, source.post_id)
        previous = await feed_image_history.detail(db, source.post_id, source.id)
        assert current["formal_totals"] == previous["formal_totals"] == {"manual_retries": 1, "failed_batches": 2}
        assert current["can_retry_image"] and current["record"]["id"] == row.id
        assert current["record"]["outcome"] == "images_failed"
        assert not previous["can_retry_image"]
    second = await accept(store, row)
    assert second.id != row.id and second.source_batch_id == row.id
    async with store() as db:
        pending = await feed_image_history.detail(db, source.post_id)
        assert pending["formal_totals"] == {"manual_retries": 2, "failed_batches": 2}
        reused = pending["reused_text"]
        assert reused["batch_id"] == source.id
        assert set(pending["record"]["stages"]) == {"image"}
        assert set(reused["stages"]) == {"route", "extract"}
        for key, stage in reused["stages"].items():
            original = previous["record"]["stages"][key]
            assert stage["result"] == original["result"] and stage["status"] == original["status"]
            assert stage["model"] == original["snapshot"]["model"]
        assert previous["reused_text"] is None


@pytest.mark.asyncio
async def test_retry_with_invalid_ancestry_never_borrows_another_posts_stages(store, web):
    source = await failed_source(store, web)
    other = await failed_source(store, web)
    retry = await accept(store, source)
    for bad_source in (other.id, retry.id):
        async with store.begin() as db:
            row = await db.get(FeedImageBatch, retry.id)
            row.source_batch_id = bad_source
        async with store() as db:
            view = await feed_image_history.detail(db, source.post_id, retry.id)
            assert view["reused_text"] is None
            assert view["record"]["id"] == retry.id


@pytest.mark.asyncio
@pytest.mark.parametrize("edit_during_run", [True, False])
async def test_pipeline_retry_recovers_after_accept_and_rechecks_post_before_attaching(store, web, edit_during_run):
    from backend.services import feed_image_request_prompt

    source = await create(store, manual="daily", target=1)
    web.vendor.answer = ProviderResult(True, error="注入图片失败")
    await web.pipeline.run(source.id)
    key = uuid4()
    full = await accept(store, source, "pipeline_retry", request_id=key)
    assert (await accept(store, source, "pipeline_retry", request_id=key)).id == full.id
    with pytest.raises(reruns.RunConflict):
        await accept(store, source)
    async with store() as db:
        with pytest.raises(ValueError, match="缺少已保存的成功提炼"):
            await feed_image_request_prompt.preview(db, source.post_id, full.id)
        pending = await feed_image_history.detail(db, source.post_id)
        assert pending["record"]["stages"] == {} and pending["record"]["request"] is None
        assert not pending["can_retry_pipeline"] and pending["generation_status"] == "ready"
        post = await db.get(FeedPost, source.post_id)
        publish_time = post.scheduled_publish_time
    web.vendor.answer = ProviderResult(False)
    await web.pipeline.recover()
    if edit_during_run:
        async with store.begin() as db:
            (await db.get(FeedPost, source.post_id)).content_text = "新的正文"
    web.vendor.answer = ProviderResult(True, [{"url": "https://fixture/fresh"}])
    await web.pipeline.recover()
    await web.pipeline.run(full.id)
    async with store() as db:
        current = await feed_image_history.detail(db, source.post_id)
        record = current["record"]
        assert record["id"] == full.id and record["stages"]["route"]["status"] == "skipped"
        assert record["stages"]["extract"]["status"] == "success" and len(record["images"]) == 1
        assert record["outcome"] == ("source_changed" if edit_during_run else "complete")
        post = await db.get(FeedPost, source.post_id)
        assert post.scheduled_publish_time == publish_time and post.generation_status == "ready"
        assert (post.image_urls or []) == ([] if edit_during_run else [record["images"][0]["url"]])
    assert [stage for stage, _, _ in web.seen] == ["env_single", "env_single"]
    assert len(web.vendor.submitted) == 2


@pytest.mark.asyncio
async def test_independent_debug_and_recovery_preserve_post_original_and_usage(store, web):
    source = await failed_source(store, web)
    async with store() as db:
        post = await db.get(FeedPost, source.post_id)
        before = trace.fields(post, *FeedPost.__table__.columns.keys())
        original = await trace.read_batch(db, post.id, source.id)
    payload = deepcopy(original["request"]["payload"])
    payload["parameters"]["prompt"] = "调试中编辑的最终画面"
    key = uuid4()
    debug = await accept(store, source, "debug", request_id=key, payload=payload)
    text_calls = len(web.seen)
    web.vendor.answer = ProviderResult(True, [{"url": "https://fixture/debug"}], "known", 1, "张")
    await web.pipeline.recover()
    await web.pipeline.run(debug.id)
    assert not (await accept(store, source, "debug", request_id=key, payload=payload)).image_run_created
    assert len(web.seen) == text_calls and web.vendor.submitted == [original["request"]["payload"], payload]
    async with store() as db:
        post = await db.get(FeedPost, source.post_id)
        assert trace.fields(post, *FeedPost.__table__.columns.keys()) == before
        doc = await feed_image_history.detail(db, post.id, debug.id)
        assert doc["formal_totals"] == {"manual_retries": 0, "failed_batches": 1}
        assert doc["formal"] == [source.id] and doc["image_debugs"] == [debug.id] and not doc["trials"]
        assert doc["current"]["batch_id"] == source.id and doc["selected_summary"]["batch_id"] == debug.id
        assert doc["record"]["request"]["usage"] == {"status":"known","value":1,"unit":"张"}
        assert doc["record"]["images"][0]["url"].endswith(f"/{debug.id}/01.webp")
        assert doc["record"]["inputs"]["image_run"] == "debug" and set(doc["record"]["stages"]) == {"image"}
        assert await trace.read_batch(db, post.id, source.id) == original


@pytest.mark.asyncio
async def test_late_retry_does_not_overwrite_independent_media_edits(store, web):
    source = await failed_source(store, web)
    retry = await accept(store, source)
    web.vendor.answer = ProviderResult(False)
    assert (await web.pipeline.run(retry.id)).status == "pending"
    async with store.begin() as db:
        post = await db.get(FeedPost, source.post_id)
        post.image_urls = ["operator-edited.webp"]
        (await db.get(FeedImageOrigin, post.id)).displayed_batch_id = None
    web.vendor.answer = ProviderResult(True, [{"url":"https://fixture/late"}])
    await web.pipeline.recover()
    async with store() as db:
        doc = await trace.read_batch(db, source.post_id, retry.id)
        assert doc["outcome"] == "source_changed" and doc["stages"]["image"]["result"]["successful"] == 1
        assert (await db.get(FeedPost, source.post_id)).image_urls == ["operator-edited.webp"]
        assert (await db.get(FeedImageOrigin, source.post_id)).displayed_batch_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["no_prompt", "unsubmitted", "unconfirmed", "partial", "stored", "running"])
async def test_retry_requires_confirmed_failure_saved_prompt_and_no_usable_image(store, web, invalid):
    source = await failed_source(store, web)
    async with store.begin() as db:
        request = await db.get(FeedImageRequest, source.id)
        if invalid == "no_prompt":
            request.payload = {"parameters":{"prompt":"  "}}
        elif invalid == "unsubmitted":
            request.first_submit_at = None
        elif invalid == "unconfirmed":
            request.terminal_at = None
        elif invalid == "partial":
            (await db.get(FeedImageBatch, source.id)).outcome = "partial"
        elif invalid == "stored":
            from backend.models.feed_image_trace import FeedImageItem
            db.add(FeedImageItem(batch_id=source.id,position=1,status="stored",url="kept.webp",detail={}))
        else:
            await trace.create_batch(db, source.post_id, entry=source.entry, body_source=source.body_source,
                                     inputs=source.inputs)
    with pytest.raises(ValueError):
        await accept(store, source)
    async with store() as db:
        details = await feed_image_history.detail(db, source.post_id)
        assert details["image_retry_reason"] and not details["can_retry_image"]
        assert len(details["formal"]) == (2 if invalid == "running" else 1)
    assert len(web.vendor.submitted) == 1


@pytest.mark.asyncio
async def test_frozen_debug_waits_for_ark_connection_and_recovers_without_new_prompt(store, web, monkeypatch):
    import httpx
    from backend.services import feed_seedream_provider as ark

    source = await failed_source(store, web)
    payload = {"provider":"volcengine_ark", "endpoint":ark.ARK_ENDPOINT + "/images/generations", "target":1,
               "parameters":{"model":"original-model","prompt":"冻结时的提示词"}}
    seen = []
    def receive(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model":"original-model","data":[]})
    adapter = ark.SeedreamImageProvider(transport=httpx.MockTransport(receive))
    monkeypatch.setattr(adapter, "prepare", Mock(side_effect=AssertionError("已冻结请求不能重建")))
    monkeypatch.setattr(web.pipeline, "provider", adapter)
    monkeypatch.setattr(ark, "get_volc_endpoint", lambda: ark.ARK_ENDPOINT)
    debug = await accept(store, source, "debug", payload=payload)
    for key, endpoint in (("", ark.ARK_ENDPOINT), ("fixture", "https://unused.invalid/v3")):
        monkeypatch.setattr(ark, "get_volc_api_key", lambda: key)
        monkeypatch.setattr(ark, "get_volc_endpoint", lambda: endpoint)
        assert (await web.pipeline.run(debug.id)).status == "awaiting_provider"
        async with store() as db:
            doc = await trace.read_batch(db, source.post_id, debug.id)
            assert doc["resume_at"] == "awaiting_provider" and doc["request"]["first_submit_at"] is None
            assert doc["request"]["status"] == "prepared" and doc["request"]["deadline"] is None and not seen
    monkeypatch.setattr(ark, "get_volc_endpoint", lambda: ark.ARK_ENDPOINT)
    await web.pipeline.recover()
    assert seen == [payload["parameters"]]


def _mysql_worker(url, bid, report):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from backend.services.feed_image_pipeline import FeedImagePipeline
    from tests.test_feed_image_generation import Vendor, transfer

    async def run():
        engine = create_async_engine(url)
        try:
            provider = Vendor()
            provider.answer = ProviderResult(True, [{"url": "https://fixture/recovered"}])
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            pipeline = FeedImagePipeline(sessions, provider, transfer, provider.clock)
            result = await pipeline.run(bid)
            return result.status, provider.submitted, provider.queried
        finally:
            await engine.dispose()

    try:
        report.send(asyncio.run(run()))
    finally:
        report.close()


@pytest.mark.asyncio
async def test_mysql_second_process_resumes_retry_without_another_submission(store, web, monkeypatch):
    engine = store.kw["bind"]
    if engine.dialect.name != "mysql":
        pytest.skip("跨进程工作锁使用独立 MySQL")
    source = await failed_source(store, web)
    retry = await accept(store, source)
    submitted, release = asyncio.Event(), asyncio.Event()
    submit = web.vendor.submit

    async def delayed_submit(payload):
        submitted.set()
        await release.wait()
        return await submit(payload)

    async def other_process():
        ctx = multiprocessing.get_context("spawn")
        rx, tx = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_mysql_worker,
                              args=(engine.url.render_as_string(hide_password=False), retry.id, tx))
        process.start()
        tx.close()
        try:
            await asyncio.to_thread(process.join, 20)
            assert process.exitcode == 0
            return rx.recv()
        finally:
            if process.is_alive():
                process.terminate()
                await asyncio.to_thread(process.join)
            rx.close()
            process.close()

    monkeypatch.setattr(web.vendor, "submit", delayed_submit)
    web.vendor.answer = ProviderResult(False)
    initial = asyncio.create_task(web.pipeline.run(retry.id))
    try:
        await asyncio.wait_for(submitted.wait(), 5)
        assert await other_process() == ("running", [], [])
    finally:
        release.set()
        first = await initial
    assert first.status == "pending"
    assert await other_process() == ("closed", [], [web.vendor.task])
    async with store() as db:
        doc = await trace.read_batch(db, source.post_id, retry.id)
        assert doc["outcome"] == "complete" and doc["request"]["task_id"] == web.vendor.task
        assert (await db.get(FeedPost, source.post_id)).image_urls == [doc["images"][0]["url"]]
