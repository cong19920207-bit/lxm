from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.models.daily_star import StarTarotCard, StarTarotDeck
from backend.models.user import User
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_asset_response as serve
from backend.services import daily_star_assets as art
from backend.services import daily_star_deck as decks
from backend.services import daily_star_deck_admin as lib
from backend.services import daily_star_tarot as tarot
from tests.daily_star_admin_fixtures import action, admin_client, star_store
from tests.daily_star_fixtures import DAY, clock

V = decks.ARTWORK["version"]
FOLDER = Path("backend/constants/daily_star_tarot/artwork") / V


class SourceBucket:
    def get_object(self, key):
        entry = next(a for a in decks.ARTWORK["cards"].values() if a["object_key"] == key)
        stream = BytesIO((FOLDER / entry["filename"]).read_bytes())
        return SimpleNamespace(read=stream.read, resp=SimpleNamespace(response=stream))


@pytest.mark.asyncio
async def test_original_23_review_then_two_decks_draw_replay_withdraw_and_history(admin_client):
    api, sessions, cache = admin_client

    async def detail(version):
        r = await api("GET", "/decks/" + version)
        assert r.status_code == 200
        return r.json()["data"]

    async def edit(version, verb, value={}, **kwargs):
        d = await detail(version)
        return await api(
            "POST", f"/decks/{version}/{verb}", action(d["revision"], version, value=value, **kwargs)
        )

    assert (await api("POST", f"/decks/{V}/create", action(None, V))).status_code == 200
    first = await detail(V)
    assert "card_back" in first["problems"] and len(first["cards"]) == 22
    assert (await edit(V, "publish")).status_code == 422
    async with sessions() as db:
        for key, asset in decks.ARTWORK["cards"].items():
            response = await serve.image_response(db, V, key, asset["version"], SourceBucket, draft=True)
            assert sha256(response.body).hexdigest() == asset["sha256"]
            with pytest.raises(HTTPException) as exc:
                await serve.image_response(db, V, key, asset["version"], SourceBucket)
            assert exc.value.status_code == 404
    assert (await edit(V, "review", {"card": "all"})).status_code == 200
    assert (await detail(V))["problems"] == []
    assert (await edit(V, "publish", confirmed=False)).status_code == 400
    released = await edit(V, "publish", {"active_version": None})
    assert released.json()["data"]["state"] == "active"
    async with sessions.begin() as db:
        db.add_all(User(id=i, username=f"sample{i}", password_hash="unused") for i in (21, 22, 23))

    async def draw(uid):
        async with sessions() as db:
            return await tarot.draw(
                db,
                uid,
                tarot.DrawRequest(account_id=uid, generation=0, page_date=DAY, request_id=uuid4()),
                clock,
                rand=lambda n: 0,
            )

    first_draw = await draw(21)
    assert first_draw["available"] and first_draw["deck_version"] == V
    v2 = "night-change-v2"
    assert (
        await api("POST", f"/decks/{v2}/create", action((await detail(V))["revision"], v2, value={"from": V}))
    ).status_code == 200
    # A new immutable face is bound to its own source key. The old stored image stays byte-identical.
    async with sessions() as db:
        src = decks.ARTWORK["cards"]["major-01"]
        data = (FOLDER / src["filename"]).read_bytes()

        class UploadBucket(SourceBucket):
            def object_exists(self, key):
                return True

            def head_object(self, key):
                return SimpleNamespace(
                    content_length=len(data),
                    content_type="image/webp",
                    headers={"x-oss-meta-sha256": src["sha256"]},
                )

            def get_object(self, key):
                stream = BytesIO(data)
                return SimpleNamespace(read=stream.read, resp=SimpleNamespace(response=stream))

            def get_object_acl(self, key):
                return SimpleNamespace(acl="private")

        d = await detail(v2)
        body = work.Change(
            **action(
                d["revision"],
                v2,
                value={
                    "sha256": src["sha256"],
                    "source": "合成测试",
                    "rights": "本地验收",
                    "ai_generated": True,
                },
            )
        )
        await lib.attach(db, sec.Actor("admin", 2, "ops_admin", 0), v2, "major-00", body, data, UploadBucket)
    assert "major-00.asset" in (await detail(v2))["problems"]
    assert (await edit(v2, "review", {"card": "major-00"})).status_code == 200
    assert (await edit(v2, "publish", {"active_version": V})).status_code == 200
    second = await draw(22)
    assert first_draw["asset_version"] != second["asset_version"]
    d = await detail(v2)
    impact = (await api("GET", f"/decks/{v2}/impact?card=major-00&part=asset")).json()["data"]
    assert impact["history_count"] == 1 and impact["stops_new_draws"]
    reply = await edit(v2, "withdraw", {"card": "major-00", "part": "asset"})
    assert reply.status_code == 200
    async with sessions() as db:
        old = await tarot.detail(db, 21, first_draw["id"])
        new = await tarot.detail(db, 22, second["id"])
        assert old["image"] == first_draw["image"] and old["available"] and not new["available"]
        assert (await tarot.today(db, 23, clock))["can_draw"] is False
        assert (await tarot.today(db, 22, clock))["id"] == second["id"]
        assert await serve.image_response(db, V, "major-00", first_draw["asset_version"], SourceBucket)
        with pytest.raises(HTTPException):
            await serve.image_response(db, v2, "major-00", second["asset_version"], SourceBucket)
