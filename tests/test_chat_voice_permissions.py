from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from backend.models import ConversationLog
from backend.routers.admin import prompt_mgmt, users
from backend.services.chat_voice_permissions import (
    OPERATIONS, can_grant, can_play, can_retry_cleanup, gate,
)
from tests.chat_voice_support import resource
from tests.test_chat_voice_admin import ROLES, studio, credentials

# 列顺序为超管、技术运维、AI 训练员、运营管理员、观察者。
MATRIX = {
    "records":"11011",
    "summary":"11111", "configuration":"11000", "prompt_preview":"10101", "prompt_edit":"10100",
    "polish":"10100", "conversation":"10011", "faults":"11001", "playback":"10000",
    "preauthorization":"10000", "alarm":"11000", "retry_cleanup":"11000",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("operation", list(MATRIX))
async def test_roles(role, operation):
    assert set(MATRIX) == set(OPERATIONS)
    admin=SimpleNamespace(role=role, id=1, is_active=True)
    check=gate(operation).dependency
    if MATRIX[operation][ROLES.index(role)]=="1":
        assert await check(admin) is admin
    else:
        with pytest.raises(HTTPException) as err:
            await check(admin)
        assert err.value.status_code==403
    if operation=="playback":
        flags=dict(listed=True,reason_valid=True,audit_ready=True,authorized_item=True)
        assert can_play(admin,**flags)==(role=="super_admin")
        for key in flags:
            assert not can_play(admin,**(flags|{key:False}))
    if operation=="preauthorization":
        target=SimpleNamespace(role="super_admin",id=2,is_active=True)
        assert can_grant(admin,target)==(role=="super_admin")
        assert not can_grant(admin,admin)
        target.is_active=False
        assert not can_grant(admin,target)
        assert not can_grant(target,admin)
    if operation=="retry_cleanup":
        assert can_retry_cleanup(admin,authorized=True,failed=True)==(role in ("super_admin","tech_ops"))
        assert not can_retry_cleanup(admin,authorized=False,failed=True)
        assert not can_retry_cleanup(admin,authorized=True,failed=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ROLES)
async def test_switch_and_prompt_routes(studio,role,monkeypatch):
    client, _ = studio
    client.headers["Authorization"]="Bearer "+role
    assert set(users._USER_BUSINESS_READ_ROLES)==set(OPERATIONS["conversation"])
    assert set(prompt_mgmt._WRITE_ROLES)==set(OPERATIONS["prompt_edit"])
    assert set(prompt_mgmt._READ_ROLES)==set(OPERATIONS["prompt_preview"])
    service=prompt_mgmt.admin_config_service
    calls=[]
    for name,value in [("get_active_config_detail",None),("get_draft",{"config_value":False}),
                       ("publish_config",{}),("rollback_config",{})]:
        mock=AsyncMock(return_value=value)
        calls.append(mock)
        monkeypatch.setattr(service,name,mock)
    path="/api/admin/prompt/step5-5-switch"
    r=await client.get(path)
    assert r.status_code==(200 if role in ("super_admin","ai_trainer","observer") else 403)
    for mock in calls:
        mock.reset_mock()
    allowed=role in ("super_admin","ai_trainer")
    for suffix,body in [("/publish",{"test_passed":True}),("/rollback",{"version":1})]:
        r=await client.post(path+suffix,json={"confirm_text":"CONFIRM",**body})
        assert r.status_code==(200 if allowed else 403)
    assert calls[2].await_count==calls[3].await_count==int(allowed)
    if not allowed:
        assert not any(mock.await_count for mock in calls)
        for suffix in ("step5/publish","step5/rollback","step5-5/publish","test"):
            assert (await client.post("/api/admin/prompt/"+suffix,json={})).status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize("role",ROLES)
async def test_voice_timeline_no_audio(studio,role):
    client, maker=studio
    client.headers["Authorization"]="Bearer "+role
    async with maker.begin() as db:
        rows=[ConversationLog(user_id=1,sort_seq=i,role="assistant" if i==1 else "user",round_id="r1",
                              content=text, message_type="text" if i==4 else "voice")
              for i,text in enumerate(["转写","最终合成稿","撤销正文","缺失正文","普通文字"])]
        db.add_all(rows)
        await db.flush()
        meta=resource(rows[0])
        db.add_all([meta, resource(rows[1]),resource(rows[2],availability="revoked",cleanup_status="pending")])
    response=await client.get("/api/admin/users/1/conversations")
    for hidden in ("撤销正文","缺失正文",meta.audio_id,"audio_id","object_key","url","mp3"):
        assert hidden not in response.text
    if role in ("super_admin","ops_admin","observer"):
        result=response.json()["data"]["list"]
        assert [x["content"] for x in result]==["转写","最终合成稿",None,None,"普通文字"]
        assert [x["voice_status"] for x in result]==["available","available","revoked","missing",None]
        assert result[0]["duration_ms"]==6000 and result[0]["round_id"]=="r1"
        assert result[4]["message_type"]=="text"
    else:
        assert response.status_code==403 and "转写" not in response.text
