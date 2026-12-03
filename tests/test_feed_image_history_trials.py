from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.constants.feed_image_prompts import MODEL_KEYS, PROMPT_KEYS, PURPOSES
from backend.models import FeedPost
from backend.models.admin_config import AdminConfig
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.feed_image_trace import FeedImageBatch, FeedImageOrigin
from backend.services import feed_image_trace as trace
from backend.services.feed_image_generation import ProviderResult
from backend.services.feed_image_pipeline import create_post_batch
from tests.test_feed_image_entries import ROOT, flows, send, store, web
from tests.test_feed_image_pipeline import create, receiver
from tests.test_feed_image_text import capture
from tests.test_feed_image_trace import post


async def history(web,pid,bid=None):
    return await web.client.get(f"{ROOT}/{pid}/image-trace",params={"batch_id":bid} if bid else {})


async def draft_pairs(store):
    async with store.begin() as db:
        for name in PURPOSES:
            for k,v in ((PROMPT_KEYS[name],"DRAFT-"+name),(MODEL_KEYS[name],"draft-M-"+name)):
                db.add(AdminConfig(config_key=k,config_value=v,is_draft=True,is_active=False,version=4))


@pytest.mark.asyncio
async def test_read_current_display_and_recorded_items_only(store,web):
    b=await create(store, target=3)
    web.vendor.answer=ProviderResult(True,[{"id":"a","url":"https://vendor/a?Signature=private"},
                                           {"id":"b","error":"failed"},{"id":"c","url":"https://vendor/c"}])
    await web.pipeline.run(b.id)
    async with store.begin() as db:
        p=await db.get(FeedPost,b.post_id)
        b2=await trace.create_batch(db,p.id,entry=b.entry,body_source=b.body_source,inputs=b.inputs)
        p.generation_status="generating"
    web.vendor.answer=ProviderResult(True,[{"id":"a","error":"failed"},{"id":"b","url":"https://vendor/b"},
                                            {"id":"c","url":"https://vendor/c"}])
    await web.pipeline.run(b2.id)
    async with store.begin() as db:
        p=await db.get(FeedPost,b.post_id)
        p.content_text="已编辑"
        b3=await trace.create_batch(db,p.id,entry=b.entry,body_source=b.body_source,inputs=b.inputs)
        t=await trace.create_batch(db,p.id,kind="trial",entry=b.entry,body_source=b.body_source,inputs={"text":"试跑"})
    calls=(len(web.seen),len(web.vendor.submitted))
    for bid,ids in ((b.id,["a","c"]),(b2.id,["b","c"])):
        resp=await history(web,p.id,bid)
        doc=resp.json()["data"]
        assert "Signature=private" not in resp.text and doc["text_changed"]
        assert doc["current"]["batch_id"]==b2.id and doc["current"]["successful"]==2
        assert doc["selected_summary"]["returned"]==3 and doc["selected_summary"]["target"]==3
        assert doc["current_text"]=="已编辑" and doc["record"]["inputs"]["text"]==b.inputs["text"]
        assert [i["provider_id"] for i in doc["record"]["images"] if i["status"]=="stored"]==ids
        assert doc["record"]["request"]["task_id"] and len(doc["record"]["stages"]["extract"]["result"]["plans"])==3
        assert doc["image_association"]=="provider_return_order"
    doc=(await history(web,p.id)).json()["data"]
    assert set(doc["formal"])=={b.id,b2.id,b3.id} and doc["trials"]==[t.id]
    assert (await history(web,p.id,t.id)).json()["data"]["record"]["kind"]=="trial"
    assert (await history(web,p.id+1,b.id)).status_code==404
    assert doc["record"]["stages"]["route"]["result"]["ties"]["subject"] is None
    assert calls==(len(web.seen),len(web.vendor.submitted))


@pytest.mark.asyncio
async def test_filters_paginated_and_absent_history(store,web):
    ids={}
    for mode, extra in (("upload",{}),("ai_generate",{}),("upload",{"image_urls":["uploaded"]})):
        data=(await send(web,mode,**extra)).json()["data"]
        ids["media" if extra else mode]=data["id"]
    async with store.begin() as db:
        zero=post(); await create_post_batch(db,zero,entry="scheduled",body_source="generated",
                                             image_enabled=True,scene={},explicit=0)
        old=post(); db.add(old); await db.flush()
        ids.update(zero=zero.id,old=old.id)
    p1=(await send(web,image_enabled=True,target_count=3)).json()["data"]["id"]
    p2=(await send(web,"ai_generate",image_enabled=True,target_count=3)).json()["data"]["id"]
    async def all_pages(**params):
        found=[]
        while True:
            data=(await web.client.get(ROOT,params={**params,"page":len(found)+1,"size":1})).json()["data"]
            if not data["list"]:break
            found.append(data["list"][0])
        assert len(found)==data["total"] and len({p["id"] for p in found})==len(found)
        return {p["id"]:p["image_summary"] for p in found}
    all_rows=await all_pages()
    assert [(all_rows[ids[k]]["reason"],all_rows[ids[k]]["record_state"]) for k in ("upload","ai_generate","zero","old","media")]==[
        ("manual_unchecked","origin_only"),("manual_unchecked","origin_only"),("auto_zero","origin_only"),("unknown","no_history"),("uploaded_media","origin_only")]
    assert all_rows[p1]["target"]==3 and all_rows[p1]["successful"]==1
    assert set(await all_pages(branch="env_group",stage="partial"))=={p1,p2}
    assert set(await all_pages(entry="admin_ai"))=={p2,ids["ai_generate"]}
    assert set(await all_pages(has_record=False))=={ids["old"]}
    assert set(await all_pages(stage="extract.success"))=={p1,p2}


@pytest.mark.asyncio
async def test_trial_five_purposes_sources_and_manual_comparison(store,web,monkeypatch):
    await draft_pairs(store)
    for entry,purpose,typ,n in (("scheduled","route","daily",2),("admin_text","person_single","selfie",1),
            ("admin_ai","person_group","selfie",3),("admin_ai","env_single","daily",1),("scheduled","env_group","scenery",2)):
        b=await create(store,entry,manual=typ,target=n)
        await web.pipeline.run(b.id)
        async with store.begin() as db:
            (await db.get(FeedPost,b.post_id)).content_text="新正文"
        counts=(len(web.vendor.submitted),web.body_model.await_count,len(web.seen))
        resp=await web.client.post(f"{ROOT}/{b.post_id}/image-trials",json={"purpose":purpose,"source_batch_id":b.id})
        tid=resp.json()["data"]["id"]
        doc=(await history(web,b.post_id,tid)).json()["data"]["record"]
        assert doc["kind"]=="trial" and doc["actor"]=="super_admin" and doc["outcome"]=="success"
        assert doc["inputs"]["text"]==b.inputs["text"] and doc["inputs"]["target"]==n and not doc["request"]
        assert (len(web.vendor.submitted),web.body_model.await_count,len(web.seen))==(counts[0],counts[1],counts[2]+1)
        assert web.seen[-1][2]=="DRAFT-"+purpose and doc["attempts"][0]["request"]["model"]=="draft-M-"+purpose
        if purpose=="route":
            assert doc["inputs"]["original_manual_route"] and doc["inputs"]["comparison"]["status"]=="skipped"
        assert (await history(web,b.post_id)).json()["data"]["current"]["batch_id"]==b.id


@pytest.mark.asyncio
async def test_trial_eligibility_and_saved_snapshots(store,web,monkeypatch):
    from backend.services import feed_image_trials as trials
    await draft_pairs(store)
    async with store.begin() as db:
        failed=await create_post_batch(db,post(),entry="admin_text",body_source="direct",image_enabled=True,scene={},explicit=3)
        await trace.close_batch(db,failed.id,"route_failed")
        zero=post(); await create_post_batch(db,zero,entry="scheduled",body_source="generated",image_enabled=True,scene={},explicit=0)
        legacy=post("第一版"); unknown=post(); uploaded=post(); video=post(); video.media_kind="video"
        db.add_all([legacy,unknown,uploaded,video]); await db.flush()
        for p,action,label in ((legacy,"create_post_ai","AI 生成"),(uploaded,"create_post_upload","手动上传")):
            db.add(AdminOperationLog(admin_username="历史",module="feed",action=action,target_description=f"{label}朋友圈 id={p.id}"))
    async def trial(pid,**body):
        return await web.client.post(f"{ROOT}/{pid}/image-trials",json=body)
    for pid,body,message in ((unknown.id,{"purpose":"route","target":1},"来源未知"),(uploaded.id,{"purpose":"route"},"不适用"),
        (video.id,{"purpose":"route"},"不适用"),(zero.id,{"purpose":"env_single"},"无配图提炼输入"),
        (legacy.id,{"purpose":"route"},"本次试跑张数"),(failed.post_id,{"purpose":"env_group"},"请指定"),
        (failed.post_id,{"purpose":"person_single","image_type":"selfie"},"不匹配")):
        r=await trial(pid,**body); assert r.status_code==422 and message in r.text
    assert (await trial(zero.id,purpose="route")).json()["code"]==0
    first=(await trial(failed.post_id,purpose="env_group",image_type="daily")).json()["data"]
    assert (await history(web,failed.post_id,first["id"])).json()["data"]["record"]["inputs"]["type_source"]=="trial_selected"
    assert (await history(web,failed.post_id)).json()["data"]["record"]["image_type"] is None
    run=trials.run_trial
    monkeypatch.setattr(trials,"run_trial",AsyncMock())
    tid=(await trial(legacy.id,purpose="route",target=2)).json()["data"]["id"]
    async with store.begin() as db:
        d=await db.scalar(select(AdminConfig).where(AdminConfig.config_key==PROMPT_KEYS["route"],AdminConfig.is_draft.is_(True)))
        d.config_value="第二版"; (await db.get(FeedPost,legacy.id)).content_text="新正文"
    await run(store,tid)
    monkeypatch.setattr(trials,"run_trial",run)
    other=(await trial(legacy.id,purpose="route",target=2)).json()["data"]["id"]
    assert tid!=other and not web.vendor.submitted
    old=(await history(web,legacy.id,tid)).json()["data"]["record"]
    new=(await history(web,legacy.id,other)).json()["data"]["record"]
    assert old["inputs"]["input_source"]=="current_text" and old["inputs"]["proof"]=="creation_log"
    assert old["inputs"]["text"]=="第一版" and old["stages"]["route"]["snapshot"]["prompt"]=="DRAFT-route"
    assert new["inputs"]["text"]=="新正文" and new["stages"]["route"]["snapshot"]["prompt"]=="第二版"


@pytest.mark.asyncio
async def test_history_keeps_original_scores_and_previous_active_versions(store,web,monkeypatch):
    import json
    from tests.test_feed_image_plan import route_body
    from tests.test_feed_image_text import reply
    normal=receiver([])
    async def transport(req):
        if json.loads(req.content)["model"]=="M-route":
            return reply(route_body((0.8149,0.8151),(0.81,0.2,0.1)))
        return await normal(req)
    b=await create(store,target=1)
    async with capture(monkeypatch,transport):
        await web.pipeline.run(b.id)
    async with store.begin() as db:
        row=await db.scalar(select(AdminConfig).where(AdminConfig.config_key==PROMPT_KEYS["route"]))
        await db.delete(row)
    data=(await history(web,b.post_id,b.id)).json()["data"]["record"]
    route=data["stages"]["route"]
    assert [r["score"] for r in route["result"]["subjects"]]==["0.8151","0.8149"]
    assert route["result"]["ties"]["subject"] is None and route["snapshot"]["prompt"]=="P-route"
    assert data["attempts"][0]["request"]["messages"][0]["content"]=="P-route"
