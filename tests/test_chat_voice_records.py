import pytest
from tests.chat_ops_support import seed,GID,AID
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_admission import case, send, terminate, eligibility, retry
from tests.test_chat_voice_projection import build, cap, credentials, published, mysql
from backend.services import chat_voice_records as records

BASE="/api/admin/chat-voice/"


@pytest.mark.asyncio
async def test_records_five_roles(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (client, maker):
        await seed(maker)
        for role in ("ops_admin","super_admin","observer","tech_ops","ai_trainer"):
            client.headers["Authorization"]="Bearer "+role
            index=await client.get(BASE+"records")
            p=BASE+"records/"+GID
            detail=await client.get(p)
            original=await client.get(BASE+"sources/1/1")
            assert (await client.post(p+"/retry")).status_code in (403,404,405)
            assert (await client.post(p)).status_code in (403,405)
            if role=="ai_trainer":
                assert index.status_code==detail.status_code==original.status_code==403
                continue
            assert index.status_code==detail.status_code==200
            assert "no-store" in detail.headers["cache-control"]
            for text in ("专用原文","never-disclose",AID,"object_key","inner_monologue"):
                assert text not in detail.text+index.text
            item=detail.json()["data"]["attempts"][0]
            if role=="tech_ops":
                assert original.status_code==403 and "user" not in item and "messages" not in item
                assert (await client.get(BASE+"records?user=1")).status_code==403
                continue
            assert original.json()["data"]["content"]=="专用原文1"
            assert (await client.get(BASE+"sources/2/1")).status_code==404
            assert item["planned_voice"]==2 and item["voice_count"]==1 and item["fallback"]==[3]
            assert item["match"]=="partial" and item["complete_targets"]==1
            assert item["targets_detail"][-1]["message_ids"]==[4] and item["calls"]==1
            assert item["nodes"]["memory"]["facts"][0]["receipt"]=="r1"
            assert item["timing"]["durations"]["ready_ms"]==4200
            for query,total in [("message=4&match=partial",1),("request=prefer_voice&version=8",1),
                                ("path=skip",0),("form=mixed&terminal=iphone_safari",1)]:
                assert (await client.get(BASE+"records?"+query)).json()["data"]["total"]==total


@mysql
@pytest.mark.asyncio
async def test_isolated_retry_and_real_delivery_projection(case,cap,monkeypatch):
    a=await send(case,"first",content="旧失败请求")
    await terminate(case,a)
    b=await retry(case,"retry",await eligibility(case))
    await terminate(case,b)
    c,_=await build(case,cap,monkeypatch,input_kind="voice")
    async with case[0]() as db:
        rows=(await records.detail(db,a.generation_id,"ops_admin"))["attempts"]
        assert [x["operation"] for x in rows]==["send","resend"]
        assert all(x["state"]=="failed" and not x["nodes"]["validation"]["can_retry"] for x in rows)
        data=(await records.detail(db,c.generation_id,"observer"))["attempts"][0]
        assert data["planned_voice"]==2 and data["voice_count"]==1 and data["fallback"]==[3]
        assert [m["type"] for m in data["messages"]]==["voice","voice","text","text"]
        assert "object_key" not in str(data) and "旧失败请求" not in str(data)
