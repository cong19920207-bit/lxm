"""每日一抽和可回看的私有快照。抽样只使用两个相互独立的随机数。"""

from datetime import date, timezone
from secrets import randbelow
from uuid import UUID

from sqlalchemy import select

from backend.constants.daily_star import ERR_STAR_STALE, ERR_STAR_UNAVAILABLE
from backend.models.daily_star import StarTarotCard, StarTarotDeck
from backend.models.daily_star_private import StarTarotDayUse, StarTarotDraw
from backend.services import daily_star_account as account
from backend.services import daily_star_activity
from backend.services import daily_star_deck as decks
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_tarot_trace as trace


class DrawRequest(account.BoundRequest):
    page_date: date
    request_id: UUID


def choose(cards, rand=randbelow):
    return cards[rand(len(cards))], decks.DIRECTIONS[rand(2)]


async def present(db, row):
    data = {"id": row.request_id, "date": str(row.business_date), "state": "drawn", "available": False}
    card = await db.get(StarTarotCard, (row.deck_version, row.card_id))
    deck = await db.get(StarTarotDeck, row.deck_version)
    if (
        not card
        or not deck
        or deck.state == "withdrawn"
        or card.state == "withdrawn"
        or card.asset.get("withdrawn")
        or getattr(card, row.direction).get("withdrawn")
    ):
        return data
    return {
        **data,
        "available": True,
        "card_id": row.card_id,
        "direction": row.direction,
        "deck_version": row.deck_version,
        "asset_version": row.asset_version,
        "ai_generated": card.asset.get("ai_generated") is True,
        **row.meaning_snapshot,
    }


async def today(db, uid, clock):
    generation = await account.owner_state(db, uid, "tarot.history")
    day = rt.business_day(clock)
    row = await db.get(StarTarotDraw, (uid, day))
    data = {"date": str(day), "account_id": uid, "generation": generation}
    if row:
        return {**data, **await present(db, row)}
    used = await db.get(StarTarotDayUse, (day, uid))
    deck = None if used or not (await rt.read_switches(db)).tarot else await decks.active_deck(db)
    return {
        **data,
        "state": "cleared" if used else "undrawn",
        "can_draw": bool(deck),
        **(
            {
                "card_back": deck[0].card_back["url"],
                "ai_generated": deck[0].card_back.get("ai_generated") is True,
            }
            if deck
            else {}
        ),
    }


async def draw(db, uid, body, clock, rand=randbelow):
    await account.owner_state(db, uid, "tarot.history", request=body, lock=True)
    req = str(body.request_id)
    row = await db.scalar(
        select(StarTarotDraw)
        .where(StarTarotDraw.user_id == uid, StarTarotDraw.request_id == req)
        .with_for_update()
    )
    if row:
        value = await present(db, row)
        value["trace_id"] = await trace.mark(
            db, uid, row.request_id, row.business_date, "idempotent", clock, row.deck_version
        )
        await db.commit()
        return value
    day = rt.business_day(clock)
    if body.page_date != day:
        await trace.mark(db, uid, req, body.page_date, "stale", clock)
        await db.commit()
        raise rt.StarGateError(ERR_STAR_STALE)
    row = await db.get(StarTarotDraw, (uid, day), with_for_update=True)
    if row:
        value = await present(db, row)
        value["trace_id"] = await trace.mark(
            db, uid, row.request_id, row.business_date, "idempotent", clock, row.deck_version
        )
        await db.commit()
        return value
    if await db.get(StarTarotDayUse, (day, uid), with_for_update=True):
        identifier = await trace.mark(db, uid, req, day, "cleared", clock)
        await db.commit()
        return {"date": str(day), "state": "cleared", "available": False, "trace_id": identifier}
    rt.require_open(await rt.read_switches(db, lock=True), "tarot.draw", "owner")
    current = await decks.active_deck(db)
    if not current:
        raise rt.StarGateError(ERR_STAR_UNAVAILABLE)
    deck, cards = current
    card, direction = choose(cards, rand)
    meaning = getattr(card, direction)
    if rt.business_day(clock) != day:
        raise rt.StarGateError(ERR_STAR_STALE)
    row = StarTarotDraw(
        user_id=uid,
        business_date=day,
        request_id=req,
        card_id=card.card_id,
        direction=direction,
        deck_version=deck.version,
        asset_version=card.asset["version"],
        created_at=clock().astimezone(timezone.utc).replace(tzinfo=None),
        meaning_snapshot={
            "name": card.name,
            "image": card.asset["url"],
            **{k: meaning[k] for k in ("keywords", "meaning", "inspiration")},
        },
    )
    db.add_all([row, StarTarotDayUse(business_date=day, user_id=uid)])
    await daily_star_activity.record(db, uid, day, "draw", req, row.created_at)
    identifier = await trace.mark(db, uid, req, day, "first_success", clock, deck.version)
    await db.commit()
    return {**await present(db, row), "trace_id": identifier}


async def history(db, uid, page, page_size):
    from sqlalchemy import func

    await account.owner_state(db, uid, "tarot.history")
    query = select(StarTarotDraw).where(StarTarotDraw.user_id == uid)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.scalars(
        query.order_by(StarTarotDraw.business_date.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    items = []
    for row in rows:
        data = await present(db, row)
        items.append(
            {
                k: v
                for k, v in data.items()
                if k in {"id", "date", "available", "name", "direction", "image", "asset_version"}
            }
        )
    return {"list": items, "total": total, "page": page, "page_size": page_size}


async def detail(db, uid, request_id):
    await account.owner_state(db, uid, "tarot.history")
    row = await db.scalar(
        select(StarTarotDraw).where(StarTarotDraw.user_id == uid, StarTarotDraw.request_id == str(request_id))
    )
    if not row:
        raise rt.StarGateError(ERR_STAR_UNAVAILABLE)
    return await present(db, row)
