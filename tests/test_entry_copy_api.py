"""Real admin JWTs, application routes, get_db transaction, audit detail and isolated SQL."""
import json
from datetime import datetime

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from backend import database
from backend.main import app
from backend.models.entry_copy import EntryCopyGroup
from tests.entry_copy_fixture import prepare

ADMIN = "/api/admin/entry-copy/groups"
LOGS = "/api/admin/operation-logs"
PAIR = {"first_text": "你在吗？", "second_text": "啊，问晚了。"}
EDIT = {"first_text": "你好。", "second_text": "你好呀！"}


@pytest_asyncio.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_JWT_SECRET", "entry-copy-test-only-admin-credentials-000")
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    engine, sessions, tokens = await prepare(tmp_path / "isolated.sqlite")
    monkeypatch.setattr(database, "async_session_maker", sessions)
    monkeypatch.delitem(app.dependency_overrides, database.get_db, raising=False)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://isolated") as client:
            async def call(role, method="GET", path=ADMIN, status=200, code=0, **kwargs):
                headers = {"Authorization": "Bearer " + tokens[role]} if role else {}
                result = await client.request(method, path, headers=headers, **kwargs)
                assert result.status_code == status, result.text
                if status == 200:
                    assert result.json()["code"] == code, result.text
                    return result.json()["data"]
            yield call, sessions
    finally:
        await engine.dispose()


async def verify_history(call, role, expected):
    logs = (await call("observer", path=LOGS + "?module=entry_copy"))["list"]
    assert len(logs) == len(expected)
    for item, (action, before, after) in zip(sorted(logs, key=lambda x: x["id"]), expected):
        detail = await call(role, path=f"{LOGS}/{item['id']}")
        assert detail["action"] == action and detail["admin_username"] == role
        assert datetime.fromisoformat(detail["created_at"])
        assert (json.loads(detail["before_value"]) if detail["before_value"] else None) == before
        assert json.loads(detail["after_value"]) == after


async def fail_log(sessions):
    async with sessions.begin() as db:
        await db.execute(text("""CREATE TRIGGER fail_audit BEFORE INSERT ON admin_operation_logs
                                 BEGIN SELECT RAISE(ABORT, 'forced audit failure'); END"""))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["super_admin", "ops_admin"])
async def test_pair_auth_validation_and_audit(api, role):
    call, sessions = api
    assert (await call(role))["total"] == 0
    created = await call(role, "POST", json=PAIR)
    gid = created["id"]
    path = ADMIN + "/" + gid
    assert created == dict(PAIR, id=gid, enabled=False, deleted=False)
    async with sessions.begin() as db:
        (await db.get(EntryCopyGroup, gid)).enabled = True
    original = dict(created, enabled=True)
    assert (await call("observer"))["list"] == [original]
    for bad in (dict(EDIT, id="another"), dict(EDIT, enabled=False), {"first_text": "半组"},
                dict(EDIT, first_text="　 "), dict(EDIT, second_text="长" * 11)):
        await call(role, "PUT", path, status=422, json=bad)
        await call(role, "POST", status=422, json=bad)
    await call("observer", "POST", status=403, json=PAIR)
    await call("observer", "PUT", path, status=403, json=EDIT)
    assert (await call(role))["list"] == [original]
    updated = await call(role, "PUT", path, json=EDIT)
    assert updated == dict(EDIT, id=gid, enabled=True, deleted=False)
    await fail_log(sessions)
    await call(role, "PUT", path, status=500, json=PAIR)
    await call(role, "POST", status=500, json=EDIT)
    assert (await call(role))["list"] == [updated]
    await verify_history(call, role, [("create", None, created), ("edit", original, updated)])


@pytest.mark.asyncio
async def test_deny_other_roles_and_anonymous(api):
    call, _ = api
    for role in (None, "ai_trainer", "tech_ops"):
        for method in ("GET", "POST"):
            await call(role, method, status=403 if role else 401, json=PAIR)
    assert not (await call("observer"))["list"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["super_admin", "ops_admin"])
async def test_state_history_and_read_only_deleted_list(api, role):
    call, _ = api
    row = await call(role, "POST", json=PAIR)
    path = ADMIN + "/" + row["id"]
    history = [("create", None, row)]
    await call(role, "POST", path + "/delete", code=20501, json=EDIT)
    await call(role, "POST", path + "/delete", code=20501)
    await call(role, "POST", path + "/restore", code=20500)
    for action, enabled, deleted in [
        ("enable", True, False), ("disable", False, False), ("delete", False, True),
        ("restore", False, False), ("enable", True, False), ("delete", False, True),
        ("restore", False, False), ("enable", True, False),
    ]:
        args = {"json": PAIR} if action == "delete" else {}
        url = path + "/" + action
        await call("observer", "POST", url, status=403, **args)
        before = row
        row = await call(role, "POST", url, **args)
        assert row == dict(before, enabled=enabled, deleted=deleted)
        history.append((action, before, row))
        assert (await call("observer"))["list"] == ([] if deleted else [row])
        assert (await call(role, path=ADMIN + "?deleted=true"))["list"] == ([row] if deleted else [])
        if deleted:
            await call(role, "PUT", path, code=20500, json=EDIT)
            await call(role, "POST", path + "/enable", code=20500)
    await verify_history(call, role, history)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["enable", "disable", "delete", "restore"])
async def test_state_change_rolled_back_on_audit_failure(api, action):
    call, sessions = api
    role = "ops_admin"
    row = await call(role, "POST", json=PAIR)
    path = ADMIN + "/" + row["id"]
    if action in {"disable", "delete"}:
        row = await call(role, "POST", path + "/enable")
    if action == "restore":
        row = await call(role, "POST", path + "/delete", json=PAIR)
    await fail_log(sessions)
    args = {"json": PAIR} if action == "delete" else {}
    await call(role, "POST", path + "/" + action, status=500, **args)
    view = ADMIN + ("?deleted=true" if action == "restore" else "")
    assert (await call("observer", path=view))["list"] == [row]


@pytest.mark.asyncio
async def test_public_snapshot_and_failure(api):
    from tests.test_entry_copy_storage import SEED, differences, migrate

    call, sessions = api
    public = "/api/app/entry-copy"
    role = "ops_admin"
    async with sessions.begin() as db:
        await (await db.connection()).run_sync(migrate, SEED)

    async def snapshot():
        rows = (await call(None, path=public))["groups"]
        assert all(set(r) == {"id", "first_text", "second_text"} for r in rows)
        return {r["id"]: (r["first_text"], r["second_text"]) for r in rows}

    release = await snapshot()
    assert len(release) == 12 and differences(list(release.values())) == ([], [])
    first, *rest = release
    added = (await call(role, "POST", json=PAIR))["id"]
    assert await snapshot() == release
    await call(role, "PUT", f"{ADMIN}/{first}", json=EDIT)
    await call(role, "POST", f"{ADMIN}/{added}/enable")
    await call(role, "POST", f"{ADMIN}/{rest[0]}/disable")
    changed = await snapshot()
    assert changed[first] == ("你好。", "你好呀！") and changed[added] == ("你在吗？", "啊，问晚了。")
    assert set(changed) == set(release).difference({rest[0]}) | {added}
    for gid in set(changed) - {added}:
        await call(role, "POST", f"{ADMIN}/{gid}/disable")
    await call(role, "POST", f"{ADMIN}/{added}/delete", json=PAIR)
    assert await snapshot() == {}
    await call(role, "POST", f"{ADMIN}/{added}/restore")
    assert await snapshot() == {}
    await call(role, "POST", f"{ADMIN}/{added}/enable")
    assert await snapshot() == {added: ("你在吗？", "啊，问晚了。")}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get(public, headers={"Authorization": "Bearer irrelevant"})
        assert r.headers["cache-control"] == "no-store"
        assert r.json()["data"]["groups"] == [dict(PAIR, id=added)]
        assert (await client.post(public, json=PAIR)).status_code == 405
        async with sessions.begin() as db:
            await db.execute(text("ALTER TABLE entry_copy_group RENAME TO offline"))
        r = await client.get(public)
        assert r.status_code == 503 and r.json()["code"] == 11000 and r.json()["data"] is None
