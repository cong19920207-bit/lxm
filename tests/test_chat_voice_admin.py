from dataclasses import replace

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.services.chat_voice_capabilities import (
    decide, load_published, may_finish_recording, recheck_output,
)
from tests.chat_voice_admin_support import admin_app, provide_proofs, svc, AdminOperationLog
from tests.test_chat_voice_capabilities import credentials, CONTEXT, verified

API = "/api/admin/chat-voice/config"
ROLES = ["super_admin","tech_ops","ai_trainer","ops_admin","observer"]
BASE = {"version":0,"revision":0,"reason":"灰度验证"}


@pytest_asyncio.fixture
async def studio(monkeypatch, credentials):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (client, maker):
        client.headers["Authorization"]="Bearer super_admin"
        yield client, maker


def settings(a=True,b=True):
    return {"environment":"test","terminals":{"desktop_chrome":{
        "recording":{"mode":"accounts","accounts":[1]} if a else {},
        "reply":{"mode":"all"} if b else {}}}}


async def post(client, action, code=0, **extra):
    r = await client.post(API+"/"+action, json=BASE|extra)
    assert r.status_code == 200, r.text
    assert r.json()["code"] == code, r.text
    return r.json()["data"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role",ROLES)
async def test_scopes_and_denial(studio, role):
    client, maker = studio
    await post(client,"draft",config=settings())
    client.headers["Authorization"]="Bearer "+role
    r = (await client.get(API)).json()["data"]
    assert r["version"] == 0 and r["polish"] and r["voice"]["version"] == 6
    assert all(x["mode"] == "off" for t in r["current"]["terminals"].values() for x in t.values())
    assert not any(v in str(r) for v in ["test-credential","S_synthetic","persona_hash"])
    if role in ("super_admin","tech_ops"):
        assert r["writer"] and r["revision"] == 1
        result = await post(client,"test",revision=1)
        assert not result["passed"] and len(result["missing"])==2
    else:
        assert not r["writer"] and "draft" not in r and "asr_ref" not in str(r)
        for action in ("draft","publish","test","rollback"):
            assert (await client.post(API+"/"+action, json=BASE)).status_code == 403
        async with maker() as db:
            assert len((await db.scalars(select(AdminOperationLog))).all()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value",[
    ("voice_id","other"),("max_seconds",61),("asr_resource","http://invalid"),("tts_ref","key"),
    ("step5_5_enabled",True),("environment","prod"),("evidence",{}),("enhancements",["自由输入"]),
    ("accounts",[]),("accounts",[1,1]),("accounts",[2]),("accounts",[3]),("accounts",[True]),
])
async def test_reject_fields_before_publish(studio,field,value):
    client, maker = studio
    c=settings()
    if field=="accounts":
        c["terminals"]["desktop_chrome"]["recording"][field]=value
    else:
        c[field]=value
    err=await post(client,"draft",20071,config=c)
    assert field in err["field"] or (field=="accounts" and "recording" in err["field"])
    assert (await client.get(API)).json()["data"]["revision"]==0
    assert not (await load_published("test",maker)).version


@pytest.mark.asyncio
@pytest.mark.parametrize("a,b",[(True,True),(False,True),(True,False),(False,False)])
async def test_real_revision_gate(studio,a,b):
    client, maker=studio
    await provide_proofs(maker)
    await post(client,"draft",config=settings(a,b))
    await post(client,"draft",20072,config=settings())
    await post(client,"publish",20022,revision=1,confirm="CONFIRM")
    assert (await post(client,"test",revision=1))["passed"]
    await post(client,"draft",revision=1,config=settings(a,b))
    await post(client,"publish",20022,revision=2,confirm="CONFIRM")
    assert (await post(client,"test",revision=2))["passed"]
    await post(client,"publish",20021,revision=2,confirm="wrong")
    await post(client,"publish",revision=2,confirm="CONFIRM")
    pub=await load_published("test",maker)
    async with maker() as db:
        flags=decide(pub,CONTEXT,await svc.verification(db,pub,"desktop_chrome"))
        assert (flags.can_record,flags.can_reply)==(a,b)
    await post(client,"test",20072,revision=2)


@pytest.mark.asyncio
async def test_rollback_only_one_direction_and_locked_round(studio):
    client, maker=studio
    await provide_proofs(maker)
    await post(client,"draft",config=settings()|{"enhancements":["gentle"]})
    await post(client,"test",revision=1)
    await post(client,"publish",revision=1,confirm="CONFIRM")
    original=await load_published("test",maker)
    async with maker.begin() as db:
        frozen=decide(original,CONTEXT,await svc.verification(db,original,CONTEXT.terminal))
        # 即使另一侧证据撤销，也能停用单侧。
        await svc.record(db, "chat_voice_terminal_test_desktop_chrome", {}, "fixture")
    assert frozen.can_record and frozen.can_reply and frozen.styles=={"gentle"}
    for v,side in [(1,"reply"),(2,"recording")]:
        await post(client,"rollback",version=v,target_version=0,direction=side)
        assert (await post(client,"test",version=v,revision=1))["passed"]
        await post(client,"publish",version=v,revision=1,confirm="CONFIRM")
        pub=await load_published("test",maker)
        assert pub.version==v+1 and pub.config.terminals[CONTEXT.terminal].recording.allows(1)==(v==1)
        assert not recheck_output(frozen,decide(pub,CONTEXT,verified(pub)),still_authorized=True).can_reply
    assert may_finish_recording(frozen,identity_valid=True,still_authorized=True)
    assert not may_finish_recording(frozen,identity_valid=True,still_authorized=False)
    new=replace(frozen,voice=replace(frozen.voice,config_version=8),styles=frozenset({"happy"}))
    checked=recheck_output(frozen,new,still_authorized=True)
    assert checked.voice == frozen.voice and not checked.styles
    assert not recheck_output(frozen,new,still_authorized=False).can_reply
    assert not recheck_output(replace(frozen,reply_reason="closed"),new,still_authorized=True).can_reply


@pytest.mark.asyncio
async def test_proofs_invalidate_on_change_and_unverified_style(studio,monkeypatch):
    client, maker=studio
    await provide_proofs(maker)
    await post(client,"draft",config=settings()|{"enhancements":["cute"]})
    assert not (await post(client,"test",revision=1))["passed"]
    await post(client,"draft",revision=1,config=settings())
    assert (await post(client,"test",revision=2))["passed"]
    await provide_proofs(maker)
    await post(client,"publish",20022,revision=2,confirm="CONFIRM")
    assert (await post(client,"test",revision=2))["passed"]
    monkeypatch.setenv("DOUBAO_CHAT_TTS_ACCESS_KEY","rotated")
    await provide_proofs(maker)
    await post(client,"publish",20022,revision=2,confirm="CONFIRM")
    assert (await client.get(API)).json()["data"]["version"]==0
