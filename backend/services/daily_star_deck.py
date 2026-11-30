"""RWS 大阿卡纳草稿与整组校验。牌义许可和图片权利独立。"""

import json
import re
from pathlib import Path

from sqlalchemy import select

from backend.models.daily_star import StarTarotCard, StarTarotDeck
from backend.services.daily_star_assets import owns_asset

DATA = json.loads((Path(__file__).parents[1] / "constants/daily_star_tarot/major.json").read_text())
CHINESE = json.loads(
    (Path(__file__).parents[1] / "constants/daily_star_tarot/meanings.zh-CN.json").read_text()
)
ARTWORK = json.loads(
    (Path(__file__).parents[1] / "constants/daily_star_tarot/artwork/lxm-night-v1/assets.json").read_text()
)
CANON = {card["id"]: card for card in DATA["cards"]}
DIRECTIONS = ("upright", "reversed")


async def import_draft(db, version):
    """将固定的 22 个稳定 ID 作为待翻译、待审核草稿，单独配置中文和图像。"""
    if await db.get(StarTarotDeck, version) is not None:
        raise ValueError("牌组版本已存在")
    images = ARTWORK["cards"] if version == ARTWORK["version"] else {}
    deck = StarTarotDeck(version=version, state="draft", card_back=dict(images.get("back", {})))
    db.add(deck)
    await db.flush()
    cards = []
    for row in DATA["cards"]:
        meanings = {
            key: {
                "source": DATA["source"],
                "license": DATA["license"],
                "release": DATA["release"],
                "source_keywords": row[key],
                "english": row["english"],
                **CHINESE["cards"][row["id"]][key],
                "approved": False,
            }
            for key in DIRECTIONS
        }
        card = StarTarotCard(
            deck_version=version,
            card_id=row["id"],
            position=row["position"],
            name=row["name"],
            state="draft",
            asset=dict(images.get(row["id"], {})),
            **meanings,
        )
        db.add(card)
        cards.append(card)
    await db.flush()
    return deck, cards


def valid_asset(asset, allow_test):
    return (
        isinstance(asset, dict)
        and asset.get("approved") is True
        and asset.get("verified") is True
        and bool(asset.get("rights"))
        and bool(asset.get("source"))
        and bool(asset.get("review"))
        and bool(asset.get("version"))
        and bool(re.fullmatch("[0-9a-f]{64}", str(asset.get("sha256", ""))))
        and (
            owns_asset(asset)
            or str(asset.get("url", "")).startswith("https://")
            or (allow_test and str(asset.get("url", "")).startswith("/static/daily-star-test/"))
        )
        and (allow_test or not asset.get("test_data"))
        and not asset.get("withdrawn")
    )


def validate_deck(deck, cards, *, allow_test=False):
    problems = []
    if not valid_asset(deck.card_back, allow_test):
        problems.append("card_back")
    seen = set()
    assets = set()
    if isinstance(deck.card_back, dict):
        assets.add(deck.card_back.get("url"))
    for card in cards:
        key = card.card_id
        ref = CANON.get(key)
        if (
            not ref
            or key in seen
            or card.position != ref["position"]
            or not isinstance(card.name, str)
            or not card.name.strip()
        ):
            problems.append(f"{key}.identity")
        seen.add(key)
        if card.state not in ("approved", "active"):
            problems.append(f"{key}.state")
        if not valid_asset(card.asset, allow_test) or card.asset.get("url") in assets:
            problems.append(f"{key}.asset")
        assets.add(card.asset.get("url") if isinstance(card.asset, dict) else None)
        for direction in DIRECTIONS:
            val = getattr(card, direction)
            path = f"{key}.{direction}"
            if not isinstance(val, dict):
                problems.append(path)
                continue
            words = val.get("keywords")
            if (
                not isinstance(words, list)
                or not 2 <= len(words) <= 4
                or not all(isinstance(w, str) and w.strip() for w in words)
            ):
                problems.append(path + ".keywords")
            for field in ("meaning", "inspiration", "source", "license", "translation", "review"):
                if not isinstance(val.get(field), str) or not val[field].strip():
                    problems.append(path + "." + field)
            if (
                val.get("approved") is not True
                or val.get("withdrawn")
                or (val.get("test_data") and not allow_test)
            ):
                problems.append(path + ".approval")
    problems.extend(f"{key}.missing" for key in CANON if key not in seen)
    return problems


async def deck_cards(db, version):
    return list(
        await db.scalars(
            select(StarTarotCard)
            .where(StarTarotCard.deck_version == version)
            .order_by(StarTarotCard.position)
        )
    )


async def active_deck(db):
    decks = list(await db.scalars(select(StarTarotDeck).where(StarTarotDeck.state == "active").limit(2)))
    if len(decks) != 1:
        return None
    deck = decks[0]
    cards = await deck_cards(db, deck.version)
    if validate_deck(deck, cards, allow_test=db.info.get("daily_star_test_data") is True):
        return None
    return deck, cards
