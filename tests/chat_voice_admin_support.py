"""隔离内存库，浏览器通过本地管道调用同一个 FastAPI 测试实例。"""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi import FastAPI, Request
import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY, get_default_voice_call_config
from backend.database import Base, get_db
from backend.models import User, ConversationLog, ChatVoiceMessage
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.admin_user import AdminUser
from backend.models.memory_config import MemoryConfigHead
from backend.models.agent_message import AgentMessage
from backend.models.chat_lifecycle import ChatGeneration, ChatMessageState, ChatLifecycleEffect, ChatSubmission
from backend.models import ChatGroupAttempt, ChatVoiceListening, ChatSendIntent, VoiceDraft
from backend.models import VoiceGrant, VoiceAudit, VoiceCleanup, VoiceAlert, VoiceUsage
from backend.models.chat_lifecycle import ChatGenerationMessage, ChatUserState, ChatResendQuota
from backend.routers.admin import chat_voice, users, prompt_mgmt
from backend.services import chat_voice_admin as svc
from backend.utils.admin_auth import get_current_admin
from tests.chat_voice_support import isolated_db
from tests.chat_voice_trial_fakes import trial_fakes
from tests.test_chat_voice_capabilities import PERSONA, PERSONA_HASH, row


@asynccontextmanager
async def admin_app(*, mysql=False, auth=False):
    async with isolated_db(mysql=mysql) as engine:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[
                x.__table__ for x in (User, ConversationLog, ChatVoiceMessage, svc.AdminConfig, AdminOperationLog,
                                      AgentMessage, ChatGeneration, ChatMessageState, ChatLifecycleEffect, ChatSubmission, AdminUser, MemoryConfigHead,
                                      ChatGroupAttempt, ChatVoiceListening, ChatSendIntent, VoiceDraft, ChatGenerationMessage,
                                      ChatUserState, ChatResendQuota, VoiceGrant, VoiceAudit, VoiceCleanup, VoiceAlert, VoiceUsage)]))
        maker = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        voice = get_default_voice_call_config(dict(config_key="persona", version=2, content_sha256=PERSONA_HASH))
        voice["voice"].update(voice_id="S_synthetic", voice_version="test", speech_rate=10)
        async with maker.begin() as db:
            db.add_all([row("persona", 2, PERSONA), row(VOICE_CALL_CONFIG_KEY, 6, voice),
                        row("step5_5_enabled", 1, '{"enabled":true}'),
                        User(id=1, username="one", password_hash="test"),
                        User(id=2, username="two", password_hash="test", is_banned=True)])
        async def connection():
            async with maker() as db:
                yield db
                await db.commit()

        async def identity(request: Request):
            role = request.headers.get("authorization", "").removeprefix("Bearer ")
            if role=="peer":
                return SimpleNamespace(role="super_admin", username="review3", id=3, is_active=True)
            return SimpleNamespace(role=role, username=role, id=1 if role=="super_admin" else 2, is_active=True)

        app = FastAPI()
        app.include_router(chat_voice.router, prefix="/api/admin/chat-voice")
        app.include_router(users.router, prefix="/api/admin")
        app.include_router(prompt_mgmt.router, prefix="/api/admin")
        if not auth:
            app.dependency_overrides[get_current_admin] = identity
        app.dependency_overrides[get_db] = connection
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            yield client, maker


async def provide_proofs(maker, *, terminals=svc.TERMINALS):
    from backend.services import chat_voice_acceptance as acceptance
    from backend.services.chat_voice_capabilities import Scope
    async with maker.begin() as db:
        pub = (await svc.state(db)).candidate
        a, b = [svc.service_key(pub, side) for side in svc.SIDES]
        await svc.record(db, a, {"passed": True}, "fixture")
        await svc.record(db, b, {"standard": True, "styles":{"gentle":True}}, "fixture")
        actor = SimpleNamespace(id=1, username="fixture", role="super_admin", is_active=True, is_locked=False)
        for t in terminals:
            for side in svc.SIDES:
                target = await acceptance.target(db,t,side)
                await acceptance.register(db,actor,target,report_sha256=svc.digest(["fixture",t,side]),
                                          scope=Scope(mode="all"),checks=acceptance.REQUIRED[side],
                                          styles={"gentle"} if side=="reply" else set())


async def bridge():
    from backend.services import admin_config_service as cfg
    from unittest.mock import AsyncMock
    cache = AsyncMock()
    cache.get.return_value = None
    cfg.get_redis = AsyncMock(return_value=cache)
    cfg.log_operation = AsyncMock()
    os.environ.update(MEMORY_RUNTIME_ENVIRONMENT_ID="", CHAT_VOICE_ENV="test")
    for name in ("ASR", "TTS"):
        os.environ["DOUBAO_CHAT_"+name+"_APP_ID"] = "test"
        os.environ["DOUBAO_CHAT_"+name+"_ACCESS_KEY"] = "test-credential"
    async with admin_app() as (client, maker):
        if os.getenv("CHAT_MANUAL_BRIDGE") == "1":
            # 独立子进程内模拟线上 V2 和用户保存的微信 R1，不访问真实存储及服务。
            from pytest import MonkeyPatch
            from tests.test_chat_voice_manual_release import seed_pending, release, edit, WINDOW
            patch = MonkeyPatch()
            client.headers["Authorization"] = "Bearer super_admin"
            await seed_pending(client, maker, patch)
            await release(client)
            patch.delenv(WINDOW)
            await edit(client, {("wechat", side): "all" for side in ("recording", "reply")})
        else:
            await provide_proofs(maker, terminals=["desktop_chrome"])
        if os.getenv("CHAT_OPS_BRIDGE"):
            from tests.chat_ops_support import seed
            from backend.services.chat_voice_storage import VoiceStorage
            await seed(maker)
            from tests.test_chat_voice_storage import Bucket
            from tests.chat_voice_support import resource
            from backend.services import chat_voice_alerts as alerts, chat_voice_cleanup as cleanup
            from backend.services.chat_voice_storage import revoke
            from uuid import uuid4
            store=VoiceStorage(Bucket(),"test")
            VoiceStorage.configured=lambda env:store
            store.bucket.fail_delete=True
            for mid in (5,6):
                f=store.upload("user",b"local")
                async with maker.begin() as db:
                    m=ConversationLog(id=mid,user_id=2,role="user",content="测试",message_type="voice",sort_seq=mid)
                    db.add(m)
                    await db.flush()
                    db.add(resource(m,audio_id=f.audio_id,object_key=f.object_key,byte_size=f.byte_size,sha256=f.sha256))
                    await db.flush()
                    await revoke(db,2,f.audio_id)
                    await alerts.note(db,"missing",str(uuid4()))
                await cleanup.sweep(maker,storage=store)
            store.bucket.fail_delete=False
            VoiceStorage.read = lambda self,ref,interval:b"local fixture"
        if os.environ.get("CHAT_PROMPT_BRIDGE")=="1":
            from backend.services.prompt_builder import SYSTEM_PROMPT_TEXT
            async with maker.begin() as db:
                db.add(row("step5_system_prompt",1,{"content":SYSTEM_PROMPT_TEXT}))
        for line in sys.stdin:
            req = json.loads(line)
            if req["path"].startswith("/admin/"):
                base = Path("admin").resolve()
                path = (base / req["path"].split("?")[0][7:]).resolve()
                assert path.is_relative_to(base) and path.suffix in (".js", ".html", ".css")
                response = dict(status=200, body=path.read_text())
            else:
                r = await client.request(req["method"], req["path"], content=req["body"],
                                         headers={"Authorization": req["auth"], "Content-Type":"application/json",
                                                  "X-Chat-Admin-Ticket":req.get("ticket","")})
                response = dict(status=r.status_code, body=r.text)
            print("BRIDGE" + json.dumps(response), flush=True)


if __name__ == "__main__":
    with trial_fakes():
        asyncio.run(bridge())
