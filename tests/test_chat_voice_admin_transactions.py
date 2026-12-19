"""真实管理员依赖，内存库与可选的本机临时 MySQL。"""
import asyncio
import os

import pytest

from backend.utils.admin_auth import create_admin_token
from tests.chat_voice_admin_support import admin_app, AdminUser, provide_proofs
from tests.chat_voice_trial_fakes import trial_fakes
from tests.test_chat_voice_admin import API, BASE, settings, credentials


@pytest.mark.asyncio
async def test_observer_rejected_after_identity_check(monkeypatch, credentials):
    monkeypatch.setenv("CHAT_VOICE_ENV","test")
    monkeypatch.setattr("backend.utils.admin_auth.get_admin_jwt_secret", lambda: "temporary-local-test-only-"*2)
    async with admin_app(auth=True) as (client,maker):
        with trial_fakes() as (calls,_):
            async with maker.begin() as db:
                db.add(AdminUser(id=10,username="reader",role="observer",password_hash="synthetic",token_version=2))
            path="/api/admin/chat-voice/service/compare"
            for version,expected in [(1,401),(2,403)]:
                token=create_admin_token(10,"observer",version)
                client.headers["Authorization"]="Bearer "+token
                assert (await client.post(path,json={})).status_code==expected
            assert (await client.get(API)).status_code==200
            async with maker.begin() as db:
                (await db.get(AdminUser,10)).is_locked=True
            assert (await client.post(path,json={})).status_code==401
            assert not calls


if os.getenv("CHAT_VOICE_MYSQL")=="1":
    @pytest.mark.asyncio
    async def test_mysql_competing_admin_transactions(monkeypatch, credentials):
        monkeypatch.setenv("CHAT_VOICE_ENV","test")
        monkeypatch.setattr("backend.utils.admin_auth.get_admin_jwt_secret", lambda: "temporary-local-test-only-"*2)
        async with admin_app(mysql=True,auth=True) as (client,maker):
            roles=[(10,"super_admin"),(20,"tech_ops")]
            async with maker.begin() as db:
                for i,role in roles:
                    db.add(AdminUser(id=i,username=role,role=role,password_hash="synthetic"))
            await provide_proofs(maker)
            headers=[{"Authorization":"Bearer "+create_admin_token(i,role,0)} for i,role in roles]

            async def contend(action,extra):
                results=await asyncio.gather(*(client.post(API+"/"+action,json=BASE|extra,headers=h) for h in headers))
                assert sorted(r.json()["code"] for r in results)==[0,20072]

            await contend("draft",{"config":settings()})
            test=(await client.post(API+"/test",json=BASE|{"revision":1},headers=headers[0])).json()
            assert test["data"]["passed"]
            await contend("publish",{"revision":1,"confirm":"CONFIRM"})
            live=(await client.get(API,headers=headers[1])).json()["data"]
            assert live["version"]==1 and not live["revision"]
            assert live["current"]["terminals"]["desktop_chrome"]["reply"]["mode"]=="all"
