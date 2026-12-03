from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from backend.database import Base
from backend.models import FeedComment, FeedLike, FeedPost, User
from backend.models.feed_video import FeedPin
from backend.routers import feed as public
from backend.routers.admin import life_config_mgmt
from backend.services import admin_config_service as configs, feed_image_history, feed_service
from backend.utils import admin_auth, auth_middleware, jwt_handler
from tests.test_feed_image_entries import ROOT, flows, store, web
from tests.test_feed_image_history_trials import draft_pairs
from tests.test_feed_image_pipeline import create
from tests.test_feed_image_trace import post


@pytest.mark.asyncio
async def test_authenticated_role_matrix_and_bound_records(store,web,monkeypatch):
    monkeypatch.setattr(admin_auth,"get_admin_jwt_secret",lambda:"isolated-image-roles-test-key-1234567")
    web.app.dependency_overrides.pop(admin_auth.get_current_admin)
    web.app.include_router(life_config_mgmt.router,prefix="/api/admin")
    monkeypatch.setattr(configs,"async_session_maker",store)
    redis=AsyncMock();redis.get.return_value=None
    monkeypatch.setattr(configs,"get_redis",AsyncMock(return_value=redis))
    b=await create(store,target=1); other=await create(store,target=1)
    await web.pipeline.run(b.id)
    await draft_pairs(store)
    roles=("super_admin","ai_trainer","ops_admin","observer","tech_ops")
    tokens={r:{"Authorization":"Bearer "+admin_auth.create_admin_token(i+1,r,0)} for i,r in enumerate(roles)}
    trace_url=f"{ROOT}/{b.post_id}/image-trace"
    trial_url=f"{ROOT}/{b.post_id}/image-trials"
    params={"purpose":"route","source_batch_id":b.id}
    resp=await web.client.post(trial_url,json=params,headers=tokens["ai_trainer"])
    trial=resp.json()["data"]["id"]
    for role in roles:
        writer=role in ("super_admin","ai_trainer")
        read=role!="tech_ops"
        headers=tokens[role]
        for bid in (b.id,trial):
            r=await web.client.get(trace_url,params={"batch_id":bid},headers=headers)
            assert r.status_code==(200 if read else 403)
        cross=await web.client.get(trace_url,params={"batch_id":other.id},headers=headers)
        assert cross.status_code==(404 if read else 403)
        assert (await web.client.get(ROOT,headers=headers)).status_code==(200 if read else 403)
        if writer:
            await web.client.put("/api/admin/life-config/draft",json={"config_key":"prompt_feed_image_route",
                                  "config_value":"route-allowed"},headers=headers)
        for path,body in ((trial_url+"/preview",params),(trial_url,params),
                ("/api/admin/life-config/publish",{"config_key":"prompt_feed_image_route","config_value":"route-ok","confirm_text":"CONFIRM"}),
                (ROOT,{"mode":"upload","content_text":"角色验收"})):
            r=await web.client.post(path,json=body,headers=headers)
            assert r.status_code==(200 if writer else 403)
            if writer:assert r.json()["code"]==0
        assert (await web.client.get("/api/admin/life-config?keys=prompt_feed_image_route",headers=headers)).status_code==200
        auto_url="/api/admin/feed/config/auto-publish"
        assert (await web.client.get(auto_url,headers=headers)).status_code==(200 if read else 403)
        saved=await web.client.put(auto_url,json={"enabled":True},headers=headers)
        assert saved.status_code==(200 if writer else 403)
        if writer:
            assert saved.json()["code"]==0
        for endpoint in ("image-usage","image-provider-status"):
            r=await web.client.get("/api/admin/feed/"+endpoint,headers=headers)
            assert r.status_code==(403 if role=="ops_admin" else 200)
            if endpoint == "image-provider-status" and r.status_code == 200:
                data = r.json()["data"]
                assert isinstance(data["adapter_registered"], bool)
                assert data["target_watermark"] is False
                assert data["target_models"] == {
                    "single": "doubao-seedream-5-5-261028",
                    "group": "doubao-seedream-4-0-20260415",
                }
            if endpoint=="image-usage" and role=="tech_ops":
                body=r.json()["data"]
                assert set(body)=={"has_more","list"} and body["list"]
                assert all(set(record)=={"batch_id","date","status","value","unit"} for record in body["list"])
    assert (await web.client.post(trial_url,json={"purpose":"oops"},headers=tokens["super_admin"])).status_code==422
    assert (await web.client.get(trace_url,params={"batch_id":"invalid"},headers=tokens["observer"])).status_code==422
    for method,url in (("get",trace_url),("post",trial_url),("post",trial_url+"/preview"),
                       ("get","/api/admin/feed/image-usage"),("get","/api/admin/feed/image-provider-status")):
        assert (await web.client.request(method,url)).status_code==401


@pytest.mark.asyncio
async def test_public_field_contract_and_visibility_after_traced_generation(store,web,monkeypatch):
    web.app.include_router(public.router)
    monkeypatch.setattr(jwt_handler,"get_jwt_secret",lambda:"isolated-test-public-feed-token-secret-2026")
    redis=AsyncMock();redis.get.return_value=None
    monkeypatch.setattr(auth_middleware,"get_redis",AsyncMock(return_value=redis))
    now=datetime(2026,12,2,15);monkeypatch.setattr(feed_service,"feed_now",lambda:now)
    monkeypatch.setattr(feed_image_history,"feed_now",lambda:now)
    web.values["feed_history_visible_range"]="7d"
    tables=[User.__table__,FeedComment.__table__,FeedLike.__table__]
    async with store.kw["bind"].begin() as conn:
        await conn.run_sync(lambda c:Base.metadata.create_all(c,tables=tables))
    try:
        batch=await create(store,target=1)
        await web.pipeline.run(batch.id)
        async with store.begin() as db:
            p=await db.get(FeedPost,batch.post_id)
            db.add(User(id=23,username="公开验收",password_hash="fixture"));await db.flush()
            db.add(FeedPin(post_id=p.id,position=1))
            db.add(FeedComment(post_id=p.id,user_id=23,content="本人评论",reply_to_lxm=0))
            db.add(FeedLike(post_id=p.id,user_id=23))
            invisible=[]
            for status,vis,when in (("generating",1,now),("ready",0,now),("ready",1,now+timedelta(minutes=1)),
                                     ("ready",1,now-timedelta(days=8))):
                x=post("不可见");x.generation_status=status;x.is_visible=vis;x.scheduled_publish_time=when
                db.add(x);await db.flush();invisible.append(x.id)
        for pid, expected in [(batch.post_id,"public"), *zip(invisible,("processing","hidden","scheduled","unpublished"))]:
            detail=(await web.client.get(f"{ROOT}/{pid}/image-trace")).json()["data"]
            assert detail["publication_state"]==expected and detail["public"]==(expected=="public")
        token=jwt_handler.create_token(23); base_fields={"id","media_kind","is_pinned","content_text","hashtags","image_urls",
                                      "scheduled_publish_time","emotion","city","display_likes","display_comments"}
        for headers in ({},{"Authorization":"Bearer "+token}):
            for path in ("list","pins",f"posts/{batch.post_id}"):
                response=await web.client.get("/api/feed/"+path,headers=headers)
                assert response.status_code==200
                data=response.json()["data"]
                if path in ("list","pins"):
                    assert len(data["posts"])==1
                    data=data["posts"][0]
                assert set(data)==base_fields|({"user_liked","comments"} if headers else set())
                assert data["id"]==p.id and data["image_urls"]==p.image_urls and data["is_pinned"]
                if headers:
                    assert data["user_liked"] and data["comments"][0]["content"]=="本人评论"
                    assert set(data["comments"][0])=={"id","content","reply_to_lxm","lxm_reply","lxm_reply_at","lxm_reply_read_at"}
                for marker in ("prompt_feed_image","P-route","type_weights","negative_state","SHOULD_BE_REMOVED","provider_error"):
                    assert marker not in response.text
            for pid in invisible:
                response=await web.client.get(f"/api/feed/posts/{pid}",headers=headers)
                assert response.json()["code"]==feed_service.ERR_FEED_POST_NOT_FOUND and response.json()["data"] is None
        assert (await web.client.get("/api/feed/list",headers={"Authorization":"Bearer bad"})).status_code==401
    finally:
        async with store.kw["bind"].begin() as conn:
            await conn.run_sync(lambda c:Base.metadata.drop_all(c,tables=tables))
