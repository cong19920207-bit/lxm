"""Isolated account-key, call ownership and transport checks. No live model or account."""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from backend import redis_client
from backend.database import Base, get_db
from backend.main import app
from backend.models.agent_message import AgentMessage
from backend.models.conversation_log import ConversationLog
from backend.models.realtime_voice import (
    VoiceCall, VoiceCallCreateIdempotency, VoiceCrisisRecord, VoiceUsageLedger,
)
from backend.models.relationship import Relationship
from backend.models.relationship_growth_log import RelationshipGrowthLog
from backend.models.user import User
from backend.models.user_api_key import UserApiKey
from backend.routers import realtime_voice as voice
from backend.services import relationship_service
from backend.services.open_api_key_service import upsert_api_key
from backend.services.realtime_voice_create_service import VoiceCreateService
from backend.services.realtime_voice_quota_service import ConnectedMeter, VoiceQuotaService
from backend.services.realtime_voice_runtime_config_service import RealtimeVoiceRuntimeConfigService
from backend.services.realtime_voice_ticket_service import VoiceTicketCodec
from backend.utils import auth_middleware, jwt_handler, open_api_auth
from tests.open_mysql_fixtures import mysql_sessions
from tests.test_realtime_voice_step009_ops import StateCache, add_call, storage
from tests.test_realtime_voice_step010_create import Leases, Loader
from tests.test_realtime_voice_step019_reconnect import Owner, coordinator
from tests.test_realtime_voice_step028_jobs import add_turn

pytestmark = pytest.mark.asyncio
REL = "/api/open/v1/relationship"
VOICE = "/api/open/v1/voice"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setenv("OPEN_API_PEPPER", "isolated-open-voice-pepper-32-characters")
    monkeypatch.setattr(jwt_handler, "get_jwt_secret", lambda: "isolated-test-signing-key-32-characters")
    monkeypatch.setattr(app.state.proxy_discovery, "refresh", AsyncMock(return_value={
        "instance": "fixture", "generation": 1, "trusted_addresses": [],
    }))


@pytest_asyncio.fixture
async def api(storage, monkeypatch):
    async with open_clients(storage, monkeypatch) as clients:
        yield clients


@asynccontextmanager
async def open_clients(storage, monkeypatch):
    tables = (UserApiKey, VoiceCallCreateIdempotency, ConversationLog, AgentMessage)
    async with storage.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[m.__table__ for m in tables])
    keys = {}
    async with storage.begin() as db:
        db.add(User(id=2, username="other", password_hash="unused"))
        await db.flush()
        for uid in (1, 2):
            key, _, _ = await upsert_api_key(db, uid, 1)
            keys[uid] = {"Authorization": "Bearer " + key}

    async def database():
        async with storage() as db:
            yield db
            await db.commit()

    cache = StateCache()
    for module in (redis_client, auth_middleware, open_api_auth, relationship_service, voice):
        monkeypatch.setattr(module, "get_redis", AsyncMock(return_value=cache))
    loader = Loader()
    config = loader.bundle.value
    config["quota"]["daily_free_seconds"] = 301
    config["growth"]["daily_limit_points"] = 55
    bundle = SimpleNamespace(
        config=SimpleNamespace(payload=config),
        build_snapshot=lambda **kw: SimpleNamespace(config_snapshot={"resolved_config": config}),
    )
    monkeypatch.setattr(RealtimeVoiceRuntimeConfigService, "load_bundle", AsyncMock(return_value=bundle))
    service = VoiceCreateService(
        loader=loader, cache=cache, leases=Leases(), ticket_codec=VoiceTicketCodec(b"t"*32),
        provider_preflight=AsyncMock(return_value=True),
    )
    monkeypatch.setattr(voice, "async_session_maker", storage)
    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    monkeypatch.setitem(app.dependency_overrides, voice.get_create_service, lambda: service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://fixture") as client:
        yield SimpleNamespace(
            client=client, db=storage, cache=cache, service=service, owner=keys[1], other=keys[2],
            h5={"Authorization": "Bearer " + jwt_handler.create_token(1)},
        )


def success(response):
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["vary"] == "Authorization"
    payload = response.json()
    assert payload["code"] == 0 and payload["message"] == "success"
    return payload["data"]


async def test_keys_are_separate_from_h5_and_follow_account_rotation_and_ban(api):
    for path in (REL + "/status", VOICE + "/quota"):
        assert (await api.client.get(path, headers=api.h5)).status_code == 401
        assert (await api.client.get(path.replace("/open/v1", ""), headers=api.owner)).status_code == 401
        api.cache.data["user_banned:1"] = "1"
        assert (await api.client.get(path, headers=api.owner)).status_code == 401
        api.cache.data.clear()
    async with api.db.begin() as db:
        key, _, _ = await upsert_api_key(db, 1, 1)
    for path in (REL + "/status", VOICE + "/quota"):
        assert (await api.client.get(path, headers=api.owner)).status_code == 401
        success(await api.client.get(path, headers={"Authorization": "Bearer " + key}))


async def test_relationship_matches_h5_and_never_exports_profile_or_foreign_growth(api):
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    async with api.db.begin() as db:
        db.add(Relationship(user_id=1, level=1, growth_value=270, user_real_name="private-name"))
        db.add(Relationship(user_id=2, level=3, growth_value=3000))
        db.add(RelationshipGrowthLog(user_id=1, action_type="voice_call", points=5,
                                     source_type="voice_call", source_id="private-id", business_date=today))
        db.add(RelationshipGrowthLog(user_id=2, action_type="dialog", points=2))
        db.add(RelationshipGrowthLog(user_id=1, action_type="dialog", points=2,
                                     created_at=datetime.utcnow() - timedelta(days=9)))
    results = {}
    for suffix in ("/status", "/history", "/detail", "/growth-log"):
        response = await api.client.get(REL + suffix + "?user_id=2", headers=api.owner)
        results[suffix] = success(response)
        assert "private-" not in response.text
        h5 = await api.client.get("/api/relationship" + suffix, headers=api.h5)
        assert results[suffix] == h5.json()["data"]
    assert results["/status"]["growth_value"] == 270
    assert results["/detail"]["today_growth"]["today_voice_points"] == 5
    assert results["/detail"]["today_growth"]["today_voice_limit"] == 55
    assert results["/growth-log"]["total"] == 1
    assert results["/growth-log"]["list"][0]["action_type"] == "voice_call"
    assert success(await api.client.get(REL + "/status", headers=api.other))["next_threshold"] is None
    for params in ({"page": 0}, {"page_size": 51}):
        assert (await api.client.get(REL + "/growth-log", params=params, headers=api.owner)).status_code == 422


async def test_growth_log_out_of_range_preserves_window_and_count_for_both_clients(api):
    async with api.db.begin() as db:
        db.add(RelationshipGrowthLog(user_id=1, action_type="dialog", points=2))
    for prefix, headers in ((REL, api.owner), ("/api/relationship", api.h5)):
        url = prefix + "/growth-log"
        first = (await api.client.get(url, headers=headers)).json()["data"]
        assert first["total"] == len(first["list"]) == 1
        for page in (2, 10**18):
            response = await api.client.get(url, params={"page": page}, headers=headers)
            assert response.status_code == 200
            assert response.json()["data"] == {**first, "list": [], "page": page}


def dial():
    return {"device_id": str(uuid4()), "browser_supported": True, "microphone_granted": True}


async def test_voice_preflight_rejects_invalid_input_and_respects_master_switch(api):
    url = VOICE + "/calls"
    headers = {**api.owner, "Idempotency-Key": str(uuid4())}
    assert (await api.client.post(url, headers=api.owner, json=dial())).status_code == 422
    for bad in ({"user_id": 2}, {"duration_seconds": 90}, {"browser_supported": 1},
                {"device_id": "invalid"}, {"source": "admin"}):
        assert (await api.client.post(url, headers=headers, json={**dial(), **bad})).status_code == 422
    for reason in ("microphone_denied", "disabled", "provider_unavailable"):
        api.service.loader.bundle.master_switch_enabled = reason != "disabled"
        api.service.provider_preflight.return_value = reason != "provider_unavailable"
        body = {**dial(), "microphone_granted": reason != "microphone_denied"}
        response = await api.client.post(url, headers=headers, json=body)
        assert response.status_code == (503 if reason == "provider_unavailable" else 409)
        assert response.headers["cache-control"] == "private, no-store"
        assert response.json()["data"] == {"block_reason": reason}
    async with api.db() as db:
        assert await db.scalar(select(func.count()).select_from(VoiceCall)) == 0


async def test_dial_replay_across_clients_foreign_controls_and_conditional_cancel(api):
    assert success(await api.client.get(VOICE + "/quota", headers=api.owner)) == {"remaining_seconds": 301}
    url = VOICE + "/calls"
    attempt = {"Idempotency-Key": str(uuid4())}
    headers, body = {**api.owner, **attempt}, dial()
    created = success(await api.client.post(url, headers=headers, json=body))
    assert created["status"] == "deciding" and created["call_ticket"]
    assert success(await api.client.post(url, headers=headers, json=body)) == created
    h5 = await api.client.post("/api/voice/calls", headers={**api.h5, **attempt}, json={**body, "source": "home"})
    assert h5.json()["data"] == created
    conflict = await api.client.post(url, headers=headers, json=dial())
    assert conflict.status_code == 409 and conflict.json()["data"]["block_reason"] == "IDEMPOTENCY_KEY_REUSED"
    path = url + "/" + created["call_id"]
    status = success(await api.client.get(path, headers=api.owner))
    assert status["status"] == "deciding" and "call_ticket" not in status
    for suffix, method, json in (("", "get", None), ("/end", "post", None),
                                 ("/reconnect", "post", {"device_id": body["device_id"]})):
        response = await api.client.request(method, path + suffix, headers=api.other, json=json)
        assert response.status_code == 404 and response.json() == {"detail": "通话不存在"}
    cancel = path + "/end?only_if_unconnected=true"
    success(await api.client.post(cancel, headers=api.owner))
    assert not success(await api.client.post(cancel, headers=api.owner))["changed"]
    assert success(await api.client.get(path, headers=api.owner))["status"] == "cancelled"
    assert not success(await api.client.get(url, headers=api.owner))["items"]
    async with api.db() as db:
        assert await db.scalar(select(func.count()).select_from(VoiceCall)) == 1
        assert await db.scalar(select(func.count()).select_from(VoiceUsageLedger)) == 0


async def prepare_connected_call(api):
    call_id = await add_call(api.db, "connected", api.cache)
    await add_turn(api.db, call_id)
    # The server observed 65 connected seconds and one eligible turn. The
    # caller supplies neither the seconds nor the relationship reward.
    meter = ConnectedMeter(call_id, 1, 301, 30)
    quota = VoiceQuotaService()
    # Stay within one Beijing quota day, even if the test runs at midnight.
    now = datetime.now(timezone.utc).replace(hour=4, minute=0, second=0, microsecond=0)
    async with api.db.begin() as db:
        db.add(Relationship(user_id=1, level=0, growth_value=195))
        await quota.observe(db, meter, connected=True, monotonic=0, now=now - timedelta(seconds=65))
        await quota.observe(db, meter, connected=False, monotonic=65, now=now)
    api.cache.data["voice:quota:" + call_id] = json.dumps(asdict(meter))
    return call_id


async def test_connected_cancel_refused_manual_end_settles_once_and_creates_one_card(api):
    call_id = await prepare_connected_call(api)
    path = VOICE + "/calls/" + call_id + "/end"
    assert (await api.client.post(path + "?only_if_unconnected=true", headers=api.owner)).status_code == 409
    assert success(await api.client.post(path, headers=api.owner))["changed"] is True
    assert success(await api.client.post(path, headers=api.owner))["changed"] is False
    cards = success(await api.client.get(VOICE + "/calls", headers=api.owner))
    assert [(r["call_id"], r["call_status"]) for r in cards["items"]] == [(call_id, "ended")]
    assert cards["items"][0]["duration_seconds"] == 65
    detail = success(await api.client.get(REL + "/detail", headers=api.owner))
    assert detail["today_growth"]["today_voice_points"] == 10
    assert detail["growth_info"]["current_growth"] == 205 and detail["level_info"]["level"] == 1
    h5 = await api.client.get("/api/relationship/detail", headers=api.h5)
    assert h5.json()["data"] == detail
    async with api.db() as db:
        assert await db.scalar(select(func.count()).select_from(VoiceUsageLedger)) == 1
        assert await db.scalar(select(func.sum(VoiceUsageLedger.duration_seconds))) == 65
        assert await db.scalar(select(func.count()).select_from(RelationshipGrowthLog)) == 1


@pytest.mark.skipif(os.getenv("RUN_M3_MYSQL_TESTS") != "1", reason="isolated MySQL opt-in")
async def test_mysql_detail_reads_same_voice_settlement_after_key_auth(mysql_sessions, monkeypatch):
    """End the call in a second transaction between Key lookup and the relationship lock."""
    async with mysql_sessions.begin() as db:
        assert await db.scalar(text("SELECT @@transaction_isolation")) == "REPEATABLE-READ"
        db.add(User(id=1, username="owner", password_hash="unused"))
    async with open_clients(mysql_sessions, monkeypatch) as case:
        call_id = await prepare_connected_call(case)
        end = VOICE + "/calls/" + call_id + "/end"
        # Warm last_used_at so Key validation does not commit the next read transaction.
        before = success(await case.client.get(REL + "/status", headers=case.owner))
        assert before["growth_value"] == 195
        authenticated, settled = asyncio.Event(), asyncio.Event()
        original = relationship_service.RelationshipService.get_relationship_detail

        async def after_auth(service, user_id):
            authenticated.set()
            await settled.wait()
            return await original(service, user_id)

        monkeypatch.setattr(relationship_service.RelationshipService, "get_relationship_detail", after_auth)
        async with asyncio.timeout(15), asyncio.TaskGroup() as group:
            request = group.create_task(case.client.get(REL + "/detail", headers=case.owner))
            await authenticated.wait()
            assert success(await case.client.post(end, headers=case.owner))["changed"]
            settled.set()
        detail = success(request.result())
        assert detail["level_info"]["level"] == 1
        assert detail["growth_info"]["current_growth"] == 205
        assert detail["today_growth"]["today_voice_points"] == 10
        assert detail["today_growth"]["today_total_points"] == 10
        assert [row["to_level"] for row in detail["level_history"]] == [1]
        assert detail == (await case.client.get("/api/relationship/detail", headers=case.h5)).json()["data"]
        far_page = success(await case.client.get(
            REL + "/growth-log", headers=case.owner, params={"page": 10**18, "page_size": 50},
        ))
        assert far_page["list"] == [] and far_page["total"] == 1 and far_page["page"] == 10**18


async def test_call_cards_isolate_owners_omit_deleted_filter_expired_and_preserve_old_timeline(api):
    now = datetime.utcnow()
    seq = 2**53 + 1  # Not exactly representable as a JavaScript Number.
    async with api.db.begin() as db:
        def card(offset, **overrides):
            fields = dict(call_id=str(uuid4()), user_id=1, initiated_by="user", status="ended",
                          ended_at=now, sort_seq=seq+offset, summary_status="ready", call_summary="private-hidden",
                          config_snapshot={"private-config": True}, capability_snapshot={},
                          transcript_retention_days=30, generated_retention_days=7)
            db.add(VoiceCall(**{**fields, **overrides}))
            return fields["call_id"]
        visible = card(0, call_summary="下次再聊")
        expired = card(-1, transcript_expires_at=now - timedelta(hours=1))
        missed = card(-2, status="missed", summary_status="not_applicable")
        deleted = card(1, deleted_at=now)
        fenced = card(2, deletion_fence_at=now)
        card(3, user_id=2)
        card(4, status="failed")
        card(5, summary_status="pending", sort_seq=None)
        db.add(VoiceCrisisRecord(call_id=visible, turn_index=1, direction="user", match_status="matched",
                                 is_persona_incident=False, matched_keyword="private-keyword",
                                 content_plaintext="private-content", expires_at=now+timedelta(hours=1)))
    url = VOICE + "/calls"
    first = await api.client.get(url + "?limit=1&user_id=2", headers=api.owner)
    page = success(first)
    assert page["next_cursor"] == str(seq) and page["has_more"]
    item, = page["items"]
    assert item["call_id"] == visible and item["call_summary"] == "下次再聊"
    assert set(item["crisis_resource"]) == {"resource", "banner", "expires_at"}
    rest = await api.client.get(url, headers=api.owner, params={"cursor": page["next_cursor"]})
    tail = success(rest)
    assert not tail["has_more"] and tail["next_cursor"] is None
    assert [(i["call_id"], i["call_summary"]) for i in tail["items"]] == [(expired, None), (missed, None)]
    assert "private-" not in first.text + rest.text
    for hidden in (deleted, fenced):
        assert (await api.client.get(url + "/" + hidden, headers=api.owner)).status_code == 404
    max_page = success(await api.client.get(url, headers=api.owner, params={"cursor": str(2**63 - 1)}))
    assert max_page["items"][0] == item
    for invalid in ("0", "01", "1.0", "-1", "+1", " 1", "1e2", "", str(2**63), "9" * 20):
        assert (await api.client.get(url, headers=api.owner, params={"cursor": invalid})).status_code == 422
    assert (await api.client.get(url, headers=api.owner, params={"limit": 51})).status_code == 422
    timeline = await api.client.get("/api/open/v1/chat/timeline", headers=api.owner)
    assert timeline.json()["data"] == {"items": [], "has_more": False, "next_cursor": None}


async def connect(path, ticket, device_id, *, origin="https://fixture", query=b"", on_send=None):
    """Exercise the registered WebSocket, including the upgrade headers and ticket guard."""
    protocols = ["voice.v1", "ticket." + ticket, "device." + device_id]
    scope = {
        "type": "websocket", "scheme": "wss", "server": ("fixture", 443), "client": ("127.0.0.1", 443),
        "path": path, "query_string": query, "subprotocols": protocols,
        "headers": [(b"host", b"fixture"), (b"origin", origin.encode()),
                    (b"sec-websocket-protocol", ", ".join(protocols).encode())],
    }
    send = AsyncMock(side_effect=on_send)
    async with asyncio.timeout(2):
        await app(scope, AsyncMock(return_value={"type": "websocket.connect"}), send)
    return [call.args[0] for call in send.await_args_list]


async def test_open_ticket_bound_to_origin_device_call_and_consumed_once_across_paths(api, monkeypatch):
    monkeypatch.setenv("VOICE_ALLOWED_ORIGINS", "")
    monkeypatch.setattr(voice, "ticket_codec_from_environment", lambda: api.service.ticket_codec)
    gateway = AsyncMock()
    monkeypatch.setattr(voice, "VoiceGatewaySession", lambda **kw: gateway)
    body = dial()
    headers = {**api.owner, "Idempotency-Key": str(uuid4())}
    url = VOICE + "/calls"
    result = success(await api.client.post(url, headers=headers, json=body))
    call_id, ticket, device = result["call_id"], result["call_ticket"], body["device_id"]
    path = url + "/" + call_id + "/stream"
    api.cache.data["voice:lease:user:1"] = call_id
    for rejected in (
        await connect(path, ticket, device, origin="https://other.invalid"),
        await connect(path, ticket, device, query=b"token=forbidden"),
        await connect(path, ticket, str(uuid4())),
        await connect(path.replace(call_id, str(uuid4())), ticket, device),
        await connect(path, "invalid", device),
    ):
        assert rejected[0]["type"] == "websocket.close" and rejected[0]["code"] == 4403
    gateway.run.assert_not_awaited()
    accepted = await connect(path, ticket, device)
    assert accepted[0]["type"] == "websocket.accept" and accepted[0]["subprotocol"] == "voice.v1"
    assert (await connect(path.replace("/open/v1", ""), ticket, device))[0]["code"] == 4403
    gateway.run.assert_awaited_once()
    replay = success(await api.client.post(url, headers=headers, json=body))
    assert replay["call_id"] == call_id and replay["call_ticket"] is None


@pytest_asyncio.fixture
async def reconnect_window(api, monkeypatch):
    monkeypatch.setenv("VOICE_ALLOWED_ORIGINS", "")
    call_id = await add_call(api.db, "reconnecting", api.cache)
    api.cache.data["voice:lease:user:1"] = call_id
    path = VOICE + "/calls/" + call_id + "/reconnect"
    owner = Owner()
    owner.call_id, owner.device_id = call_id, str(uuid4())
    body = {"device_id": owner.device_id}
    assert (await api.client.post(path, headers=api.owner, json=body)).status_code == 409
    reconnect = coordinator(owner)
    closed = asyncio.Event()
    closed.set()
    monkeypatch.setitem(voice.local_voice_calls, call_id, SimpleNamespace(reconnect=reconnect, closed_event=closed))
    await reconnect.begin(client_lost=True)
    try:
        yield path, reconnect, owner
    finally:
        reconnect.cancel()
        await asyncio.gather(reconnect.task, return_exceptions=True)


def assert_denied_before_upgrade(events):
    assert [e["type"] for e in events] == ["websocket.close"]
    assert events[0]["code"] == 4403


async def test_reconnect_requires_original_device_live_owner_and_fresh_ticket(api, reconnect_window):
    path, reconnect, owner = reconnect_window
    body = {"device_id": owner.device_id}
    other = await api.client.post(path, headers=api.owner, json={"device_id": str(uuid4())})
    assert other.status_code == 409
    first = success(await api.client.post(path, headers=api.owner, json=body))
    second = success(await api.client.post(path, headers=api.owner, json=body))
    assert second["call_id"] == owner.call_id and first["call_ticket"] != second["call_ticket"]
    ws = path + "-stream"
    for url in (ws, ws.replace("/open/v1", "")):
        assert_denied_before_upgrade(await connect(url, first["call_ticket"], owner.device_id))
        assert_denied_before_upgrade(await connect(url, second["call_ticket"], str(uuid4())))
        assert_denied_before_upgrade(await connect(url, "invalid", owner.device_id))
    assert reconnect.need_socket
    attached = await connect(ws, second["call_ticket"], owner.device_id)
    assert [event["type"] for event in attached] == ["websocket.accept"]
    await reconnect.task
    assert owner.events == [("lost", True), ("rebuild",), ("restored",)]
    assert_denied_before_upgrade(await connect(ws, second["call_ticket"], owner.device_id))


async def test_reconnect_one_winner_does_not_publish_socket_before_upgrade(api, reconnect_window):
    path, reconnect, owner = reconnect_window
    ticket = await reconnect.issue(user_id=1, device_id=owner.device_id)
    ws = path + "-stream"
    started, finish = asyncio.Event(), asyncio.Event()

    async def pause(event):
        if event["type"] == "websocket.accept":
            started.set()
            await finish.wait()

    attempt = asyncio.create_task(connect(ws, ticket["call_ticket"], owner.device_id, on_send=pause))
    try:
        await asyncio.wait_for(started.wait(), 1)
        replay = await connect(ws.replace("/open/v1", ""), ticket["call_ticket"], owner.device_id)
        assert_denied_before_upgrade(replay)
        busy = await api.client.post(path, headers=api.owner, json={"device_id": owner.device_id})
        assert busy.status_code == 409
        assert reconnect.need_socket and reconnect.socket is None and not reconnect.ready.is_set()
    finally:
        finish.set()
        events = await attempt
    assert [event["type"] for event in events] == ["websocket.accept"]
    await reconnect.task
    assert owner.events.count(("restored",)) == 1


async def test_reconnect_window_cancelled_during_upgrade_cannot_restore_call(reconnect_window):
    path, reconnect, owner = reconnect_window
    ticket = await reconnect.issue(user_id=1, device_id=owner.device_id)

    async def cancel_window(event):
        if event["type"] == "websocket.accept":
            reconnect.cancel()

    events = await connect(path + "-stream", ticket["call_ticket"], owner.device_id, on_send=cancel_window)
    assert [event["type"] for event in events] == ["websocket.accept", "websocket.close"]
    assert events[-1]["code"] == 1011
    assert reconnect.socket is None and ("restored",) not in owner.events


async def test_failed_upgrade_spends_only_that_ticket_and_allows_retry_in_original_window(api, reconnect_window):
    path, reconnect, owner = reconnect_window
    ws, deadline = path + "-stream", reconnect.deadline
    body = {"device_id": owner.device_id}
    first = success(await api.client.post(path, headers=api.owner, json=body))

    async def fail_upgrade(event):
        if event["type"] == "websocket.accept":
            raise RuntimeError("test transport lost during upgrade")

    attempted = await connect(ws, first["call_ticket"], owner.device_id, on_send=fail_upgrade)
    assert attempted[0]["type"] == "websocket.accept"
    assert_denied_before_upgrade(await connect(ws, first["call_ticket"], owner.device_id))
    assert reconnect.need_socket and reconnect.socket is None and not owner.stopped
    second = success(await api.client.post(path, headers=api.owner, json=body))
    assert reconnect.deadline == deadline
    events = await connect(ws, second["call_ticket"], owner.device_id)
    assert [e["type"] for e in events] == ["websocket.accept"]
    await reconnect.task
    assert owner.events == [("lost", True), ("rebuild",), ("restored",)]
