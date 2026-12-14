"""Shared H5 and device replay window. In-memory SQL and simulated time only."""
from datetime import datetime, timezone, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.services import realtime_voice_create_service as create_module
from backend.services.realtime_voice_create_service import VoicePreflightError
from backend.services.realtime_voice_quota_service import ConnectedMeter, VoiceQuotaService
from backend.services.realtime_voice_retention_service import VoiceRetentionService
from tests.test_realtime_voice_step010_create import (
    state, create, VoiceCall, VoiceCallCreateIdempotency, VoiceUsageLedger, VoiceQuotaAccount,
)
from tests.test_open_relationship_voice import api, isolated, storage, success, dial, VOICE

pytestmark = pytest.mark.asyncio
START = datetime(2026, 11, 1, 12, 0, 0, 800000, tzinfo=timezone.utc)
DAY = timedelta(days=1)
BASE = (START + DAY).replace(microsecond=0)


def tick(t):
    return (t - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(milliseconds=1)


async def snapshot(db):
    ids = frozenset((await db.scalars(select(VoiceCall.call_id))).all())
    ledger = (await db.execute(select(
        VoiceUsageLedger.call_id, VoiceUsageLedger.segment_seq, VoiceUsageLedger.quota_date,
        VoiceUsageLedger.usage_type, VoiceUsageLedger.duration_seconds,
        VoiceUsageLedger.free_seconds_used, VoiceUsageLedger.extra_seconds_used,
    ).order_by(VoiceUsageLedger.call_id, VoiceUsageLedger.segment_seq))).all()
    quota = (await db.execute(select(
        VoiceQuotaAccount.user_id, VoiceQuotaAccount.free_quota_date, VoiceQuotaAccount.free_remaining_seconds,
        VoiceQuotaAccount.extra_remaining_seconds, VoiceQuotaAccount.version,
    ))).all()
    return ids, ledger, quota


async def completed(s, start=START, received=START):
    key = str(uuid4())
    s.payload["dial_started_at_ms"] = tick(start)
    s.loader.bundle.value["quota"]["daily_free_seconds"] = 301
    created = await create(s, key, now=received)
    before = await settle_original(s.db, created["call_id"], received)
    s.leases.owners.clear()
    return key, created["call_id"], before


async def settle_original(db, call_id, received):
    row = await db.scalar(select(VoiceCall).where(VoiceCall.call_id == call_id))
    row.status = "connected"
    row.connected_at = received.replace(tzinfo=None)
    meter = ConnectedMeter(call_id, 1, 301, 30)
    quota = VoiceQuotaService()
    await quota.observe(db, meter, connected=True, monotonic=0, now=received)
    end = received + timedelta(seconds=65)
    await quota.observe(db, meter, connected=False, monotonic=65, now=end)
    await quota.settle(db, meter)
    row.status = "ended"
    row.duration_seconds = 65
    row.ended_at = end.replace(tzinfo=None)
    await db.commit()
    before = await snapshot(db)
    assert before[0] == {call_id}
    assert before[1] == [(call_id, 1, received.date(), "connected", 65, 65, 0)]
    assert before[2][0][2:4] == (236, 0)
    await db.commit()
    return before


async def purge(s, when):
    retention = VoiceRetentionService(session_factory=async_sessionmaker(s.db.bind, expire_on_commit=False))
    return (await retention.purge_replays(now=when.replace(tzinfo=None)))["deleted_ids"]


@pytest.mark.parametrize("sent,arrival", [
    (-2000, -1), (100, 300), (-1000, 50), (798, 799), (799, 800), (799, 801),
])
async def test_lost_response_keeps_original_ledger(state, sent, arrival):
    s = state
    key, original, before = await completed(s)
    when = BASE + timedelta(milliseconds=arrival)
    assert BASE + timedelta(milliseconds=sent) < START + DAY and sent <= arrival
    assert not await purge(s, when)
    result = await create(s, key, now=when)
    assert result == {"call_id": original, "status": "ended", "call_ticket": None}
    assert await snapshot(s.db) == before


@pytest.mark.parametrize("deleted", [False, True])
async def test_arrival_after_full_retention_never_creates(state, deleted):
    key, _, before = await completed(state)
    when = BASE + timedelta(minutes=2)
    if deleted:
        assert len(await purge(state, when)) == 1
    with pytest.raises(VoicePreflightError, match="idempotency_window_expired") as err:
        await create(state, key, now=when)
    assert err.value.status == 409
    assert await snapshot(state.db) == before
    assert not state.leases.owners


async def test_recheck_time_after_retention_wins_lock(state, monkeypatch):
    key, _, before = await completed(state)
    after = START + DAY + timedelta(seconds=1)
    assert len(await purge(state, after)) == 1
    times = iter([START + DAY - timedelta(milliseconds=1), after])

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return next(times)

    monkeypatch.setattr(create_module, "datetime", Clock)
    with pytest.raises(VoicePreflightError, match="idempotency_window_expired"):
        await create(state, key, now=None)
    assert await snapshot(state.db) == before


async def test_early_device_clock_cannot_revive_a_purged_key(state):
    ahead = START + timedelta(seconds=10)
    key, original, before = await completed(state, start=ahead)
    at = ahead + DAY - timedelta(milliseconds=1)
    assert not await purge(state, at)
    assert (await create(state, key, now=at))["call_id"] == original
    assert await snapshot(state.db) == before


async def test_never_delivered_and_too_late(state):
    state.payload["dial_started_at_ms"] = tick(START)
    for t in (START + DAY, START + DAY + timedelta(milliseconds=1)):
        with pytest.raises(VoicePreflightError, match="idempotency_window_expired"):
            await create(state, now=t)
    assert await snapshot(state.db) == (set(), [], [])


async def test_clock_skew_limit(state):
    state.payload["dial_started_at_ms"] = tick(START) + 30001
    with pytest.raises(VoicePreflightError, match="invalid_request"):
        await create(state, now=START)
    assert await snapshot(state.db) == (set(), [], [])
    state.payload["dial_started_at_ms"] -= 1
    assert (await create(state, now=START))["status"] == "deciding"


async def test_exported_request_timestamp_is_optional_but_never_null():
    from backend.main import app
    from scripts.export_openapi_v1 import export_v1

    for schema, path in ((app.openapi(), "/api/voice/calls"), (export_v1(), VOICE + "/calls")):
        body = schema["paths"][path]["post"]["requestBody"]["content"]["application/json"]
        name = body["schema"]["$ref"].rsplit("/", 1)[1]
        request = schema["components"]["schemas"][name]
        assert "dial_started_at_ms" not in request["required"]
        stamp = request["properties"]["dial_started_at_ms"]
        assert stamp.get("type") == "integer" and stamp["exclusiveMinimum"] == 0
        assert "default" not in stamp and "anyOf" not in stamp


async def test_immutable_payload_account_and_no_new_ticket(state):
    key, _, before = await completed(state)
    for diff in ({"dial_started_at_ms": tick(START)+1}, {"device_id": str(uuid4())},
                 {"microphone_granted": False}):
        with pytest.raises(VoicePreflightError, match="IDEMPOTENCY_KEY_REUSED"):
            await create(state, key, {**state.payload, **diff}, now=START + timedelta(minutes=2))
    assert await snapshot(state.db) == before


@pytest.mark.parametrize("is_h5", [True, False])
async def test_reject_invalid_guard_without_silent_downgrade(api, is_h5):
    url = "/api/voice/calls" if is_h5 else VOICE + "/calls"
    headers = {**(api.h5 if is_h5 else api.owner), "Idempotency-Key": str(uuid4())}
    body = {**dial(), "source": "home"}
    now = datetime.now(timezone.utc)
    for bad in (True, 0, -1, None, "123", 1.5, 2**63, tick(now + timedelta(minutes=5))):
        response = await api.client.post(url, headers=headers, json={**body, "dial_started_at_ms": bad})
        assert response.status_code == 422
    expired = {**body, "dial_started_at_ms": tick(now - DAY)}
    response = await api.client.post(url, headers=headers, json=expired)
    assert response.status_code == 409 and response.json()["data"]["block_reason"] == "idempotency_window_expired"
    async with api.db() as db:
        assert await snapshot(db) == (set(), [], [])


@pytest.mark.parametrize("sent,received", [(100, 300), (799, 801), (800, 801), (801, 802)])
async def test_h5_verifier_boundary_through_actual_routes(api, monkeypatch, sent, received):
    # The H5 verifier uses the first submission, even if the original response
    # was lost and the owner handling verification was created much later.
    import json
    import subprocess
    from pathlib import Path

    at = START

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return at

    monkeypatch.setattr(create_module, "datetime", Clock)
    key = str(uuid4())
    headers = {**api.h5, "Idempotency-Key": key}
    body = {**dial(), "source": "home", "dial_started_at_ms": tick(START)}
    response = await api.client.post("/api/voice/calls", headers=headers, json=body)
    assert response.status_code == 200
    original = response.json()["data"]["call_id"]
    open_headers = {**api.owner, "Idempotency-Key": key}
    assert success(await api.client.post(VOICE + "/calls", headers=open_headers, json=body))["call_id"] == original
    async with api.db.begin() as db:
        row = await db.scalar(select(VoiceCall))
        row.status = "ended"
        row.ended_at = START.replace(tzinfo=None) + timedelta(seconds=60)
    api.service.leases.owners.clear()
    args = dict(key=key, body=body, sent=tick(BASE)+sent)
    req = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", """
      import {createCallVerification} from './frontend/static/js/app/call-verification.js';
      const {key, body, sent} = JSON.parse(process.argv[1]);
      let post = null;
      const v = createCallVerification({identity:{current:()=>true, headers:x=>x}, attemptKey:key, now:()=>sent,
        fetcher:async(url, opts)=>{
          post = {url, body:JSON.parse(opts.body), key:opts.headers['Idempotency-Key']};
          throw new Error('test transport');
        }});
      v.start(body); v.settle(); await v.verify();
      process.stdout.write(JSON.stringify(post));
    """, json.dumps(args)], cwd=Path(__file__).resolve().parents[1]))
    if sent < 800:
        assert req == {"url": "/api/voice/calls", "body": body, "key": key}
        at = BASE + timedelta(milliseconds=received)
        replay = await api.client.post(req["url"], headers=headers, json=req["body"])
        assert replay.status_code == 200
        assert replay.json()["data"] == {"call_id": original, "status": "ended", "call_ticket": None}
    else:
        assert req is None
    async with api.db() as db:
        ids, ledger, _ = await snapshot(db)
        assert ids == {original} and not ledger
