"""按 PRD 算例独立核对各分母、首次/最终、可见性及脱敏异常。"""
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from backend.models import ConversationLog, ChatGroupAttempt, ChatVoiceMessage, VoiceAlert
from backend.services import chat_voice_stats as stats, chat_voice_alerts as alerts, chat_voice_records as records
from backend.services import chat_voice_usage as meter, chat_voice_projection
from tests.chat_ops_support import GID,example,seed
from tests.chat_voice_admin_support import admin_app

URL="/api/admin/chat-voice/"


def row(group="A", *, state="success", request="prefer_voice", voice=True, retry=False, fallback=False,choice="voice"):
    return dict(group=group,operation="resend" if retry else "send",request=request,state=state,
        match="full" if voice else "none",eligible=True,choice=choice,planned_voice=int(choice=="voice"),
        targets=0,complete_targets=0,voice_count=int(voice),count=int(state=="success"),fallback=[1] if fallback else [],
        round=str(uuid4()) if state=="success" else None,converted=int(fallback),before_call=False,terminal="wechat",
        form="voice" if voice else "text" if state=="success" else state,page_state="foreground",input="text")


def test_three_groups_replay_and_changed_request():
    rows=[row(),row("B",voice=False,fallback=True),row("C",voice=False,state="failed"),
          row("C",state="superseded",retry=True),row("C",retry=True)]
    for _ in range(2):
        rates,counts,_=stats.settle(rows,rows,{})
        for name,n,d in [("chat",3,3),("final",2,3),("attempt",2,4),("first",1,3),("downgrade",1,4)]:
            assert rates[name]==dict(n=n,d=d)
        assert counts["superseded"]==1
    rows=[row(request="voice_only",state="failed",voice=False),row(retry=True,request="text_only",voice=False,choice="text")]
    rates,c,_=stats.settle(rows,rows,{})
    assert rates["chat"]==dict(n=1,d=1) and rates["final"]==dict(n=0,d=0)
    assert rates["first"]==rates["attempt"]==dict(n=0,d=1)
    assert c["changes"]==1 and not rates["downgrade"]["n"]
    rows[-1]=row(retry=True,request="voice_only",voice=False,fallback=True)
    rates,c,_=stats.settle(rows,rows,{})
    assert not c["changes"] and rates["final"]==dict(n=0,d=1)
    rows[-1]=row(retry=True,state="pending",voice=False)
    rates,c,_=stats.settle(rows,rows,{})
    assert c["retrying"]==1 and not rates["final"]["d"] and rates["first"]["d"]==1


def test_choices_missing_and_actual_delivery():
    rows=[dict(row(fallback=True),planned_voice=2,form="mixed"),
          row("B",choice="missing",voice=False),row("C",choice="text",voice=False)]
    rates,c,parts=stats.settle(rows,rows,{})
    assert rates["selected"]==dict(n=1,d=3) and parts["choices"]==dict(voice=1,missing=1,text=1)
    assert rates["delivered"]==dict(n=1,d=1) and rates["bubbles"]==dict(n=1,d=2)
    assert c["converted_total"]==1 and parts["forms"]==dict(mixed=1,text=2)


def test_percentiles_and_missing():
    def pair(value,page="foreground",state="success"):
        x=dict(row(state=state),page_state=page)
        return x,dict(action={},result={},durations={} if value is None else {"ready_ms":value})
    times=stats.measure([pair(4000),pair(4000),pair(None),pair(4000),pair(125000,"restored"),pair(None,state="failed")])
    ready=next(t for t in times if t["page"]=="foreground" and t["metric"]=="ready_ms")
    assert ready["samples"]==3 and ready["missing"]==1
    assert ready["mean"]==ready["p50"]==ready["p95"]==4000
    assert any(t["page"]=="restored" and t["mean"]==125000 for t in times)
    assert any(t["state"]=="failed" and t["missing"]==1 for t in times)
    assert stats.distribution(list(range(1,101)))==dict(samples=100,missing=0,mean=50.5,p50=50,p95=95)


@pytest.mark.asyncio
async def test_summary_and_no_drill_for_trainer(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (client,maker):
        await seed(maker)
        async with maker.begin() as db:
            for model,valid,testing in (("expressive",True,False),("expressive",False,False),
                                        ("standard",True,False),("natural",False,True)):
                await meter.record(db,meter.entry("test","tts",GID,dict(model=model,valid=valid,
                    billed_chars=30,outcome="success" if valid else "undecodable"),testing=testing))
            m=await db.get(ConversationLog,2)
            audio=await db.scalar(select(ChatVoiceMessage).where(ChatVoiceMessage.conversation_id==2))
            audio.transcript_viewed_at=audio.heard_at=datetime.utcnow()
            from tests.chat_voice_support import resource
            another=ConversationLog(id=5,user_id=1,role="assistant",sort_seq=5,round_id=m.round_id,
                                    content="另一条",message_type="voice")
            db.add(another)
            await db.flush()
            db.add(resource(another,object_key="chat-voice/test/assistant/other.mp3",transcript_viewed_at=datetime.utcnow()))
        for role in ("super_admin","ops_admin","observer","tech_ops","ai_trainer"):
            client.headers["Authorization"]="Bearer "+role
            response=await client.get(URL+"stats")
            assert response.status_code==200 and GID not in response.text and "专用原文" not in response.text
            data=response.json()["data"]
            r=data["rates"]
            assert r["chat"]==dict(n=1,d=1) and r["first"]==r["final"]==r["attempt"]==dict(n=0,d=1)
            assert r["targets"]==dict(n=1,d=2) and data["parts"]["actual"]=={"partial":1}
            assert r["tts"]==dict(n=2,d=3) and data["counts"]["testing"]==1
            assert r["play"]==dict(n=1,d=2) and r["view"]==dict(n=2,d=2)
            assert (await client.get(URL+"stats?terminal=wechat")).json()["data"]["rates"]["chat"]["d"]==0
            assert (await client.get(URL+"stats?user=1")).status_code==422
            assert data["can_drill"]==(role not in ("tech_ops","ai_trainer"))
            if data["can_drill"]:
                assert (await client.get(URL+"records?cohort=first&unsatisfied=yes")).json()["data"]["total"]==1
        async with maker.begin() as db:
            a=await db.get(ChatGroupAttempt,GID)
            gen=await db.get(records.Gen,GID)
            data=example()
            data["final"]["targets"][1]["complete"]=True
            a.delivery=data
            assert records.classify(a,gen)["match"]=="partial"
            data["targets"]["status"]="unverified"
            assert records.classify(a,gen)["match"]=="unverified"
            a.requirement={"voice_request":"unknown"}
            assert records.classify(a,gen)["match"]=="unknown"


@pytest.mark.asyncio
async def test_twelve_anomalies_no_sensitive_logs_and_review(monkeypatch,caplog):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    data=example()
    r=dict(row(),targets=2,complete_targets=1,match="partial")
    assert not alerts.anomalies(r,data)
    data["final"].update(voice_satisfied=True)
    data["final"]["items"][-1]["fallback"]=None
    data["restricted"]=True
    r["request"]="voice_only"
    codes=alerts.anomalies(r,data,actual={},abandoned=True,stale=True,old_group=True,duplicate=True,
                           disclosed=True,unaudited=True,revoked=True)
    assert codes=={"voice_only_text","restricted_voice","no_reason","missing","abandoned","stale_fact","target",
                   "old_group","duplicate","disclosure","unaudited","revoked"}
    async with admin_app() as (client,maker):
        await seed(maker)
        async with maker.begin() as db:
            await alerts.scan(db)
            assert not await db.scalar(select(VoiceAlert))
            a=await db.get(ChatGroupAttempt,GID)
            a.delivery=data
            a.requirement={"voice_request":"voice_only"}
        for _ in range(2):
            async with maker.begin() as db:
                await alerts.scan(db)
                for code in codes:
                    await alerts.note(db,code,GID)
        for role in ("ai_trainer","ops_admin","observer","tech_ops","super_admin"):
            client.headers["Authorization"]="Bearer "+role
            panel=await client.get(URL+"alerts")
            body=dict(environment="test",code="target",reference=GID,resolution="handled" if role=="tech_ops" else "verified")
            ack=await client.post(URL+"alerts",json=body)
            if role in ("tech_ops","super_admin"):
                assert panel.status_code==ack.status_code==200
                assert len(panel.json()["data"]["events"])==12
                assert (await client.post(URL+"alerts",json=body)).status_code==409
            else:
                assert panel.status_code==ack.status_code==403
        m=SimpleNamespace(message_type="voice",role="user",id=1,content="专用原文")
        result=chat_voice_projection.project(m,{"text":"专用原文","script":"never-disclose"},{})
        assert "script" not in result and "text" not in result
        assert "专用原文" not in caplog.text and "never-disclose" not in caplog.text
