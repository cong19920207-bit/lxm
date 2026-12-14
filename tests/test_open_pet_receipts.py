"""OpenAPI recovery must preserve the original request key and the latest locked state."""
import json
from datetime import timedelta

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from backend.schemas.open_pet import InteractionReceipt
from backend.services import pet_interactions, pet_joint_service, pet_photos
from tests.test_pet_migration import migration
from tests.open_pet_fixtures import BASE, adopt, adopted, api, overlapping_requests, sessions

pytestmark = pytest.mark.asyncio


async def test_blank_request_keys_rejected_on_both_lookups_and_writes(api):
    await adopt(api)
    client = api.client
    blank = {"request_key": "   "}
    for response in (
        await client.get(BASE + "/interaction-requests", params=blank),
        await client.get(BASE + "/interaction-requests/%20%20%20"),
        await client.post(BASE + "/interactions", json={"kind": "touch", **blank}),
        await client.post(BASE + "/feed", json=blank),
    ):
        assert response.json()["code"] == 20301
        assert response.json()["data"]["reason"] == "invalid_request_key"


async def read_receipt(api, key, kind):
    lookup = await api.client.get(BASE + "/interaction-requests", params={"request_key": key})
    data = lookup.json()["data"]
    assert data["kind"] == kind
    by_id = await api.client.get(BASE + "/interactions/" + data["id"])
    for receipt in (data, by_id.json()["data"]):
        InteractionReceipt.model_validate_json(json.dumps(receipt), strict=True, extra="forbid")
        assert receipt["payload"] == data["payload"] and receipt["result"] == data["result"]
    return data


async def test_h5_joint_ball_receipt_contract(api):
    await adopt(api)
    now = api.clock.now
    async with api.sessions.begin() as db:
        invite = await pet_joint_service.invite(db, 1, request_key="ball", now=now)
    assert (await read_receipt(api, "ball", "joint_ball"))["state"] == "invited"
    async with api.sessions.begin() as db:
        await pet_joint_service.accept(db, 1, invite["id"], resources_ready=True, now=now)
        await pet_joint_service.player_pass(db, 1, invite["id"], now=now)
        await pet_joint_service.resolve(db, 1, invite["id"], now=now)
    receipt = await read_receipt(api, "ball", "joint_ball")
    assert receipt["payload"]["progress"] == 3
    assert receipt["result"]["steps"] == receipt["payload"]["steps"]
    assert receipt["result"]["xiaomeng_event_id"] == receipt["payload"]["xiaomeng_event_id"]


async def test_h5_photo_receipt_contract(api, monkeypatch):
    from tests.open_pet_fixtures import snapshot, store

    monkeypatch.setattr(pet_photos, "storage", store)
    await adopt(api)
    now = api.clock.now
    async with api.sessions.begin() as db:
        photo = await pet_photos.start(db, 1, request_key="pic", resources_ready=True, now=now)
        await pet_photos.prepare(db, 1, photo["id"], now=now)
    assert (await read_receipt(api, "pic", "photo"))["payload"]["captured"] is False
    await pet_photos.capture(api.sessions, 1, photo["id"], snapshot=snapshot(photo["pet"]),
                             resources_ready=True, now=now)
    async with api.sessions.begin() as db:
        await pet_photos.archive(db, 1, photo["id"], resources_ready=True, now=now)
    receipt = await read_receipt(api, "pic", "photo")
    assert receipt["result"]["image_sha256"] == receipt["payload"]["image"]["sha256"]
    assert receipt["payload"]["resources"]["photo_asset_id"] == photo["id"]


async def test_h5_growth_prompt_receipt_contract(api):
    await adopt(api)
    api.clock.now += timedelta(days=200)
    async with api.sessions.begin() as db:
        assert (await pet_photos.claim_growth_prompt(db, 1, now=api.clock.now))["stage"] == "adult"
    receipt = await read_receipt(api, "growth-prompt:adult", "growth_prompt")
    assert receipt["state"] == "shown" and receipt["payload"]["stage"] == "adult"


async def test_request_keys_preserve_trailing_spaces_in_both_directions(api):
    await adopt(api)
    client = api.client
    keys = ["小狗 a/+?", "小狗 a/+? ", "小狗 a/+?  "]
    ids = []
    for key in keys:
        lookup = await client.get(BASE + "/interaction-requests", params={"request_key": key})
        assert lookup.json()["code"] == 0 and lookup.json()["data"] is None
        body = {"kind": "touch", "request_key": key}
        started = (await client.post(BASE + "/interactions", json=body)).json()["data"]
        assert started["state"] == "pending" and started["id"] not in ids
        ids.append(started["id"])
        finish = BASE + "/interactions/" + started["id"] + "/finish"
        assert (await client.post(finish, json={"cancel": True})).json()["data"]["state"] == "cancelled"
    for key, ident in zip(keys, ids):
        result = await client.get(BASE + "/interaction-requests", params={"request_key": key})
        assert result.json()["data"]["id"] == ident
        replay = await client.post(BASE + "/interactions", json={"kind": "touch", "request_key": key})
        assert replay.json()["data"]["id"] == ident
        assert (await client.post(BASE + "/feed", json={"request_key": key})).json()["code"] == 20303


async def test_current_read_after_waiting_for_finish(sessions, monkeypatch):
    if sessions.kw["bind"].dialect.name != "mysql":
        pytest.skip("requires disposable MySQL REPEATABLE READ")
    _, now = await adopted(sessions)
    monkeypatch.setattr(pet_interactions, "now_utc", lambda: now + timedelta(seconds=2))
    async with sessions.begin() as db:
        attempt = await pet_interactions.start(
            db, 1, kind="touch", request_key="watch", completion_mode="programmatic", now=now
        )

    async def finish(db):
        return await pet_interactions.finish(db, 1, attempt["id"], completion_mode="programmatic")

    async def recover(db):
        return await pet_interactions.query_request(db, 1, "watch")

    completed, read = await overlapping_requests(sessions, finish, recover)
    assert completed["state"] == read["state"] == "done"
    assert read["event_id"] == completed["event_id"] and read["result"]["completed"] is True
    assert read["pet"]["availability"]["touch"]["allowed"] is True


async def test_upgrade_preserves_old_keys_and_refuses_lossy_downgrade(sessions):
    engine = sessions.kw["bind"]
    if engine.dialect.name != "mysql":
        pytest.skip("requires disposable MySQL with real collation rules")
    module = migration("v10x_pet_request_key.py")

    def migrate(conn, step):
        with Operations.context(MigrationContext.configure(conn)):
            step()

    _, now = await adopted(sessions)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, module.downgrade)
    async with sessions.begin() as db:
        old = await pet_interactions.feed(db, 1, request_key="a ", now=now)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, module.upgrade)
        assert await conn.scalar(text("SELECT HEX(request_key) FROM pet_interaction WHERE kind='feed'")) == "6120"
    async with sessions.begin() as db:
        assert (await pet_interactions.query_request(db, 1, "a "))["id"] == old["id"]
        assert await pet_interactions.query_request(db, 1, "a") is None
        new = await pet_interactions.feed(db, 1, request_key="a", now=now)
        assert new["id"] != old["id"]
    async with engine.begin() as conn:
        with pytest.raises(RuntimeError, match="request_key"):
            await conn.run_sync(migrate, module.downgrade)
        assert await conn.scalar(text("SELECT COUNT(*) FROM pet_interaction WHERE kind='feed'")) == 2
