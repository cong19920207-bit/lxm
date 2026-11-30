"""牌库编辑、审核、整组切换及按引用范围撤回。"""

import json
import re
from copy import deepcopy
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from backend.models.daily_star import StarTarotCard as Card
from backend.models.daily_star import StarTarotDeck as Deck
from backend.models.daily_star_private import StarTarotDraw
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_assets as assets
from backend.services import daily_star_deck as decks
from backend.services import daily_star_llm as llm
from backend.services import daily_star_runtime as rt


def view_card(card):
    return {
        key: getattr(card, key)
        for key in ("card_id", "position", "name", "state", "asset", "upright", "reversed")
    }


async def read(db, version, lock=False):
    deck = await db.get(Deck, version, with_for_update=lock, populate_existing=True)
    if deck is None:
        raise HTTPException(404, "未找到该牌组")
    cards = await decks.deck_cards(db, version)
    serialized = [view_card(c) for c in cards]
    revision = sha256(
        json.dumps([deck.state, deck.card_back, serialized], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:24]
    return deck, cards, revision


async def report(db, version, cache):
    deck, cards, revision = await read(db, version)
    problems = list(decks.validate_deck(deck, cards, allow_test=db.info.get("daily_star_test_data") is True))
    for card in cards:
        for direction in decks.DIRECTIONS:
            value = getattr(card, direction)
            text = {
                **{k: value.get(k) for k in ("keywords", "meaning", "inspiration", "english")},
                "name": card.name,
            }
            verdict = await llm.safety_verdict(text, cache, db)
            if verdict != "passed":
                problems.append(f"{card.card_id}.{direction}.safety.{verdict}")
    active = await db.scalar(select(Deck).where(Deck.state == "active"))
    previous = {c.card_id: view_card(c) for c in await decks.deck_cards(db, active.version)} if active else {}

    def content_only(value):
        if not value:
            return None
        return {**value, "state": None, "asset": value["asset"].get("sha256")}

    return {
        "version": version,
        "revision": revision,
        "state": deck.state,
        "active_version": active.version if active else None,
        "card_back": deck.card_back,
        "cards": [view_card(c) for c in cards],
        "problems": problems,
        "changed": [
            c.card_id for c in cards if content_only(view_card(c)) != content_only(previous.get(c.card_id))
        ],
        "back_changed": not active or active.card_back.get("sha256") != deck.card_back.get("sha256"),
    }


async def create(db, actor, version, body):
    if not re.fullmatch(assets.DECK_PATTERN, version):
        work.invalid()

    async def apply(session, oid):
        await rt.read_switches(session, lock=True)
        if await session.get(Deck, version):
            raise sec.StarAdminError(sec.ADMIN_ERR_STAR_CONFLICT)
        work.matches(body.target, version)
        source = body.value.get("from")
        if source:
            old, cards, rev = await read(session, source, True)
            work.matches(body.expected, rev)

            def rebind(asset, card):
                val = deepcopy(asset)
                if assets.owns_asset(val):
                    val["url"] = assets.proxy_url(version, card, val["sha256"])
                return val

            deck = Deck(
                version=version, state="draft", card_back=rebind(old.card_back, "back"), operation_id=oid
            )
            session.add(deck)
            await session.flush()
            for c in cards:
                fields = deepcopy(view_card(c))
                fields["asset"] = rebind(c.asset, c.card_id)
                session.add(Card(deck_version=version, **fields))
        else:
            deck, _ = await decks.import_draft(session, version)
            deck.operation_id = oid
        return {"version": version, "state": "draft"}

    return await work.commit(db, actor, "deck.edit", "deck", version, body, apply)


async def impact(db, version, card, part):
    deck, cards, rev = await read(db, version)
    if card != "back" and card not in decks.CANON or part not in {"asset", "upright", "reversed", "deck"}:
        work.invalid()
    if (card == "back" and part not in {"asset", "deck"}) or (part == "deck" and card != "back"):
        work.invalid()
    q = select(func.count()).select_from(StarTarotDraw).where(StarTarotDraw.deck_version == version)
    if part != "deck":
        q = q.where(StarTarotDraw.card_id == card)
    if part in decks.DIRECTIONS:
        q = q.where(StarTarotDraw.direction == part)
    return {
        "version": version,
        "revision": rev,
        "card": card,
        "part": part,
        "history_count": await db.scalar(q),
        "stops_new_draws": deck.state == "active",
    }


def review_asset(asset, body, actor):
    if not asset or not asset.get("verified"):
        work.invalid()
    return {**asset, "approved": True, "review": f"{actor.role}:{actor.id}:{body.operation_id}"}


async def modify(db, actor, version, verb, body, cache):
    actions = {
        "edit": "deck.edit",
        "review": "deck.edit",
        "validate": "deck.validate",
        "publish": "deck.publish",
        "withdraw": "deck.withdraw",
    }
    action = actions.get(verb)
    if not action:
        raise HTTPException(404)
    if not sec.allowed(actor.role, action):
        raise HTTPException(403)

    async def apply(session, oid):
        await rt.read_switches(session, lock=True)
        deck, cards, rev = await read(session, version, True)
        work.matches(body.expected, rev)
        work.matches(body.target, version)
        value = body.value
        by_id = {c.card_id: c for c in cards}
        if verb != "withdraw" and deck.state != "draft":
            work.invalid()
        if verb == "edit":
            card = by_id.get(value.get("card"))
            if not card or set(value) - {"card", "name", "upright", "reversed"}:
                work.invalid()
            if "name" in value:
                if not isinstance(value["name"], str) or not 0 < len(value["name"].strip()) <= 64:
                    work.invalid()
                card.name = value["name"].strip()
            for direction in decks.DIRECTIONS:
                if direction not in value:
                    continue
                fields = value[direction]
                if not isinstance(fields, dict) or set(fields) - {
                    "keywords",
                    "meaning",
                    "inspiration",
                    "translation",
                    "english",
                    "source",
                    "license",
                }:
                    work.invalid()
                if any(len(str(v)) > 1500 for v in fields.values()):
                    work.invalid()
                setattr(
                    card, direction, {**getattr(card, direction), **fields, "approved": False, "review": ""}
                )
            card.state = "draft"
        elif verb == "review":
            work.confirm(body, version)
            card_id = value.get("card")
            selected = cards if card_id == "all" else [by_id[card_id]] if card_id in by_id else []
            if card_id not in ("all", "back") and not selected:
                work.invalid()
            if card_id in ("all", "back"):
                deck.card_back = review_asset(deck.card_back, body, actor)
            for c in selected:
                c.asset = review_asset(c.asset, body, actor)
                for direction in decks.DIRECTIONS:
                    old = getattr(c, direction)
                    if (
                        await llm.safety_verdict(
                            {k: old.get(k) for k in ("meaning", "inspiration", "keywords")}, cache, session
                        )
                        != "passed"
                    ):
                        work.invalid()
                    setattr(
                        c, direction, {**old, "approved": True, "review": f"{actor.role}:{actor.id}:{oid}"}
                    )
                c.state = "approved"
        elif verb == "withdraw":
            if deck.state not in {"active", "retired"}:
                work.invalid()
            work.confirm(body, version)
            card, part = value.get("card"), value.get("part")
            scope = await impact(session, version, card, part)
            if part == "deck":
                deck.state = "withdrawn"
            elif card == "back":
                deck.card_back = {**deck.card_back, "withdrawn": True}
            else:
                c = by_id[card]
                setattr(c, part, {**getattr(c, part), "withdrawn": True})
            deck.operation_id = oid
            from backend.services.analytics_star_facts import deck_changed
            await deck_changed(session)
            return {**scope, "state": "withdrawn"}
        else:
            result = await report(session, version, cache)
            if verb == "validate" or result["problems"]:
                if verb == "publish" and result["problems"]:
                    raise HTTPException(422, {"message": "牌组存在缺项", "fields": result["problems"]})
                return {"version": version, "problems": result["problems"], "changed": result["changed"]}
            work.confirm(body, version)
            if value.get("active_version") != result["active_version"]:
                raise sec.StarAdminError(sec.ADMIN_ERR_STAR_CONFLICT)
            if result["active_version"]:
                prior = await session.get(Deck, result["active_version"], with_for_update=True)
                prior.state = "retired"
            deck.state = "active"
            deck.operation_id = oid
            from backend.services.analytics_star_facts import deck_changed
            await deck_changed(session)
        await session.flush()
        return {"version": version, "state": deck.state, "revision": (await read(session, version))[2]}

    return await work.commit(db, actor, action, "deck", version, body, apply)


async def attach(db, actor, version, card, body, data, bucket_factory):
    if card != "back" and card not in decks.CANON:
        work.invalid()
    if (
        set(body.value) != {"source", "rights", "ai_generated", "sha256"}
        or not all(
            isinstance(body.value[k], str) and 0 < len(body.value[k].strip()) <= 300
            for k in ("source", "rights")
        )
        or type(body.value["ai_generated"]) is not bool
    ):
        work.invalid()
    if sha256(data).hexdigest() != body.value["sha256"]:
        work.invalid()

    async def apply(session, oid):
        deck, cards, rev = await read(session, version, True)
        work.matches(body.expected, rev)
        work.matches(body.target, version)
        if deck.state != "draft":
            work.invalid()
        try:
            receipt = await run_in_threadpool(
                lambda: assets.store_draft(bucket_factory(), version, card, data)
            )
        except (ValueError, OSError):
            work.invalid()
        digest = receipt["sha256"]
        asset = {
            **receipt,
            **body.value,
            "url": assets.proxy_url(version, card, digest),
            "version": digest[:24],
            "approved": False,
            "review": "",
            "verified": True,
        }
        if card == "back":
            deck.card_back = asset
        else:
            target = next(c for c in cards if c.card_id == card)
            target.asset = asset
            target.state = "draft"
        await session.flush()
        return {
            "version": version,
            "card": card,
            "asset_version": digest[:24],
            "revision": (await read(session, version))[2],
        }

    return await work.commit(db, actor, "deck.edit", "deck", version, body, apply)
