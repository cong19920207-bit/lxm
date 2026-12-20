from datetime import datetime, timedelta
from unittest.mock import AsyncMock
import json

import pytest
from sqlalchemy import select

from backend.models import VoiceAudit, VoiceGrant, ChatVoiceMessage
from backend.models.admin_user import AdminUser
from backend.services import chat_voice_access as access
from backend.services.chat_voice_storage import revoke
from tests.chat_voice_admin_support import admin_app
from tests.chat_ops_support import seed,AID
from tests.test_chat_voice_decision import mysql

P="/api/admin/chat-voice/access"
BODY=dict(environment="test",user=1,message=2,reason="用户反馈核查")
GRANT=dict(environment="test",admin_id=1,reason="授权范围调整",action="grant")
def auth(name="super_admin"):
    return {"Authorization":"Bearer "+name}


async def grant(client,action="grant",**kw):
    return await client.post(P,headers=auth("peer"),json={**GRANT,"action":action,**kw})


async def issue(client,**kw):
    r=await client.post(P+"/issue",headers=auth(),json={**BODY,**kw})
    assert r.status_code==200,r.text
    return r.json()["data"]["ticket"]


async def read(client,ticket,mid=2,actor="super_admin"):
    return await client.get(P+"/read/1/"+str(mid),headers={**auth(actor),"Range":"bytes=0-2","X-Chat-Admin-Ticket":ticket})


@pytest.mark.asyncio
@pytest.mark.parametrize("database",[False,pytest.param(True,marks=mysql)])
async def test_access_scope_and_audit(monkeypatch,database):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    monkeypatch.setattr(access.VoiceStorage,"configured",lambda env:access.VoiceStorage(None,env))
    monkeypatch.setattr(access.VoiceStorage,"read",lambda self,r,part:b"pcm")
    async with admin_app(mysql=database) as (c,maker):
        await seed(maker)
        for role in ["tech_ops","ops_admin","observer","ai_trainer","super_admin"]:
            assert (await c.get(P,headers=auth(role))).status_code==(200 if role=="super_admin" else 403)
            assert (await c.post(P+"/issue",headers=auth(role),json=BODY)).status_code==403
            assert (await c.post(P,headers=auth(role),json=GRANT)).status_code==403
            assert (await read(c,"bogus",actor=role)).status_code==403
        assert (await grant(c)).status_code==200
        assert (await grant(c,admin_id=3)).status_code==403
        assert (await c.post(P,headers=auth(),json={**GRANT,"admin_id":3})).status_code==200
        for data in ([],{**BODY,"reason":""},{**BODY,"reason":"专用原文"},{**BODY,"environment":"production"},
                     {**BODY,"user":2},{**BODY,"message":3},{**BODY,"message":[1,2]}):
            assert (await c.post(P+"/issue",json=data,headers=auth())).status_code==403
        for mid in (1,2):
            t=await issue(c,message=mid)
            response=await read(c,t,mid)
            assert response.status_code==206 and response.content==b"pcm"
            assert "no-store" in response.headers["cache-control"]
            assert (await read(c,t,3-mid)).status_code==403
            assert (await read(c,t,mid,"peer")).status_code==403
        async with maker.begin() as db:
            event=await db.scalar(select(VoiceAudit).where(VoiceAudit.ticket_digest==access.digest(t)))
            event.expires_at=datetime.utcnow()-timedelta(seconds=1)
            m=await db.get(ChatVoiceMessage,AID)
            assert not m.heard_at and not m.transcript_viewed_at
        assert (await read(c,t)).status_code==403
        t=await issue(c)
        for field,off,on in [("is_locked",True,False),("role","tech_ops","super_admin"),("is_active",False,True)]:
            async with maker.begin() as db:
                setattr(await db.get(AdminUser,1),field,off)
            assert (await read(c,t)).status_code==403
            async with maker.begin() as db:
                setattr(await db.get(AdminUser,1),field,on)
        assert (await grant(c,"revoke")).status_code==200
        assert (await c.post(P,headers=auth(),json=GRANT)).status_code==403
        await grant(c)
        assert (await read(c,t)).status_code==403
        latest=await issue(c)
        async with maker.begin() as db:
            await revoke(db,1,AID)
        assert (await read(c,latest)).status_code==403
        audit=(await c.get(P,headers=auth("peer"))).json()["data"]["events"]
        assert {"granted","revoked","denied","issued","read","read_failed"}<={r["result"] for r in audit}
        assert not any(x in str(audit) for x in (t,latest,"专用原文",AID,"object_key","ticket_digest"))
        assert (await c.get(P+"/export",headers=auth())).status_code==404


@pytest.mark.asyncio
async def test_audit_failure_and_single_operator(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (c,maker):
        await seed(maker)
        async with maker.begin() as db:
            (await db.get(AdminUser,3)).is_locked=True
        async with maker() as db:
            with pytest.raises(ValueError):
                await access.preset(db)
            monkeypatch.setenv("CHAT_VOICE_ADMIN_BOOTSTRAP",json.dumps({k:v for k,v in GRANT.items() if k!="action"}))
            await access.preset(db)
        t=await issue(c)
        with monkeypatch.context() as m:
            m.setattr(access,"audit",AsyncMock(side_effect=RuntimeError()))
            assert (await c.post(P+"/issue",headers=auth(),json=BODY)).status_code==503
            r=await c.post(P,headers=auth(),json={**GRANT,"action":"revoke"})
            assert r.json()["data"]["audit_pending"]
            assert (await read(c,t)).status_code==503
        assert (await read(c,t)).status_code==403
        async with maker() as db:
            await access.repair(db)
            assert not (await db.get(VoiceGrant,("test",1))).pending_audit
            with pytest.raises(ValueError):
                await access.preset(db)
        events=(await c.get(P+"?action=revoke",headers=auth())).json()["data"]["events"]
        assert len(events)==1 and events[0]["result"]=="revoked"
