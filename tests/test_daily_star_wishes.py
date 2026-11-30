import json
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from backend.models.admin_config import AdminConfig
from backend.models.daily_star import StarAudit, StarTaskAttempt
from backend.models.daily_star_private import StarWishReceipt
from backend.services import daily_star_runtime as rt
from tests.daily_star_fixtures import auth, star_client, star_store

pytestmark = pytest.mark.asyncio
URL = "/api/daily-star/me/wishes"
SECRET = "测试数据·只给自己的私密愿望"
REFLECT = "测试数据·只在本人的感想里"


async def add(client, uid=21, **kw):
    body = {"account_id": uid, "generation": 0, "request_id": str(uuid4()), "body": SECRET, **kw}
    return (await client.post(URL, json=body, headers=auth(uid))).json()


async def act(client, wish, action, uid=21, **kw):
    body = {
        "account_id": uid,
        "generation": 0,
        "request_id": str(uuid4()),
        "version": wish["version"],
        "action": action,
        **kw,
    }
    return (await client.post(URL + "/" + str(wish["id"]), json=body, headers=auth(uid))).json()


async def test_state_machine_conflict_archiving_both_states_and_privacy(star_client, star_store, caplog):
    sessions, _ = star_store
    async with sessions.begin() as db:
        db.add(
            AdminConfig(
                config_key="daily_star_blessing",
                config_value=json.dumps(
                    {"kind": "blessing", "approved": True, "text": "测试数据·小梦收到啦"}
                ),
                is_active=True,
                is_draft=False,
            )
        )
    listing = lambda: (star_client.get(URL, headers=auth(21)))
    assert (await listing()).json()["data"]["total"] == 0
    first = await add(star_client)
    assert first["data"]["blessing"] == "测试数据·小梦收到啦"
    w = first["data"]["wish"]
    for action in ("archive", "restore"):
        w = (await act(star_client, w, action))["data"]["wish"]
    w = (await act(star_client, w, "edit", category="成长", body=SECRET + "呀"))["data"]["wish"]
    old = w
    w = (await act(star_client, w, "realize", reflection=REFLECT))["data"]["wish"]
    conflict = await act(star_client, old, "edit", body="改写")
    assert conflict["code"] == 10901 and conflict["data"] == {
        "id": w["id"],
        "status": "realized",
        "archived": False,
        "version": w["version"],
    }
    realized = w["realized_at"]
    w = (await act(star_client, w, "archive"))["data"]["wish"]
    assert (await listing()).json()["data"]["summary"] == {"pending": 0, "realized": 0}
    w = (await act(star_client, w, "restore"))["data"]["wish"]
    assert (
        w["status"] == "realized"
        and w["realized_at"] == realized
        and w["reflection"] == REFLECT
        and w["created_at"] == old["created_at"]
    )
    assert (await act(star_client, w, "undo"))["code"] != 0
    w = (await act(star_client, w, "undo", confirmed=True))["data"]["wish"]
    assert w["status"] == "pending" and w["reflection"] is None and w["realized_at"] is None
    assert (await act(star_client, w, "delete", confirmed=True))["data"]["deleted"]
    assert (await star_client.get(URL + "/" + str(w["id"]), headers=auth(21))).json()["code"] != 0
    assert SECRET not in caplog.text and REFLECT not in caplog.text
    async with sessions() as db:
        assert (
            await db.scalar(select(func.count()).select_from(StarAudit))
            == await db.scalar(select(func.count()).select_from(StarTaskAttempt))
            == 0
        )
        receipts = (await db.execute(select(StarWishReceipt.__table__))).all()
        assert SECRET not in str(receipts) and REFLECT not in str(receipts)


async def test_rate_paging_replay_and_owner_pause(star_client, star_store):
    assert (await add(star_client, body="   "))["code"] == 10903
    invalid = await star_client.post(URL, json={"body": SECRET, "category": REFLECT}, headers=auth(21))
    assert invalid.status_code == 422 and SECRET not in invalid.text and REFLECT not in invalid.text
    rid = str(uuid4())
    w = (await add(star_client, request_id=rid))["data"]["wish"]
    for _ in range(9):
        assert (await add(star_client))["code"] == 0
    assert (await add(star_client))["code"] == 10904
    assert (await add(star_client, request_id=rid))["data"]["wish"]["id"] == w["id"]
    other = await star_client.get(URL + "/" + str(w["id"]), headers=auth(22))
    assert (
        other.json()["code"] == 10902
        and (await act(star_client, w, "delete", 22, confirmed=True))["code"] == 10902
    )
    p = (await star_client.get(URL, params={"page": 2, "page_size": 3}, headers=auth(21))).json()["data"]
    assert len(p["list"]) == 3 and p["total"] == 10 and [r["id"] for r in p["list"]] == [7, 6, 5]
    w = (await act(star_client, w, "archive"))["data"]["wish"]
    sessions, _ = star_store
    async with sessions.begin() as db:
        (
            await db.scalar(select(AdminConfig).where(AdminConfig.config_key == rt.SWITCH_KEY))
        ).config_value = json.dumps({"enabled": True})
    assert (await star_client.get(URL, params={"scope": "archived"}, headers=auth(21))).json()["data"][
        "total"
    ] == 1
    assert (await star_client.get(URL + "/" + str(w["id"]), headers=auth(21))).json()["code"] == 0
    assert (await act(star_client, w, "restore"))["code"] == 10900 and (await add(star_client))[
        "code"
    ] == 10900
    assert (await act(star_client, w, "delete"))["code"] == 10903
    assert (await act(star_client, w, "delete", confirmed=True))["code"] == 0
