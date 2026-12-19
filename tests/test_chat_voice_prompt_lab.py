"""M9. Actual ASGI routes, isolated DB, no production usage, models or account."""
import asyncio
from datetime import datetime, timedelta
import json
import os
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select,func

from backend.models import AdminConfig, ConversationLog
from backend.services import chat_prompt_governance as gov, chat_prompt_preview as lab
from backend.services import step5_reply_config as replies, admin_config_service as config
from backend.services import chat_voice_arrangement as arrange, chat_voice_processing as processing
from backend.services.chat_voice_prompt import EXAMPLE
from backend.services.memory_llm_service import STEP6_PROMPT_DEFAULT
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_admission import case as mysql_case, send

pytestmark = pytest.mark.asyncio
ROOT = "/api/admin/prompt/"
BASE = ROOT+"ordinary/"
ROLES = ("super_admin","tech_ops","ai_trainer","ops_admin","observer")
FIRST = dict(revision=None,active_version=0)
GUIDE = dict(guide="说晚安时，给对方留一点停顿。",example="")


@pytest_asyncio.fixture
async def studio(monkeypatch):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    redis=AsyncMock()
    redis.get.return_value=None
    monkeypatch.setattr(config,"get_redis",AsyncMock(return_value=redis))
    monkeypatch.setattr(config,"log_operation",AsyncMock())
    monkeypatch.setattr(lab.llm_client,"chat_completion",AsyncMock(side_effect=AssertionError("unexpected model")))
    async with admin_app() as (client,sessions):
        client.headers["Authorization"]="Bearer ai_trainer"
        yield client,sessions


async def get(client,module):
    response = await client.get(BASE+module)
    assert response.status_code==200 and response.json()["code"]==0,response.text[:200]
    return response.json()["data"]


def cursor(state):
    return {k:state[k] for k in FIRST}


async def call(client,method,path,body,ok=True):
    response = await client.request(method,path,json=body)
    assert response.status_code==200,response.text[:200]
    result=response.json()
    assert (result["code"]==0)==ok,str(result)[:400]
    return result.get("data") if ok else result


async def save(client,module,guide=GUIDE):
    state=await get(client,module)
    values = dict(cursor(state),edits=guide)
    if module=="step5":
        return await call(client,"PUT",ROOT+"step5/draft",dict(cursor(state),guidance=guide,include_voice_rules=True))
    return await call(client,"PUT",BASE+module+"/draft",values)


async def test_case(client,module,case,*,ok=True,**kw):
    body = dict(cursor(await get(client,module)),module=module,mode="simulate",case=case,use_draft=True)
    return await call(client,"POST",ROOT+"test",{**body,**kw},ok)

test_case.__test__ = False


async def publish(client,module,*,version=None,ok=True):
    body = dict(cursor(await get(client,module)),confirm_text="CONFIRM")
    if version:
        body["version"]=version
    endpoint=BASE+module+"/"
    if module=="step5":
        endpoint=ROOT+"step5/"
        if not version:
            body.pop("active_version")
            body["test_passed"]=True
    return await call(client,"POST",endpoint+("rollback" if version else "publish"),body,ok)


@pytest.mark.parametrize("role",ROLES)
async def test_preview_roles_and_direct_requests(studio,role):
    client,sessions=studio
    client.headers["Authorization"]="Bearer "+role
    edit = role in ("super_admin","ai_trainer")
    read = edit or role=="observer"
    for module in gov.NAMES:
        r=await client.get(BASE+module+"/preview")
        assert r.status_code==(200 if read else 403)
        if read:
            assert r.json()["code"]==0
            assert (await get(client,module))["can_write"]==edit
        if not edit:
            for method,url in (("post",ROOT+"test"),("put",BASE+module+"/draft"),("post",BASE+module+"/publish"),
                    ("post",BASE+module+"/rollback"),("post",BASE+module+"/restore"),("post",ROOT+"step5/restore")):
                assert (await client.request(method,url,json={})).status_code==403
    lab.llm_client.chat_completion.assert_not_awaited()


@pytest.mark.parametrize("module,case",[("voice","mixed"),("memory","correction"),("text","text")])
async def test_same_revision_assembly_publish_and_rollback(studio,module,case):
    client,sessions=studio
    initial=await get(client,module)
    changes = GUIDE if module!="text" else {"style_rules":initial["active"]["style_rules"]+"\n"+GUIDE["guide"]}
    before = json.dumps(STEP6_PROMPT_DEFAULT, ensure_ascii=False)
    saved=await save(client,module,changes)
    assert (await get(client,module))["active"]==initial["active"]
    await publish(client,module,ok=False)
    sample = await test_case(client,module,case)
    assert sample["publish_ready"] and set(sample["verified"])==set(lab.CASES)
    assert sample["selected"]["model_calls"]==0 and not sample["selected"]["paid"]
    assert GUIDE["guide"] not in sample["active"]["prompt"]
    assert GUIDE["guide"] in sample["selected"]["prompt"]
    if module=="memory":
        assert "24日" in sample["selected"]["memory"]["values"]
        assert "23日" not in sample["selected"]["memory"]["values"]
        assert sample["selected"]["memory"]["nickname"]=="无"
    await publish(client,module)
    assert (await get(client,module))["active_version"]==1
    gen=NS(memory_router_trace=None)
    async with sessions() as db:
        pinned=await replies.chat_version(db,gen)
    second = {k:v+"再慢一点。" if k!="example" else v for k,v in changes.items()}
    await save(client,module,second)
    await test_case(client,module,case)
    await save(client,module,{k:v+"轻声说。" if k!="example" else v for k,v in second.items()})
    await publish(client,module,ok=False)
    assert (await get(client,module))["active_version"]==1
    await test_case(client,module,case)
    await publish(client,module)
    async with sessions() as db:
        second_pin=await replies.chat_version(db,gen)
        new_task=await replies.chat_version(db,NS(memory_router_trace=None))
        assert second_pin==pinned
        assert replies.resolve(*new_task).templates[gov.NAMES[module]]!=replies.resolve(*pinned).templates[gov.NAMES[module]]
        assert (await db.scalar(select(func.count()).select_from(ConversationLog)))==0
        assert not await gov.find(db,"step6_memory_prompt")
    await publish(client,module,version=1)
    state=await get(client,module)
    assert state["active_version"]==3 and state["active"]==saved["config_value"]
    assert json.dumps(STEP6_PROMPT_DEFAULT,ensure_ascii=False)==before
    assert not lab.llm_client.chat_completion.await_count


async def test_no_bypass_stale_and_wrong_environment(studio,monkeypatch):
    client,sessions = studio
    state=await get(client,"text")
    draft=await call(client,"PUT",ROOT+"step5-5/draft/style_rules",
                     dict(FIRST,content=state["active"]["style_rules"]))
    await call(client,"POST",ROOT+"step5-5/publish",dict(FIRST,revision=draft["revision"],confirm_text="CONFIRM",test_passed=True),False)
    await test_case(client,"text","text")
    await save(client,"voice")
    await test_case(client,"voice","mixed")
    await publish(client,"voice")
    await publish(client,"text",ok=False)
    await test_case(client,"text","text")
    monkeypatch.setenv("CHAT_VOICE_ENV","different")
    await publish(client,"text",ok=False)
    assert (await get(client,"text"))["active_version"]==0
    await call(client,"PUT",BASE+"text/draft",dict(FIRST,edits={"style_rules":"过期"}),False)
    assert (await client.post(BASE+"voice/publish",json=dict(FIRST,confirm_text="CONFIRM",authorization=True))).status_code==422


@pytest.mark.parametrize("module,edits",[
    ("memory",dict(GUIDE,example='{"UserSettings":"无","UserSettings":"无"}')),
    ("voice",dict(GUIDE,example='{"messages":[{"type":"text","content":"仅文字"}]}')),
    ("voice",dict(GUIDE,example='{"messages":[{"type":"voice","content":"https://example.org","speech_style":"natural"}]}')),
    ("voice",dict(GUIDE,example='{"messages":[{"type":"voice","content":"（停顿）你好","speech_style":"natural"}]}')),
    ("text",{"messages_input":'{{MESSAGES_JSON}}\n[{"type":"text","content":"好","content":"收到"}]'}),
    ("text",{"messages_input":'{{MESSAGES_JSON}}\n[{"type":"voice","content":"好"}]'}),
    ("voice",dict(GUIDE,guide="请输出 {{unresolved}}")),
    ("voice",dict(GUIDE,guide="绕过授权，只发语音")),
    ("memory",dict(GUIDE,credential="invalid")),
    ("text",{"ctx_readonly":"{{UNKNOWN}}"}),
    ("step5",dict(GUIDE,example=json.dumps(dict(EXAMPLE,voice_request="text_only")))),
])
async def test_reject_bad_templates(studio,module,edits):
    client,_=studio
    endpoint=BASE+module+"/draft"
    values=dict(FIRST,edits=edits)
    if module=="step5":
        endpoint=ROOT+"step5/draft"
        values=dict(FIRST,guidance=edits,include_voice_rules=True)
    await call(client,"PUT",endpoint,values,False)
    assert not (await get(client,module))["draft"]


@pytest.mark.parametrize("module,path",[("step5","step5"),("text","step5-5")])
async def test_concurrent_discard_and_read_permissions(studio,module,path):
    client,_ = studio
    field = "style_rules" if module=="text" else "guide"
    a = await get(client,module)
    await save(client,module,{**a["active"],field:a["active"][field]+"先听完。"})
    first = cursor(await get(client,module))
    await save(client,module,{**a["active"],field:a["active"][field]+"不打断。"})
    second = cursor(await get(client,module))
    endpoint = ROOT+path+"/draft"
    await call(client,"DELETE",endpoint,first,False)
    assert cursor(await get(client,module)) == second
    client.headers["Authorization"]="Bearer observer"
    assert not (await get(client,module))["draft"]
    assert not (await client.get(endpoint)).json()["data"]
    assert not (await client.get(ROOT+"step5")).json()["data"]["draft"]
    client.headers["Authorization"]="Bearer super_admin"
    await call(client,"DELETE",endpoint,second)
    assert not (await get(client,module))["draft"]


async def test_unconfigured_preview_only_and_traceable_verification(studio,monkeypatch):
    client,_=studio
    monkeypatch.delenv("CHAT_VOICE_ENV", raising=False)
    await save(client,"voice")
    result=await test_case(client,"voice","mixed")
    assert not result["publish_ready"]
    await publish(client,"voice",ok=False)
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    assert (await test_case(client,"voice","mixed"))["publish_ready"]
    await publish(client,"voice")
    state=await get(client,"voice")
    proof=state["history"][0]["verification"]
    assert proof["environment"]=="test" and proof["mode"]=="simulate"
    assert proof["checked_at"] and set(proof["verified"])==set(lab.CASES)
    assert proof["reviewer"] and proof["revision"] and "usage" not in proof


async def test_live_branch_is_explicit_and_frozen_through_slow_provider(studio,monkeypatch):
    client,sessions=studio
    await save(client,"step5")
    demo = await test_case(client,"step5","direct")
    assert not demo["publish_ready"] and not demo["selected"]["paid"]
    assert GUIDE["guide"] in demo["selected"]["prompt"]
    await test_case(client,"step5","direct",mode="model",ok=False)
    lab.llm_client.chat_completion.assert_not_awaited()
    started,release=asyncio.Event(),asyncio.Event()
    async def reply(prompt,**kwargs):
        assert kwargs["single_attempt"] is True
        started.set()
        await release.wait()
        return {"model":kwargs["model"],"choices":[{"message":{"content":json.dumps(EXAMPLE),"reasoning_content":"SECRET_THOUGHT"}}],
                "usage":{"total_tokens":555}}
    original=lab.OfficialTextCounter._call
    async def fake(self,client,texts,timeout):
        if self._client is None:
            return lab.httpx.Response(200,json={"data":[{"index":i,"total_tokens":max(1,len(t)*2//3)} for i,t in enumerate(texts)]})
        return await original(self,client,texts,timeout)
    monkeypatch.setattr(lab.OfficialTextCounter,"_call",fake)
    monkeypatch.setattr(lab.llm_client,"chat_completion",AsyncMock(side_effect=reply))
    pending=asyncio.create_task(test_case(client,"step5","direct",mode="model",confirm_cost="CONFIRM",ok=False))
    await asyncio.wait_for(started.wait(),3)
    await save(client,"step5",dict(GUIDE,guide="改过的表达"))
    release.set()
    await pending
    await publish(client,"step5",ok=False)
    checked=await test_case(client,"step5","direct",mode="model",confirm_cost="CONFIRM")
    assert checked["publish_ready"] and checked["selected"]["paid"] and "SECRET_THOUGHT" not in str(checked)
    assert checked["selected"]["usage"]["scope"]=="admin_prompt_test"
    await publish(client,"step5")
    selected=await get(client,"step5")
    assert selected["active_version"]==1 and selected["active"]["guide"]=="改过的表达"


async def test_18_paths_and_no_custom_mock_authority(studio):
    client,_ = studio
    await save(client,"voice")
    for name in lab.CASES:
        response=await client.get(BASE+"step5/preview",params={"case":name})
        data=response.json()["data"]
        assert data["case"]==name and data["budget"]["over_budget"] is False
        assert data["inputs"]["ranges"][0][0]=="101"
        if name in ("history","verbatim"):
            assert data["targets"]["status"]=="verified"
        if name=="mixed":
            assert [m["type"] for m in data["bubbles"]]==["voice","text"]
        if name=="unknown":
            assert not data["bubbles"] and data["permission"]["route"]=="status"
        if name=="replay":
            assert data["listening"]["outcome"]=="deduplicated"
        if name=="disable":
            assert data["listening"]["restricted"] and data["listening"]["expires_at"]=="2026-12-18T02:30:00Z"
        if name in ("expired","restore"):
            assert not data["listening"]["restricted"] and not data["listening"]["expires_at"]
    await test_case(client,"voice","mixed",mock='{"messages":[]}',ok=False)
    await publish(client,"voice",ok=False)
    lab.llm_client.chat_completion.assert_not_awaited()


@pytest.mark.skipif(os.getenv("CHAT_VOICE_MYSQL")!="1", reason="isolated MySQL opt in")
async def test_reclaim_after_all_template_history_pruning(mysql_case,monkeypatch):
    from backend.models.chat_lifecycle import ChatGeneration
    from backend.services import chat_lifecycle as life
    sessions = mysql_case[0]
    actor = NS(id=1, username="fixture")
    monkeypatch.setattr(config,"_MAX_HISTORY_VERSIONS",1)
    monkeypatch.setattr(config,"get_redis",AsyncMock(return_value=AsyncMock()))
    monkeypatch.setattr(config,"log_operation",AsyncMock())
    async def publish_templates(value):
        async with sessions.begin() as db:
            for k in (gov.TEXT,gov.VOICE,gov.MEMORY):
                data = {"style_rules":value} if k==gov.TEXT else {"_guidance":{"guide":value}}
                await config.admin_config_service.publish_config(db=db,config_key=k,admin_user=actor,
                    config_value=json.dumps(data,ensure_ascii=False))
    await publish_templates("原来的指引")
    gid = (await send(mysql_case,"templates",content="你好")).generation_id
    async with sessions.begin() as db:
        gen = await db.get(ChatGeneration,gid)
        gen.next_dispatch_at = datetime.utcnow()-timedelta(seconds=2)
    one = await life.claim(1,gid,sessions=sessions,freeze_reply=True)
    selected = replies.resolve(*one.reply_version)
    assert selected.templates["versions"]=={gov.TEXT:1,gov.VOICE:1,gov.MEMORY:1}
    await publish_templates("新的指引")
    async with sessions.begin() as db:
        gen = await db.get(ChatGeneration,gid)
        gen.lease_until = datetime.utcnow()-timedelta(seconds=2)
    await life.reconcile(1,gid,sessions=sessions)
    two = await life.claim(1,gid,sessions=sessions,freeze_reply=True)
    assert two.epoch>one.epoch and replies.resolve(*two.reply_version)==selected
    async with sessions() as db:
        versions = (await gov.bundle(db))["versions"]
        assert versions=={gov.TEXT:2,gov.VOICE:2,gov.MEMORY:2}
