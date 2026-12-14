"""Exercise the Open API Key and H5 JWT against the same isolated account records."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.database import get_db
from backend.main import app
from backend.models.admin_config import AdminConfig
from backend.models.daily_star_private import StarPersonalMessage, StarWishRateEvent, StarWishReceipt
from backend.models.user import User
from backend.models.user_api_key import UserApiKey
from backend.redis_client import get_redis
from backend.routers import daily_star
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_retention import expire
from backend.services.daily_star_public import generate_one
from backend.services.daily_star_publish import publish_task
from backend.utils import auth_middleware, open_api_auth
from tests.daily_star_deck_fixture import ready_deck
from tests.daily_star_fixtures import DAY, auth, clock, copy_for, good_sender, star_store
from tests.open_star_fixtures import history_store

pytestmark = pytest.mark.asyncio
OPEN = "/api/open/v1/daily-star"
H5 = "/api/daily-star"
KEY = {"Authorization": "Bearer sk-lxm-fixture-star-21"}
OTHER = {"Authorization": "Bearer sk-lxm-fixture-star-22"}
BINDING = {"account_id": 21, "generation": 0}
OPERATION_PATHS = {
    "GET": ["/scope", "/today", "/history", "/history/{day}", "/me/sign", "/me/tarot",
            "/me/tarot/history", "/me/tarot/history/{request_id}", "/me/wishes",
            "/me/wishes/{wish_id}", "/me/greeting", "/assets/{version}/{card}/{digest}"],
    "POST": ["/me/tarot", "/me/wishes", "/me/wishes/{wish_id}", "/me/greeting"],
    "PUT": ["/me/sign"],
}


@pytest_asyncio.fixture
async def client(star_store, monkeypatch):
    sessions, cache = star_store
    monkeypatch.setattr(open_api_auth, "get_open_api_pepper", lambda: "test-only-star-pepper")
    monkeypatch.setenv("JWT_SECRET", "star-synthetic-fixture-only-testing-32-chars")
    async with sessions.kw["bind"].begin() as conn:
        await conn.run_sync(UserApiKey.__table__.create)
    async with sessions.begin() as db:
        for uid in (21, 22):
            db.add(User(id=uid, username=f"star-{uid}", password_hash="fixture"))
            key = f"sk-lxm-fixture-star-{uid}"
            db.add(UserApiKey(user_id=uid, key_prefix="fixture", key_hash=open_api_auth._hash_api_key(key)))

    async def database():
        async with sessions() as db:
            yield db
            await db.commit()

    async def redis():
        return cache

    monkeypatch.setattr(open_api_auth, "get_redis", redis)
    monkeypatch.setattr(auth_middleware, "get_redis", redis)
    for dependency, override in {
        get_db: database, get_redis: redis, daily_star.star_clock: lambda: clock,
        daily_star.star_sessions: lambda: sessions,
    }.items():
        monkeypatch.setitem(app.dependency_overrides, dependency, override)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as http:
        yield http


def success(response):
    assert response.status_code == 200 and response.json()["code"] == 0
    assert response.headers["cache-control"] == "private, no-store"
    assert "Authorization" in response.headers["vary"]
    return response.json()["data"]


async def test_all_routes_require_key_and_bulk_cleanup_is_h5_only(client, star_store):
    paths = app.openapi()["paths"]
    registered = {(method.upper(), path[len(OPEN):]) for path in paths if path.startswith(OPEN + "/")
                  for method in paths[path]}
    expected = {(method, path) for method, names in OPERATION_PATHS.items() for path in names}
    assert registered == expected
    for method, path in expected:
        url = OPEN + path.format(day=DAY, request_id=uuid4(), wish_id=1, version="v", card="back", digest="test")
        for headers in ({}, auth(21), {"Authorization": "Bearer sk-lxm-invalid"}):
            assert (await client.request(method, url, headers=headers)).status_code == 401
    for method, path in [("GET", "/me/cleanup"), ("POST", "/me/cleanup"), ("GET", "/me/cleanup/" + str(uuid4()))]:
        assert (await client.request(method, OPEN + path, headers=KEY)).status_code == 404
    assert (await client.post(H5 + "/me/cleanup", headers=KEY, json={})).status_code == 401
    assert (await client.get(H5 + "/today")).status_code == 200
    _, cache = star_store
    cache.values["user_banned:21"] = "1"
    assert (await client.get(OPEN + "/scope", headers=KEY)).status_code == 401


async def test_same_published_star_history_and_switches(client, star_store):
    sessions, cache = star_store
    scope = success(await client.get(OPEN + "/scope", headers=KEY))
    assert scope["date"] == str(DAY) and scope["cleanup_path"] == "/pages/settings.html"
    assert scope["default_sign"] == "sagittarius"
    assert not success(await client.get(OPEN + "/today", headers=KEY))["available"]
    candidate = await generate_one(sessions, DAY, "aries", send=good_sender, cache=cache, clock=clock)
    await publish_task(sessions, candidate["task_id"], clock=clock)
    data = success(await client.get(OPEN + "/today?sign=aries", headers=KEY))
    assert data == (await client.get(H5 + "/today?sign=aries")).json()["data"]
    assert data["content"] == copy_for(DAY, "aries")
    page = success(await client.get(OPEN + "/history?sign=aries", headers=KEY))
    assert page["total"] == 1 and page["list"][0]["date"] == str(DAY)
    entry = success(await client.get(OPEN + f"/history/{DAY}?sign=aries", headers=KEY))
    assert entry["version"] == data["version"] and entry["content"] == data["content"]
    for path in ["/today?sign=invalid", "/history", "/history?sign=aries&page_size=101"]:
        assert (await client.get(OPEN + path, headers=KEY)).status_code == 422
    async with sessions.begin() as db:
        row = await db.scalar(select(AdminConfig).where(AdminConfig.config_key == rt.SWITCH_KEY))
        row.config_value = json.dumps({"enabled": False})
    assert not success(await client.get(OPEN + "/scope", headers=KEY))["enabled"]
    for path in ["/today", "/history?sign=aries", "/me/sign", "/me/tarot", "/me/wishes", "/me/greeting"]:
        response = await client.get(OPEN + path, headers=KEY)
        assert response.json()["code"] == 10900 and response.headers["cache-control"] == "private, no-store"


async def test_owner_sign_greeting_and_h5_cleanup_invalidate_old_writes(client, star_store, history_store):
    assert success(await client.get(OPEN + "/me/sign", headers=KEY)) == {**BINDING, "sign": None}
    payload = {**BINDING, "sign": "aries", "request_id": str(uuid4())}
    assert (await client.put(OPEN + "/me/sign", json=payload, headers=OTHER)).json()["code"] == 10901
    assert success(await client.put(OPEN + "/me/sign", json=payload, headers=KEY))["sign"] == "aries"
    assert (await client.get(H5 + "/me/sign", headers=auth(21))).json()["data"]["sign"] == "aries"
    visit = {**BINDING, "page_date": str(DAY)}
    assert success(await client.post(OPEN + "/me/greeting", json=visit, headers=KEY))["state"] == "none"
    sessions, _ = star_store
    async with sessions.begin() as db:
        db.add(StarPersonalMessage(user_id=21, business_date=DAY, status="generated", body="test-greeting"))
    assert success(await client.get(OPEN + "/me/greeting", headers=KEY))["greeting"] == "test-greeting"
    assert "greeting" not in success(await client.get(OPEN + "/me/greeting", headers=OTHER))
    clear = {**BINDING, "operation_id": str(uuid4()), "confirmed": True}
    assert (await client.post(H5 + "/me/cleanup", headers=auth(21), json=clear)).json()["code"] == 0
    assert success(await client.get(OPEN + "/me/sign", headers=KEY))["generation"] == 1
    assert (await client.put(OPEN + "/me/sign", json=payload, headers=KEY)).json()["code"] == 10901
    assert (await client.post(OPEN + "/me/greeting", json=visit, headers=KEY)).json()["code"] == 10901


async def test_one_draw_across_channels_and_withdrawal_boundary(client, ready_deck):
    start = success(await client.get(OPEN + "/me/tarot", headers=KEY))
    assert start["state"] == "undrawn" and start["can_draw"] is True
    payload = {**BINDING, "page_date": str(DAY), "request_id": str(uuid4())}
    draw = success(await client.post(OPEN + "/me/tarot", headers=KEY, json=payload))
    assert draw["available"] is True and draw["id"] == payload["request_id"]
    again = await client.post(H5 + "/me/tarot", headers=auth(21), json={**payload, "request_id": str(uuid4())})
    assert again.json()["data"] == draw
    history = success(await client.get(OPEN + "/me/tarot/history", headers=KEY))
    assert history["total"] == 1 and history["list"][0]["id"] == draw["id"]
    url = OPEN + "/me/tarot/history/" + draw["id"]
    assert success(await client.get(url, headers=KEY))["meaning"] == draw["meaning"]
    assert (await client.get(url, headers=OTHER)).json()["code"] == 10902
    assert (await client.get(OPEN + "/assets/missing/back/not-found", headers=KEY)).status_code == 404


async def test_h5_cleanup_revokes_old_writes_and_preserves_used_draw(client, ready_deck):
    wish = {**BINDING, "body": "private", "request_id": str(uuid4())}
    draw = {**BINDING, "page_date": str(DAY), "request_id": str(uuid4())}
    created = success(await client.post(OPEN + "/me/wishes", headers=KEY, json=wish))["wish"]
    card = success(await client.post(OPEN + "/me/tarot", headers=KEY, json=draw))
    clear = {**BINDING, "operation_id": str(uuid4()), "confirmed": True}
    assert (await client.post(H5 + "/me/cleanup", headers=auth(21), json=clear)).json()["code"] == 0
    for path, payload in [("/me/tarot", draw), ("/me/wishes", wish)]:
        assert (await client.post(OPEN + path, headers=KEY, json=payload)).json()["code"] == 10901
    for path in [f"/me/wishes/{created['id']}", f"/me/tarot/history/{card['id']}"]:
        assert (await client.get(OPEN + path, headers=KEY)).json()["code"] == 10902
    assert success(await client.get(OPEN + "/me/wishes", headers=KEY))["total"] == 0
    current = success(await client.get(OPEN + "/me/tarot", headers=KEY))
    assert current["state"] == "cleared" and current["can_draw"] is False
    retry = {**draw, "generation": current["generation"], "request_id": str(uuid4())}
    result = success(await client.post(OPEN + "/me/tarot", headers=KEY, json=retry))
    assert result["state"] == "cleared" and result["available"] is False


async def test_wishes_cross_channel_privacy_versions_and_confirmed_single_delete(client, caplog):
    path = OPEN + "/me/wishes"
    request = {**BINDING, "body": "private-idea", "request_id": str(uuid4())}
    wish = success(await client.post(path, json=request, headers=KEY))["wish"]
    assert success(await client.post(path, json=request, headers=KEY))["wish"]["id"] == wish["id"]
    detail = path + "/" + str(wish["id"])
    assert success(await client.get(path, headers=KEY))["summary"]["pending"] == 1
    assert success(await client.get(detail, headers=KEY))["body"] == request["body"]
    assert success(await client.get(path, headers=OTHER))["total"] == 0
    assert (await client.get(detail, headers=OTHER)).json()["code"] == 10902
    invalid = await client.post(path, headers=KEY, json={**request, "category": "private-category"})
    assert invalid.status_code == 422 and "private-" not in invalid.text

    async def change(action, version, **extra):
        body = {**BINDING, "request_id": str(uuid4()), "action": action, "version": version, **extra}
        return await client.post(detail, headers=KEY, json=body)

    edited = success(await change("edit", 1, body="private-change"))["wish"]
    assert edited["version"] == 2
    stale = await change("edit", 1, body="private-outdated")
    assert stale.json()["code"] == 10901 and "private-" not in stale.text
    assert (await client.get(detail.replace(OPEN, H5), headers=auth(21))).json()["data"]["body"] == "private-change"
    assert success(await change("realize", 2))["wish"]["status"] == "realized"
    assert success(await change("reflect", 3, reflection="private-reflection"))["wish"]["reflection"]
    assert success(await change("undo", 4, confirmed=True))["wish"]["status"] == "pending"
    assert success(await change("archive", 5))["wish"]["archived"]
    assert not success(await change("restore", 6))["wish"]["archived"]
    another = success(await client.post(path, headers=KEY, json={**request, "request_id": str(uuid4())}))
    assert (await change("delete", 7)).json()["code"] == 10903
    assert success(await change("delete", 7, confirmed=True)) == {"deleted": True}
    assert success(await client.get(path, headers=KEY))["list"] == [another["wish"]]
    assert "private-idea" not in caplog.text and "private-reflection" not in caplog.text


@pytest.mark.parametrize("action", ["delete", "undo"])
async def test_wish_confirmation_requires_json_boolean(client, action):
    path = "/me/wishes"
    request = {**BINDING, "body": "private-test", "request_id": str(uuid4())}
    wish = success(await client.post(OPEN + path, json=request, headers=KEY))["wish"]
    path += "/" + str(wish["id"])
    realize = {**BINDING, "request_id": str(uuid4()), "version": 1,
               "action": "realize", "reflection": "private-reflection"}
    before = success(await client.post(OPEN + path, json=realize, headers=KEY))["wish"]
    for prefix, headers in [(OPEN, KEY), (H5, auth(21))]:
        for value in ("on", "yes", "true", 1, 0, None):
            body = {**BINDING, "request_id": str(uuid4()), "version": 2,
                    "action": action, "confirmed": value}
            response = await client.post(prefix + path, json=body, headers=headers)
            assert response.status_code == 422
            assert response.json() == {"detail": "请核对心愿字段"}
        for flag in ({}, {"confirmed": False}):
            body = {**BINDING, "request_id": str(uuid4()), "version": 2, "action": action, **flag}
            assert (await client.post(prefix + path, json=body, headers=headers)).json()["code"] == 10903
        assert success(await client.get(OPEN + path, headers=KEY)) == before
    confirmed = {**BINDING, "request_id": str(uuid4()), "version": 2, "action": action, "confirmed": True}
    accepted = success(await client.post(OPEN + path, json=confirmed, headers=KEY))
    replay = await client.post(H5 + path, json=confirmed, headers=auth(21))
    assert replay.json()["data"] == accepted
    withdrawn = await client.post(OPEN + path, json={**confirmed, "confirmed": False}, headers=KEY)
    assert withdrawn.json()["code"] == 10903


async def test_wish_rate_survives_h5_cleanup_and_midnight(client, star_store, monkeypatch):
    instant = clock().replace(hour=15, minute=59, second=30, microsecond=123456)
    monkeypatch.setitem(app.dependency_overrides, daily_star.star_clock, lambda: lambda: instant)

    async def write(prefix=OPEN, headers=KEY, generation=0, uid=21, request_id=None):
        body = {"account_id": uid, "generation": generation, "request_id": request_id or str(uuid4()),
                "body": "synthetic wish"}
        return await client.post(prefix + "/me/wishes", json=body, headers=headers)

    first = str(uuid4())
    created = success(await write(request_id=first))
    replay = await write(H5, auth(21), request_id=first)
    assert replay.json()["data"]["wish"]["id"] == created["wish"]["id"]
    for i in range(9):
        response = await write(H5, auth(21)) if i % 2 else await write()
        assert response.json()["code"] == 0
    assert (await write()).json()["code"] == 10904
    clear = {**BINDING, "operation_id": str(uuid4()), "confirmed": True}
    assert (await client.post(H5 + "/me/cleanup", headers=auth(21), json=clear)).json()["code"] == 0
    current = success(await client.get(OPEN + "/me/wishes", headers=KEY))
    assert current["total"] == 0 and current["generation"] == 1
    sessions, _ = star_store
    async with sessions() as db:
        assert await db.scalar(select(StarWishReceipt).where(StarWishReceipt.user_id == 21)) is None
        assert len((await db.scalars(select(StarWishRateEvent))).all()) == 10
    assert (await write(request_id=first)).json()["code"] == 10901
    assert (await write(generation=1)).json()["code"] == 10904
    assert success(await write(headers=OTHER, uid=22))["wish"]["version"] == 1
    instant += timedelta(seconds=60, microseconds=-1)
    async with sessions.begin() as db:
        await expire(db, clock=lambda: instant)
    assert (await write(H5, auth(21), generation=1)).json()["code"] == 10904
    instant += timedelta(microseconds=1)
    assert success(await write(generation=1))["wish"]["version"] == 1
    async with sessions.begin() as db:
        await expire(db, clock=lambda: instant)
        remaining = (await db.scalars(select(StarWishRateEvent))).all()
        assert [(row.user_id, row.accepted_at) for row in remaining] == [(21, instant.replace(tzinfo=None))]


async def test_tarot_asset_matches_published_bytes_and_stops_on_withdrawal(client, star_store, monkeypatch):
    from hashlib import sha256

    from backend.models.daily_star import StarTarotDeck
    from backend.services import daily_star_asset_response as images
    from backend.services import daily_star_deck as decks
    from tests.test_daily_star_deck_admin import SourceBucket

    sessions, _ = star_store
    version = decks.ARTWORK["version"]
    async with sessions.begin() as db:
        deck, _ = await decks.import_draft(db, version)
        deck.card_back = {**deck.card_back, "approved": True}
        deck.state = "active"
        asset = deck.card_back
    monkeypatch.setitem(app.dependency_overrides, images.bucket_factory, lambda: SourceBucket)
    url = OPEN + "/assets/" + version + "/back/" + asset["version"]
    response = await client.get(url, headers=KEY)
    assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    assert sha256(response.content).hexdigest() == asset["sha256"]
    assert response.headers["cache-control"] == "private, no-store"
    async with sessions.begin() as db:
        (await db.get(StarTarotDeck, version)).state = "withdrawn"
    assert (await client.get(url, headers=KEY)).status_code == 404
