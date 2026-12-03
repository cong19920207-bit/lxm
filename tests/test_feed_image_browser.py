"""在临时 SQLite 和真实 HTTP 服务上打开生产后台页面；浏览器与所有供应商传输隔离。"""
import asyncio
import json
import os
from pathlib import Path
import socket
from unittest.mock import AsyncMock

import pytest
import uvicorn
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from backend.constants.feed_image_prompts import MODEL_KEYS, PROMPT_KEYS, PURPOSES
from backend.models.admin_config import AdminConfig
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.feed_image_trace import FeedImageStage
from backend.routers.admin import life_config_mgmt
from backend.services import admin_config_service as configs
from backend.utils import admin_auth
from tests.test_feed_image_entries import ROOT, flows, store, web
from tests.test_feed_image_pipeline import create, receiver
from tests.test_feed_image_trace import post
from tests.test_feed_image_text import capture, reply
from backend.services.feed_image_pipeline import create_post_batch
from backend.services import feed_image_trace as trace
from datetime import timedelta
from backend.services.feed_image_generation import ProviderResult
from backend.services.feed_seedream_provider import SeedreamImageProvider


@pytest.mark.asyncio
async def test_chrome_admin_image_pages(store,web,monkeypatch):
    # 浏览器运行器沿用项目已有组件；未配置该运行器时普通单元测试可独立运行。
    node_modules = os.getenv("NODE_PATH")
    if not node_modules:
        pytest.skip("需要项目 Playwright 运行器的 NODE_PATH")
    signed = "isolated-feed-image-acceptance-key-only-123456"
    monkeypatch.setenv("FEED_IMAGE_REFERENCE_PUBLIC_URL", "https://assets.example/feed/reference.png")
    monkeypatch.setattr(admin_auth,"get_admin_jwt_secret",lambda:signed)
    web.app.dependency_overrides.pop(admin_auth.get_current_admin)
    web.app.include_router(life_config_mgmt.router,prefix="/api/admin")
    web.app.mount("/admin",StaticFiles(directory="admin"))
    fake=AsyncMock();fake.get.return_value=None
    monkeypatch.setattr(configs,"get_redis",AsyncMock(return_value=fake))
    monkeypatch.setattr(configs,"async_session_maker",store)
    fixtures={}
    for purpose, typ, n in (("route","daily",1),("person_single","selfie",1),("person_group","selfie",2),
                            ("env_single","daily",1),("env_group","scenery",3)):
        b=await create(store,manual=typ,target=n)
        await web.pipeline.run(b.id)
        fixtures[purpose]={"pid":b.post_id,"bid":b.id}
    # 旧版的单图结果可以保留模型返回的对象，直接回看该历史格式。
    async with store.begin() as db:
        old_stage = await db.get(FeedImageStage, (fixtures["person_single"]["bid"], "extract"))
        old_stage.result = {**old_stage.result, "shared": {"outfit": "历史深蓝风衣", "lighting": "清晨树影"}}
    history_batch=await create(store,target=3)
    web.vendor.answer=ProviderResult(True,[{"id":"a","url":"https://fixture/a"},{"id":"b","url":"https://fixture/b"},{"id":"c","error":"error1"}])
    await web.pipeline.run(history_batch.id)
    async with store.begin() as db:
        current=await db.get(type(post()),history_batch.post_id)
        second=await trace.create_batch(db,current.id,entry=history_batch.entry,body_source=history_batch.body_source,inputs=history_batch.inputs)
        current.generation_status="generating";current.content_text="运营修改后的新正文"
    item_error = "error2，读取 https://assets.example/a.png?view=large&X-Tos-Signature=private-test-signature 失败。"
    web.vendor.answer=ProviderResult(True,[{"id":"a","error":item_error},{"id":"b","url":"https://fixture/b"},{"id":"c","url":"https://fixture/c"}],
                                     receipt={"http_status":200, "request_id":"ark-history-2"})
    with monkeypatch.context() as scoped:
        ark = SeedreamImageProvider()
        scoped.setattr(ark, "configuration", lambda: {"configured": True, "reference_url": None})
        scoped.setattr(web.vendor, "prepare", ark.prepare)
        await web.pipeline.run(second.id)
    fixtures["hist"]={"pid":current.id,"first":history_batch.id,"second":second.id}
    prepared = await create(store, manual="daily", target=1)
    with monkeypatch.context() as scoped:
        scoped.setattr(web.pipeline, "provider", None)
        await web.pipeline.run(prepared.id)
    async with store.begin() as db:
        payload = {"parameters": {"prompt": "等待提交的单图提示词", "model": "saved-model"}}
        await trace.fix_stage(db, prepared.id, "image", payload)
        await trace.fix_request(db, prepared.id, payload)
    fixtures["prepared"] = prepared.post_id
    expired=await create(store,target=1)
    web.vendor.answer=ProviderResult(False,[])
    await web.pipeline.run(expired.id)
    web.vendor.now+=timedelta(minutes=16)
    await web.pipeline.run(expired.id)
    fixtures["expired"]=expired.post_id
    for idx,(state,value) in enumerate((("known",3.5),("zero",0),("not_provided",None),("read_failed",None))):
        b=await create(store,manual="daily",target=1)
        web.vendor.answer=ProviderResult(True,[{"url":"https://fixture/one"}],state,value,"API 积分" if value is not None else None)
        await web.pipeline.run(b.id)
    async with store.begin() as db:
        unknown=post("来源未知旧帖");db.add(unknown);await db.flush()
        fixtures["unknown"]=unknown.id
        leg=post("可识别旧帖");leg.image_type="daily";db.add(leg);await db.flush()
        fixtures["legacy"]=leg.id
        p=post();await create_post_batch(db,p,entry="scheduled",body_source="generated",image_enabled=True,scene={},explicit=0)
        fixtures["zero"]=p.id
    with monkeypatch.context() as scoped:
        async with capture(scoped, lambda _request: reply("结构不符合约定")):
            for label, manual_type in (("failed", None), ("extract_failed", "daily")):
                failed=await create(store, target=3, manual=manual_type, body="核对执行中的重试按钮")
                await web.pipeline.run(failed.id)
                fixtures[label]=failed.post_id
    image_failure=await create(store, target=1, manual="selfie")
    web.vendor.answer=ProviderResult(True, [], error="供应商任务失败")
    with monkeypatch.context() as scoped:
        ark = SeedreamImageProvider()
        scoped.setattr(ark, "configuration", lambda: {"configured": True})
        scoped.setattr(web.vendor, "prepare", ark.prepare)
        await web.pipeline.run(image_failure.id)
    fixtures["images_failed"]=image_failure.post_id
    for name, extra in (("unchecked", {}), ("uploaded", {"image_urls":["https://fixture/prior"]})):
        response=await web.client.post(ROOT, json={"mode":"upload", "content_text":name, **extra},
                                       headers={"Authorization":"Bearer "+admin_auth.create_admin_token(1,"super_admin",0)})
        assert response.status_code == 200 and response.json()["code"] == 0
        fixtures[name]=response.json()["data"]["id"]
    web.values.update(feed_image_count_1_weight=0, feed_image_count_2_3_weight=0, feed_image_count_4_weight=1)
    original_prepare = web.vendor.prepare
    async def submit(payload):
        web.vendor.submitted.append(payload)
        if "test_image_type" not in payload:
            return ProviderResult(True, [{"url": "https://fixture/recovered"}])
        return payload["test_image_type"]
    async def query(task_id):
        if task_id == "selfie":
            return ProviderResult(True, [], error="验收任务失败")
        return ProviderResult(True, [{"url": "https://fixture/a"}])
    monkeypatch.setattr(web.vendor, "prepare", lambda inputs, plan: {
        **original_prepare(inputs, plan), "test_image_type": inputs["image_type"]})
    monkeypatch.setattr(web.vendor, "submit", submit)
    monkeypatch.setattr(web.vendor, "query", query)
    standard=receiver(web.seen)
    release_route = asyncio.Event()
    @web.app.post("/fixture/release-route")
    async def release_test_route():
        release_route.set()
        return {"released": True}

    async def browser_transport(request):
        payload=json.loads(request.content)
        if (payload["model"].endswith("-route") and
                json.loads(payload["messages"][1]["content"]).get("text") == "核对执行中的重试按钮"):
            await asyncio.wait_for(release_route.wait(), 20)
        if payload["messages"][0]["content"]=="延时结构失败":
            await asyncio.sleep(1.2)
            return reply("结构无效")
        return await standard(request)
    async with capture(monkeypatch,browser_transport):
        roles=["super_admin","ai_trainer","ops_admin","observer","tech_ops"]
        tokens={r:admin_auth.create_admin_token(i+1,r,0) for i,r in enumerate(roles)}
        root=Path(__file__).resolve().parents[1]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(web.app,log_level="error",lifespan="off"))
            running=asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(10):
                    while not server.started: await asyncio.sleep(0.02)
                proc=await asyncio.create_subprocess_exec("node",str(root/"tests/feed_image_admin_browser.cjs"),
                            env={**os.environ,"FEED_TEST_BASE":f"http://127.0.0.1:{port}",
                                 "FEED_TEST_ROLES":json.dumps(tokens),"FEED_TEST_DATA":json.dumps(fixtures)},
                            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
                try:
                    async with asyncio.timeout(180):
                        output,_=await proc.communicate()
                finally:
                    if proc.returncode is None:proc.kill();await proc.wait()
                assert proc.returncode==0,output.decode()
                print(output.decode())
            finally:
                server.should_exit=True
                await running
        async with store() as db:
            logs=list(await db.scalars(select(AdminOperationLog.action)))
            assert "feed_image_trial" in logs and "save_draft" in logs
            assert "publish" in logs
            assert web.body_model.await_count == 3
            for name in PURPOSES:
                row=await db.scalar(select(AdminConfig).where(AdminConfig.config_key==PROMPT_KEYS[name],AdminConfig.is_active.is_(True),AdminConfig.is_draft.is_(False)))
                assert row.config_value=="页面草稿 "+name
        # 浏览器已发布的版本也经正式调度装配进入实际 HTTP 消息。
        before=len(web.seen)
        for typ,n in ((None,1),("selfie",1),("selfie",2),("daily",1),("scenery",3)):
            b=await create(store,manual=typ,target=n)
            await web.pipeline.run(b.id)
        assert set((stage,prompt) for stage,_,prompt in web.seen[before:])=={(k,"页面草稿 "+k) for k in PURPOSES}
        for name in PURPOSES:
            assert any(s[0]==name and s[2]=="页面草稿 "+name for s in web.seen)
