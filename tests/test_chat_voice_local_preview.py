"""本机 H5 验收使用真实权限入口，无需登记任何正式发布或评审通过记录。"""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from backend.models import AdminConfig, User, VoiceDraft
from backend.routers import chat_voice, chat_voice_media
from backend.services import chat_voice_admin as admin, chat_voice_capabilities as cap
from backend.services import chat_voice_drafts as drafts, chat_voice_synthesis as synthesis
from backend.services import chat_voice_listening
from backend.services.chat_voice_storage import VoiceStorage
from tests.chat_voice_admin_support import admin_app
from tests.test_chat_voice_capabilities import CONTEXT, config, row, verified
from tests.test_chat_voice_drafts import BODY


@pytest_asyncio.fixture
async def local(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID","")
    monkeypatch.delenv("CHAT_VOICE_LOCAL_PREVIEW_ALL", raising=False)
    for k,v in dict(CHAT_VOICE_ENV="local", VOICE_ALLOW_INSECURE_LOCAL="1",
                    CHAT_VOICE_LOCAL_PREVIEW_USER_ID="1", CHAT_VOICE_PLAYBACK_SECRET="x"*48,
                    DOUBAO_S2S_APP_ID="test", DOUBAO_S2S_ACCESS_KEY="test").items():
        monkeypatch.setenv(k,v)
    monkeypatch.setattr(VoiceStorage, "configured", lambda env: VoiceStorage(None,env))
    async with admin_app() as (_, maker):
        async with maker.begin() as db:
            (await db.get(User, 2)).is_banned = False
            db.add(User(id=3, username="banned", password_hash="test", is_banned=True))
        monkeypatch.setattr(chat_voice_media, "async_session_maker", maker)
        yield maker


async def capabilities(user, agent="Chrome/131.0.0.0 Safari/537.36"):
    request = SimpleNamespace(headers={"user-agent": agent})
    return (await chat_voice_media.capabilities(request, user)).data


@pytest.mark.asyncio
async def test_local_account_gate_and_admin_separation(local):
    for agent in ("Chrome/131 Safari/537", "iPhone Version/18 Mobile Safari/604",
                  "Android Chrome/129 Mobile", "MicroMessenger/8"):
        yes, no = await capabilities(1,agent), await capabilities(2,agent)
        assert yes["can_record"] and yes["can_reply"]
        assert not no["can_record"] and not no["can_reply"]
    assert not (await capabilities(1,"unknown"))["can_record"]
    async with local.begin() as db:
        panel=await admin.panel(db,True)
        assert panel["local_preview"]=={"account":1} and panel["version"]==0
        assert (await admin.panel(db,False))["local_preview"]=={"account":None}
        assert all(panel["readiness"][t][s] for t in admin.TERMINALS for s in admin.SIDES)
        assert not await db.scalar(select(AdminConfig.id).where(AdminConfig.config_key.like("chat_voice%")))


@pytest.mark.asyncio
async def test_draft_cannot_be_requested_by_other_user(local):
    body=chat_voice.Begin(**BODY)
    for uid,changes in ((2,{}),(1,{"mic_authorized":False}),(1,{"notice_accepted":False}),
                        (1,{"can_record":False}),(1,{"pressed":False})):
        async with local.begin() as db:
            with pytest.raises(drafts.DraftError):
                await drafts.create(db,uid,body.model_copy(update=changes),sessions=local)
    async with local.begin() as db:
        assert not await db.scalar(select(VoiceDraft.draft_id))
        item=await drafts.create(db,1,body,sessions=local)
    async with local() as db:
        draft=await db.get(VoiceDraft,item["draft_id"])
        assert draft.asr_ref=="doubao_s2s" and draft.config_version==0 and draft.user_id==1


@pytest.mark.asyncio
async def test_recheck_and_revocation(local,monkeypatch):
    async def sqlite_now(db):
        return datetime.utcnow()
    monkeypatch.setattr(chat_voice_listening, "db_now", sqlite_now)
    pub=await cap.load_published("local",local)
    def decide(**changes):
        return cap.decide(pub,replace(CONTEXT,**changes),cap.Verification("local",CONTEXT.terminal))
    initial=decide()
    assert initial.can_reply and not initial.styles and initial.tts.reference=="doubao_s2s"
    assert not decide(can_play=False).can_reply and not decide(time_available=False).can_reply
    assert not decide(h5_chat=False).can_record and not decide(h5_chat=False).can_reply
    assert not decide(user_id=True).can_record
    turn=SimpleNamespace(capability=initial,terminal=CONTEXT.terminal)
    attempt=SimpleNamespace(channel="h5",playback={"can_play":True,"terminal":CONTEXT.terminal})
    async with local.begin() as db:
        assert (await synthesis.current_capability(db,1,turn,attempt)).can_reply
        assert not (await synthesis.current_capability(db,2,turn,attempt)).can_reply
        monkeypatch.delenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID")
        assert not (await synthesis.current_capability(db,1,turn,attempt)).can_reply
    assert not decide().can_record and not decide().can_reply


@pytest.mark.asyncio
@pytest.mark.parametrize("key,value",[
    ("VOICE_ALLOW_INSECURE_LOCAL","0"),("CHAT_VOICE_ENV","production"),
    ("CHAT_VOICE_LOCAL_PREVIEW_USER_ID","1,2"),("CHAT_VOICE_LOCAL_PREVIEW_USER_ID","*"),
    ("CHAT_VOICE_LOCAL_PREVIEW_USER_ID",""),("CHAT_VOICE_PLAYBACK_SECRET","short"),
    ("DOUBAO_S2S_ACCESS_KEY","")])
async def test_fail_closed(local,monkeypatch,key,value):
    monkeypatch.setenv(key,value)
    for uid in (1,2):
        data=await capabilities(uid)
        assert not data["can_record"] and not data["can_reply"]


@pytest.mark.asyncio
async def test_no_expansion_or_reactivation_from_actual_publication(local):
    cfg=config() | {"environment":"local","asr_ref":"doubao_s2s","tts_ref":"doubao_s2s"}
    async with local.begin() as db:
        db.add(row(cap.CONFIG_KEY,1,cfg))
    pub=await cap.load_published("local",local)
    assert not cap.decide(pub,replace(CONTEXT,user_id=2),verified(pub)).can_reply
    assert not (await capabilities(1))["can_record"]
    async with local.begin() as db:
        current=await db.scalar(select(AdminConfig).where(AdminConfig.config_key==cap.CONFIG_KEY))
        current.is_active=False
    assert not (await capabilities(1))["can_record"]


@pytest.fixture
def local_all(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "local-docker:lxmfor")
    monkeypatch.setenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID", "")
    monkeypatch.setenv("CHAT_VOICE_LOCAL_PREVIEW_ALL", "1")


@pytest.mark.asyncio
async def test_local_all_eligible_only_no_release_evidence(local, local_all):
    for agent in ("Chrome/131 Safari/537", "iPhone Version/18 Mobile Safari/604",
                  "Android Chrome/129 Mobile", "MicroMessenger/8"):
        for uid in (1, 2):
            data = await capabilities(uid, agent)
            assert data["can_record"] and data["can_reply"] and data["config_version"] == 0
    assert not (await capabilities(2, "unknown"))["can_reply"]
    async with local.begin() as db:
        panel = await admin.panel(db, True)
        assert panel["local_preview"] == {"all": True} and panel["version"] == 0
        assert not panel["tested"] and not panel["eligible_styles"]
        assert all(panel["readiness"][t][s] for t in admin.TERMINALS for s in admin.SIDES)
        assert not await db.scalar(select(AdminConfig.id).where(AdminConfig.config_key.like("chat_voice%")))
    with pytest.raises(HTTPException) as exc:
        await capabilities(3)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_local_all_rechecks_scope_and_consent(local, local_all, monkeypatch):
    async def sqlite_now(db):
        return datetime.utcnow()
    monkeypatch.setattr(chat_voice_listening, "db_now", sqlite_now)
    pub = await cap.load_published("local", local)
    def current(**changes):
        ctx = replace(CONTEXT, user_id=2, **changes)
        return cap.decide(pub, ctx, cap.Verification("local", ctx.terminal))
    initial = current()
    assert initial.can_reply and not initial.styles and initial.tts.reference == "doubao_s2s"
    assert not current(mic_authorized=False).can_record and not current(notice_accepted=False).can_record
    assert not current(can_play=False).can_reply and not current(time_available=False).can_reply
    assert not current(h5_chat=False).can_record and not current(h5_chat=False).can_reply
    turn = SimpleNamespace(capability=initial, terminal=CONTEXT.terminal)
    attempt = SimpleNamespace(channel="h5", playback={"can_play": True, "terminal": CONTEXT.terminal})
    async with local.begin() as db:
        assert (await synthesis.current_capability(db, 2, turn, attempt)).can_reply
        monkeypatch.delenv("CHAT_VOICE_LOCAL_PREVIEW_ALL")
        monkeypatch.setenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID", "1")
        assert not (await synthesis.current_capability(db, 2, turn, attempt)).can_reply
    assert not current().can_record and not current().can_reply


@pytest.mark.asyncio
@pytest.mark.parametrize("key,value", [
    ("CHAT_VOICE_ENV", "production"), ("VOICE_ALLOW_INSECURE_LOCAL", "0"),
    ("MEMORY_RUNTIME_ENVIRONMENT_ID", ""), ("MEMORY_RUNTIME_ENVIRONMENT_ID", "production"),
    ("CHAT_VOICE_LOCAL_PREVIEW_ALL", "yes"), ("CHAT_VOICE_LOCAL_PREVIEW_USER_ID", "1"),
    ("CHAT_VOICE_PLAYBACK_SECRET", ""), ("DOUBAO_S2S_ACCESS_KEY", "")])
async def test_local_all_fails_closed(local, local_all, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    for uid in (1, 2):
        data = await capabilities(uid)
        assert not data["can_record"] and not data["can_reply"]


@pytest.mark.asyncio
@pytest.mark.parametrize("active", [True, False])
async def test_local_all_cannot_replace_a_publication_or_reactivate(local, local_all, monkeypatch, active):
    cfg = config() | {"environment":"local", "asr_ref":"doubao_s2s", "tts_ref":"doubao_s2s"}
    with monkeypatch.context() as setup:
        setup.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
        async with local.begin() as db:
            publication = row(cap.CONFIG_KEY, 1, cfg)
            publication.is_active = active
            db.add(publication)
    data = await capabilities(2)
    assert not data["can_record"] and not data["can_reply"]
