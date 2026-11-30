import asyncio
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import os
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import LoginLog, User
from backend.models.admin_user import AdminUser
from backend.models.visitor import VisitorActivation, VisitorDay, VisitorDevice, VisitorEvent, VisitorVisit
from backend.routers import auth, visitors
from backend.routers.admin import stats
from backend.services import visitor_events as service
from backend.utils import auth_middleware
from tests.visitor_fixtures import isolated_schema, visitor_migration

START = datetime(2026, 10, 31, 16)  # Beijing November 1 midnight
X, Y = uuid4(), uuid4()
PREFIX = "/api/h5/visitors"


def payload(at, *, kind="open", visitor=X, entry="main/feed", **extra):
    return {"event_id": str(uuid4()), "visitor_id": str(visitor) if visitor else None, "kind": kind,
            "entry": entry, "occurred_at": at.replace(tzinfo=timezone.utc).isoformat(), **extra}


class Harness:
    async def send(self, data, *, at=None, token=None):
        self.now = at or datetime.fromisoformat(data["occurred_at"]).replace(tzinfo=None)
        result = await self.client.post(PREFIX + "/events", json=data,
                                        headers={"Authorization": "Bearer " + token} if token else {})
        assert result.status_code == 200, result.text
        assert result.json() == {"code": 0, "data": {"received": True}, "message": "success"}

    async def login(self, name):
        result = await self.client.post("/api/auth/login", json={"username": name, "password": "TestOnly1234"})
        assert result.json()["code"] == 0
        return result.json()["data"]["token"]

    def counts(self):
        with self.sessions() as db:
            return [(d.visitors, d.visits, d.opens, d.unidentified_opens)
                    for d in db.scalars(select(VisitorDay).order_by(VisitorDay.day))]


@pytest.mark.asyncio
async def test_public_gateway_only_certifies_and_receives_its_guest_page(harness, monkeypatch):
    async def unavailable_source(request):
        return None, None
    monkeypatch.setattr(visitors, "source_for_request", unavailable_source)
    h = harness
    header = {"x-lxm-visitor-edge":"public"}
    data = payload(START)
    ref = {k:v for k,v in data.items() if k != "kind"}
    for path, body in [("/open-context", ref), ("/events", data)]:
        assert (await h.client.post(PREFIX+path, json=body, headers=header)).status_code == 400
    data["entry"] = "public/feed"
    assert (await h.client.post(PREFIX+"/events", json={**data,"kind":"identity"}, headers=header)).status_code == 400
    assert (await h.client.post(PREFIX+"/events", json=data, headers=header)).status_code == 200
    with h.sessions() as db:
        row = db.get(VisitorEvent, data["event_id"])
        assert row.identity == "guest" and row.network == {"ip":None,"region":"来源未知"}


@pytest_asyncio.fixture
async def harness(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    monkeypatch.setenv("JWT_SECRET", "local-visitor-acceptance-key-for-tests-only")
    monkeypatch.setenv("ADMIN_JWT_SECRET", "local-visitor-admin-acceptance-key-for-tests-only")
    h = Harness()
    h.now, h.address = START, "10.9.0.5"
    monkeypatch.setattr(service, "utc_now", lambda: h.now)
    async def source(request):
        return "main", ip_address(h.address) if h.address else None
    monkeypatch.setattr(visitors, "source_for_request", source)
    async def no_tasks(_):
        pass
    class NoBans:
        async def get(self, key):
            return None
    async def local_redis():
        return NoBans()
    monkeypatch.setattr(auth, "_post_login_tasks", no_tasks)
    monkeypatch.setattr(auth_middleware, "get_redis", local_redis)
    with isolated_schema() as isolated:
        from sqlalchemy import create_engine
        engine = isolated if isolated.dialect.name == "mysql" else create_engine("sqlite:///" + str(tmp_path / "visitors.db"))
        with engine.begin() as conn:
            visitor_migration(conn)
            User.__table__.create(conn)
            LoginLog.__table__.create(conn)
            AdminUser.__table__.create(conn)
        h.sessions = lambda: Session(engine)
        with h.sessions() as db, db.begin():
            db.get(VisitorActivation, 1).enabled_at = START
            for i, name in [(1, "VisitorAlpha"), (2, "VisitorBeta")]:
                db.add(User(id=i, username=name, password_hash=auth._hash_password("TestOnly1234")))
            for i, role in enumerate(("super_admin", "ops_admin", "observer", "ai_trainer", "tech_ops"), 1):
                db.add(AdminUser(id=i, username=role, role=role, password_hash="fixture"))
        driver = "mysql+asyncmy" if engine.dialect.name == "mysql" else "sqlite+aiosqlite"
        async_engine = create_async_engine(engine.url.set(drivername=driver))
        h.query_engine = async_engine.sync_engine
        sessions = async_sessionmaker(async_engine, expire_on_commit=False, autoflush=False)
        async def database():
            async with sessions() as db:
                yield db
                await db.commit()
        app = FastAPI()
        app.include_router(auth.router)
        app.include_router(visitors.router)
        app.include_router(stats.router, prefix="/api/admin")
        app.dependency_overrides[get_db] = database
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://local") as h.client:
            try:
                yield h
            finally:
                await async_engine.dispose()
                engine.dispose()


@pytest.mark.asyncio
async def test_late_witness_and_current_account_never_backfills(harness):
    h = harness
    a, b = await h.login("VisitorAlpha"), await h.login("VisitorBeta")
    old = START + timedelta(hours=23, minutes=55)
    new, receipt = old + timedelta(minutes=8), old + timedelta(minutes=15)
    records = []
    for token, ident in [(None, "guest"), (a, "1"), (None, "unknown")]:
        v = uuid4()
        previous = payload(old, visitor=v, replay=True)
        if ident != "unknown":
            h.now = old
            ref = {k: previous[k] for k in ("event_id", "visitor_id", "occurred_at", "entry")}
            witness = await h.client.post(PREFIX + "/open-context", json=ref,
                                          headers={"Authorization": "Bearer " + token} if token else {})
            previous["witness"] = witness.json()["data"]["witness"]
        h.address = "10.9.0.6"
        await h.send(payload(new, visitor=v))
        h.address = "10.9.0.8"
        await h.send(previous, at=receipt, token=b)
        h.address = None
        await h.send(previous, at=receipt + timedelta(days=1), token=b)
        records.append((v, previous["event_id"], ident))
    with h.sessions() as db:
        for v, key, ident in records:
            row, device = db.get(VisitorEvent, key), db.get(VisitorDevice, str(v))
            assert (row.identity, row.occurred_at, row.received_at, row.delayed) == (ident, old, receipt, True)
            assert row.identity_source == ("missing" if ident == "unknown" else "open_witness")
            assert row.network["ip"] == "10.9.0.8"
            assert (device.first_at, device.last_at, device.network["ip"], device.visits, device.opens) == (
                old, new, "10.9.0.6", 2, 2)
    assert h.counts() == [(3, 3, 3, 0), (3, 3, 3, 0)]


@pytest.mark.asyncio
async def test_activation_exact_delivery_window_and_anonymous_difference(harness):
    h = harness
    await h.send(payload(START - timedelta(minutes=5)), at=START + timedelta(minutes=10))
    assert h.counts() == []
    five = START + timedelta(minutes=5)
    await h.send(payload(five), at=START + timedelta(minutes=10))
    await h.send(payload(five + timedelta(minutes=1), visitor=Y), at=five + timedelta(days=1, minutes=1))
    await h.send(payload(five + timedelta(minutes=2), visitor=uuid4()), at=five + timedelta(days=1, minutes=2, seconds=1))
    await h.send(payload(START + timedelta(days=2), visitor=None))
    assert h.counts() == [(2, 2, 2, 0), (0, 0, 1, 1)]
    with h.sessions() as db:
        assert {row.visitor_id for row in db.scalars(select(VisitorDevice))} == {str(X), str(Y)}


@pytest.mark.asyncio
async def test_identity_history_one_visit_and_each_open_keeps_its_network(harness):
    h = harness
    a, b = await h.login("VisitorAlpha"), await h.login("VisitorBeta")
    t = START + timedelta(hours=9)
    await h.send(payload(t))
    for minute, token, identity, address in [(5, a, "1", "10.9.0.6"), (6, b, "2", "10.9.0.7"), (7, None, "guest", None)]:
        h.address = address
        await h.send(payload(t + timedelta(minutes=minute), kind="identity"), token=token)
        with h.sessions() as db:
            device = db.get(VisitorDevice, str(X))
            assert (device.identity, device.last_at, device.network["ip"]) == (identity, t + timedelta(minutes=minute), address)
        assert h.counts() == [(1, 1, 1, 0)]
    h.address = "10.9.0.8"
    for minute, token in [(8, a), (9, None), (10, b)]:
        await h.send(payload(t + timedelta(minutes=minute)), token=token)
    await h.send(payload(t + timedelta(minutes=11), visitor=Y))
    with h.sessions() as db:
        rows = list(db.scalars(select(VisitorEvent).where(VisitorEvent.visitor_id == str(X)).order_by(VisitorEvent.occurred_at)))
        assert [r.identity for r in rows if r.kind == "open"] == ["guest", "1", "guest", "2"]
        assert [r.identity for r in rows if r.kind == "identity"] == ["1", "2", "guest"]
        assert {r.visit_id for r in rows} == {rows[0].event_id}
        assert (rows[0].network["ip"], rows[-1].network["ip"]) == ("10.9.0.5", "10.9.0.8")
    assert h.counts() == [(2, 2, 5, 0)]


@pytest.mark.asyncio
async def test_late_event_merges_visits_and_atomic_rollback(harness, monkeypatch):
    h = harness
    t = START + timedelta(hours=9)
    first, bridge, last = [payload(t + timedelta(minutes=m)) for m in (0, 20, 40)]
    await h.send(first)
    await h.send(last)
    assert h.counts() == [(1, 2, 2, 0)]
    with monkeypatch.context() as fault:
        def interrupt(*args):
            raise RuntimeError("interrupted after event insert")
        fault.setattr(service, "_attribution", interrupt)
        with pytest.raises(RuntimeError):
            await h.send(bridge, at=t + timedelta(minutes=45))
    assert h.counts() == [(1, 2, 2, 0)]
    for _ in range(2):
        await h.send(bridge, at=t + timedelta(minutes=45))
        assert h.counts() == [(1, 1, 3, 0)]
        with h.sessions() as db:
            assert [r.visit_id for r in db.scalars(select(VisitorEvent))] == [first["event_id"]] * 3
            device = db.get(VisitorDevice, str(X))
            assert (device.visits, device.opens) == (1, 3)


@pytest.mark.asyncio
async def test_activity_thresholds_midnight_and_distinct_entry_storage(harness):
    h = harness
    for day, gap, expected in [(0, 1799, 1), (1, 1800, 2)]:
        t = START + timedelta(days=day)
        await h.send(payload(t))
        await h.send(payload(t + timedelta(seconds=gap)))
        assert h.counts()[-1] == (1, expected, 2, 0)
    t = START + timedelta(days=2, hours=9)
    for minute, kind in [(0, "open"), (25, "navigate"), (45, "open"), (180, "interaction")]:
        await h.send(payload(t + timedelta(minutes=minute), kind=kind))
    assert h.counts()[-1] == (1, 1, 2, 0)
    t = START + timedelta(days=3, hours=23, minutes=59)
    await h.send(payload(t))
    await h.send(payload(t + timedelta(minutes=2), kind="return"))
    assert h.counts()[-2:] == [(1, 1, 1, 0), (1, 1, 0, 0)]
    t += timedelta(days=2)
    await h.send(payload(t, kind="navigate"))
    assert h.counts()[-1] == (1, 1, 0, 0)
    for day, second, expected in [(7, X, (1, 1, 2, 0)), (8, Y, (2, 2, 2, 0))]:
        t = START + timedelta(days=day, hours=9)
        await h.send(payload(t, visitor=X, entry="public/feed"))
        await h.send(payload(t + timedelta(minutes=5), visitor=second))
        assert h.counts()[-1] == expected


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("VISITOR_TEST_MYSQL_PORT"), reason="requires concurrent InnoDB transactions")
async def test_mysql_simultaneous_opens_and_duplicate(harness):
    h = harness
    t = START + timedelta(hours=9)
    first, second = payload(t), payload(t)
    await asyncio.gather(h.send(first), h.send(second), h.send(first))
    assert h.counts() == [(1, 1, 2, 0)]
    with h.sessions() as db:
        assert [v.opens for v in db.scalars(select(VisitorVisit))] == [2]
