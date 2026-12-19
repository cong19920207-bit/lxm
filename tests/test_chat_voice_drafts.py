"""草稿只连隔离库，ASR 与 OSS 使用可控替身，编解码使用真实 ffmpeg。"""
import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import pytest_asyncio
from sqlalchemy import select, update
from starlette.websockets import WebSocketDisconnect

from backend.database import get_db
from backend.models import VoiceDraft, ConversationLog
from backend.routers import chat_voice as router
from backend.services import chat_voice_drafts as d
from backend.services.chat_voice_asr import Recognition, Usage, Cue
from backend.services.chat_voice_capabilities import CONFIG_KEY
from backend.services.chat_voice_tts import inspect_mp3
from backend.utils.auth_middleware import get_current_user
from tests.chat_voice_support import isolated_db, migrate, seed_legacy
from tests.chat_voice_admin_support import admin_app, provide_proofs, row
from tests.test_chat_voice_admin import settings, credentials
from tests.test_chat_voice_storage import Bucket

BASE="/api/chat/voice/drafts"
BODY=dict(client_message_id="req-original",terminal="desktop_chrome",can_record=True,
          notice_accepted=True,pressed=True,mic_authorized=True)
START=dict(type="start",format="pcm_s16le",rate=16000,channels=1)
PCM=Path("backend/assets/chat_voice/asr-demo-v1.pcm").read_bytes()


class Recognizer:
    def __init__(self, resource=None):
        self.received=bytearray()
        self.final=True
        self.after=None

    async def recognize(self, frames, draft_ref, *, testing, record_usage):
        usage=Usage("mock",draft_ref,testing,datetime.utcnow(),"success",4718)
        try:
            async for frame in frames:
                if isinstance(frame,d.End):
                    break
                self.received.extend(frame)
            if self.after:
                await self.after()
            return Recognition(usage,"今天散步，等我。",(Cue(0,0,1000,"happy",2,1,None),),20000000,self.final)
        finally:
            await record_usage(usage)


def events(pcm=PCM,zone=False):
    def text(**msg):
        return {"text":json.dumps(msg)}
    yield text(**START)
    frames=[pcm[i:i+6400] for i in range(0,len(pcm),6400)]
    for i,chunk in enumerate(frames):
        if i==1:
            yield text(type="zone",inside=True)
        if i==len(frames)-1 and not zone:
            yield text(type="zone",inside=False)
        yield {"bytes":i.to_bytes(4,"big")+chunk}
    yield text(type="end",seq=len(frames),samples=len(pcm)//2,sha256=sha256(pcm).hexdigest(),inside=zone)


class Socket:
    def __init__(self,frames):
        self.frames=iter(frames)
    async def receive(self):
        await asyncio.sleep(0)
        return {"type":"websocket.receive",**next(self.frames,{"type":"websocket.disconnect"})}


@pytest_asyncio.fixture
async def prepared(monkeypatch,credentials):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    async with admin_app() as (_,maker):
        async with maker.kw["bind"].begin() as conn:
            await conn.run_sync(VoiceDraft.__table__.create)
        async with maker.begin() as db:
            db.add(row(CONFIG_KEY,1,settings()))
        await provide_proofs(maker)
        bucket=Bucket()
        storage=d.VoiceStorage(bucket,"test")
        monkeypatch.setattr(d.VoiceStorage,"configured",lambda env:storage)
        monkeypatch.setattr(router,"async_session_maker",maker)
        monkeypatch.setattr(d,"StreamingASR",Recognizer)
        yield maker,storage


async def create(maker,**overrides):
    async with maker.begin() as db:
        return await d.create(db,1,router.Begin(**(BODY|overrides)),sessions=maker)


async def open_stream(maker,storage):
    draft=await create(maker)
    did=draft["draft_id"]
    await d.consume(maker,1,did,draft["ticket"].split(".")[1])
    return d.Upload(maker,1,did,Recognizer(),storage)


@pytest.mark.asyncio
async def test_http_socket_and_cancel(prepared):
    maker,storage=prepared
    app=FastAPI()
    app.include_router(router.router)
    async def db():
        async with maker.begin() as session:
            yield session
    app.dependency_overrides[get_db]=db
    app.dependency_overrides[get_current_user]=lambda:1
    def run():
        with TestClient(app,base_url="https://testserver") as c:
            assert c.post(BASE,json=BODY|{"pressed":False}).json()["code"]!=0
            data=c.post(BASE,json=BODY).json()["data"]
            path=BASE+"/"+data["draft_id"]
            def conn(origin="https://testserver",suffix=""):
                return c.websocket_connect("wss://testserver"+path+"/stream"+suffix,headers={"Origin":origin},
                                           subprotocols=["chat.voice.v1","ticket."+data["ticket"]])
            for args in [("https://other",),("https://testserver","?ticket=reject")]:
                with pytest.raises(WebSocketDisconnect),conn(*args):
                    pass
            with conn() as ws:
                for event in events():
                    ws.send({"type":"websocket.receive",**event})
                assert ws.receive_json()["state"]=="ready"
            with pytest.raises(WebSocketDisconnect),conn():
                pass
            first=c.get(path)
            assert first.json()==c.get(path).json()
            assert set(first.json()["data"])=={"draft_id","state","expires_at","received_samples","can_submit"}
            assert all(x not in first.text for x in ["ticket","今天","object_key","emotion","chat-voice/"])
            assert c.delete(path).json()["data"]["state"]=="cancelled"
            assert c.delete(path).json()["data"]["state"]=="cancelled"
    await asyncio.to_thread(run)
    assert not storage.bucket.data


@pytest.mark.asyncio
async def test_live_stream_complete_no_chat(prepared):
    maker,storage=prepared
    u=await open_stream(maker,storage)
    result=await u.receive(Socket(events()))
    assert result["state"]=="ready" and bytes(u.asr.received)==PCM
    async with maker() as db:
        row=await db.get(VoiceDraft,u.did)
        assert row.usage["duration_ms"]==4718 and row.cues[0]["emotion"]=="happy"
        assert row.transcript=="今天散步，等我。"
        assert inspect_mp3(storage.read(d.media(row)),sample_rate=16000)[0]=="success"
        assert not await db.scalar(select(ConversationLog.id))
    async with maker.begin() as db:
        row=await db.get(VoiceDraft,u.did)
        row.expires_at=d.now()-timedelta(seconds=1)
        assert d.status(row)["state"]=="expired" and row.state=="ready"
    await d.sweep(maker,storage=storage)
    async with maker() as db:
        row=await db.get(VoiceDraft,u.did)
        assert row.state=="expired" and not row.cues and not row.object_key and not row.transcript
    assert not storage.bucket.data


@pytest.mark.asyncio
@pytest.mark.parametrize("case",["zone","full-zone","full","late","short","silent","order","missing","format",
                                 "duration","hash","private","partial","logout","no-tail"])
async def test_end_states(prepared,case):
    maker,storage=prepared
    u=await open_stream(maker,storage)
    pcm=(PCM*13)[:1920000] if case.startswith("full") else PCM
    if case=="silent":pcm=bytes(32000)
    if case=="short":pcm=PCM[:31000]
    packets=list(events(pcm,case in ("zone","full-zone")))
    if case=="order":packets[1]=packets[3]
    if case=="missing":packets.pop()
    if case=="format":packets[0]["text"]=json.dumps(START|{"rate":44100})
    if case=="duration":packets[-1]["text"]=json.dumps({"type":"end","duration_ms":3000})
    if case=="hash":packets[-1]["text"]=json.dumps(json.loads(packets[-1]["text"])|{"sha256":"0"*64})
    if case=="private":storage.bucket.acl="public-read"
    if case=="partial":u.asr.final=False
    if case=="no-tail":packets.pop(-2)
    if case=="late":u.asr.after=lambda:d.cancel(maker,1,u.did)
    if case=="logout":
        async with maker.begin() as db:
            await d.revoke_account(db,1)
    result=await u.receive(Socket(packets))
    if case=="full":
        assert result["state"]=="ready" and result["received_samples"]==960000
        with pytest.raises(d.DraftError):
            u.recording.push(packets[-1])
        return
    expected="cancelled" if case in ("late","zone","full-zone","logout") else "rerecord"
    assert result["state"]==expected and not storage.bucket.data
    async with maker() as db:
        row=await db.get(VoiceDraft,u.did)
        assert not row.transcript and not row.cues
        if case in ("zone","full-zone","late"):assert row.usage
        with pytest.raises(d.DraftError): await d.owned(db,2,u.did)


@pytest.mark.asyncio
async def test_grants_and_rate_limit(prepared):
    maker,_=prepared
    for flag in ("can_record","notice_accepted","mic_authorized","pressed"):
        with pytest.raises(d.DraftError):await create(maker,**{flag:False})
    first,second=await create(maker),await create(maker)
    nonce=first["ticket"].split(".")[1]
    for account,did in ((1,second["draft_id"]),(2,first["draft_id"])):
        with pytest.raises(d.DraftError):await d.consume(maker,account,did,nonce)
    await d.consume(maker,1,first["draft_id"],nonce)
    with pytest.raises(d.DraftError):await d.consume(maker,1,first["draft_id"],nonce)
    async with maker.begin() as db:
        await db.execute(update(VoiceDraft).values(ticket_expires_at=d.now()-timedelta(seconds=1)))
    with pytest.raises(d.DraftError):await d.consume(maker,1,second["draft_id"],second["ticket"].split(".")[1])
    for _ in range(10):await create(maker)
    with pytest.raises(d.DraftError,match="rate_limited"):await create(maker)


@pytest.mark.asyncio
@pytest.mark.parametrize("mysql",[False,True] if os.getenv("CHAT_VOICE_MYSQL")=="1" else [False])
async def test_draft_schema(mysql):
    async with isolated_db(mysql) as engine:
        async with engine.begin() as conn:
            await conn.run_sync(seed_legacy)
            await conn.run_sync(migrate,"v11d_chat_draft_001")
            await conn.run_sync(migrate,"v11d_chat_draft_001","downgrade")
            await conn.run_sync(migrate,"v11d_chat_draft_001")


def test_gateway():
    ng=Path("nginx/nginx.conf").read_text().split('location ~ "^/api/chat/voice/drafts/')[1].split("location ~")[0]
    for text in ['if ($args != "")','proxy_set_header Upgrade','proxy_set_header Connection','proxy_http_version 1.1',
                 'proxy_set_header Origin $http_origin','proxy_buffering off','access_log off']:
        assert text in ng


@pytest.mark.asyncio
@pytest.mark.parametrize("change",[False,True])
async def test_timeout_requires_manual_same_recording(prepared,change):
    maker,storage=prepared
    first=await open_stream(maker,storage)
    async def timeout():
        raise TimeoutError
    first.asr.after=timeout
    state=await first.receive(Socket(events()))
    assert state["state"]=="retryable" and not state["can_submit"] and not storage.bucket.data
    async with maker.begin() as db:
        with pytest.raises(d.DraftError):
            await d.retry_upload(db,2,first.did)
        r=await d.retry_upload(db,1,first.did)
    await d.consume(maker,1,first.did,r["ticket"].split(".")[1])
    retry=d.Upload(maker,1,first.did,Recognizer(),storage)
    out=await retry.receive(Socket(events(PCM[:-2] if change else PCM)))
    assert out["state"]==("rerecord" if change else "ready")
    if not change:
        async with maker() as db:
            assert len((await db.get(VoiceDraft,first.did)).usage["prior"])==1
