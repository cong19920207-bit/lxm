from hashlib import sha256

import pytest
from PIL import Image

from backend.services import daily_star_deck as deck
from tests.daily_star_deck_fixture import ready_deck
from tests.daily_star_fixtures import star_store

pytestmark = pytest.mark.asyncio


async def test_only_draft_until_approved(star_store):
    sessions, _ = star_store
    async with sessions.begin() as db:
        group, cards = await deck.import_draft(db, "source-v2")
        assert len(cards) == 22 and group.state == "draft"
        assert deck.validate_deck(group, cards) and await deck.active_deck(db) is None
        assert all(c.upright["license"] == "MIT" and c.upright["release"] == "v2.0.0" for c in cards)


async def test_complete_group_and_readable_assets(star_store, ready_deck):
    sessions, _ = star_store
    async with sessions() as db:
        group, cards = await deck.active_deck(db)
        assert len(cards) == 22 and len({c.position for c in cards}) == 22
        assert len([getattr(c, f) for c in cards for f in deck.DIRECTIONS]) == 44
        for asset in [group.card_back] + [c.asset for c in cards]:
            path = ready_deck / asset["url"].split("/")[-1]
            assert sha256(path.read_bytes()).hexdigest() == asset["sha256"]
            with Image.open(path) as im:
                im.verify()
        assert len(list(ready_deck.glob("*.png"))) == 23
        assert deck.validate_deck(group, cards, allow_test=False)
        assert deck.validate_deck(group, cards, allow_test=True) == []


async def test_precise_missing_terms_rights_and_duplicate(star_store, ready_deck):
    sessions, _ = star_store
    async with sessions() as db:
        group, cards = await deck.active_deck(db)
        group.card_back = {}
        cards[0].reversed = {}
        cards[1].upright = {**cards[1].upright, "keywords": ["一"]}
        cards[2].reversed = {**cards[2].reversed, "keywords": ["一"] * 5}
        cards[3].asset = {**cards[3].asset, "rights": ""}
        cards[4].upright = {**cards[4].upright, "translation": ""}
        verdict = deck.validate_deck(group, cards + [cards[5]], allow_test=True)
        assert {
            "card_back",
            "major-00.reversed.meaning",
            "major-01.upright.keywords",
            "major-02.reversed.keywords",
            "major-03.asset",
            "major-04.upright.translation",
            "major-05.identity",
        } <= set(verdict)
