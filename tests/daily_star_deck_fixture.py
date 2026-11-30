"""生成带 TEST DATA 字样和各自编号的隔离图片。仅测试会话接受该牌库。"""

from hashlib import sha256
from io import BytesIO

import pytest_asyncio
from PIL import Image, ImageDraw

from backend.services import daily_star_deck as decks


def fixture_asset(folder, name):
    image = Image.new("RGB", (96, 150), "#29263e")
    pen = ImageDraw.Draw(image)
    pen.rectangle((5, 5, 90, 144), outline="#e1c79e", width=2)
    pen.text((15, 53), name, fill="white")
    pen.text((15, 95), "TEST DATA", fill="white")
    data = BytesIO()
    image.save(data, format="PNG")
    path = folder / (name + ".png")
    path.write_bytes(data.getvalue())
    return {
        "url": f"/static/daily-star-test/{name}.png",
        "version": name + "-v1",
        "approved": True,
        "verified": True,
        "source": "测试数据·程序绘制",
        "rights": "测试数据·原创几何示意",
        "review": "隔离测试",
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "test_data": True,
    }


async def seed_deck(db, folder, version="test-deck-1"):
    deck, cards = await decks.import_draft(db, version)
    deck.card_back = fixture_asset(folder, "back")
    for card in cards:
        card.asset = fixture_asset(folder, card.card_id)
        card.state = "approved"
        for direction, words in (("upright", ["留意", "尝试"]), ("reversed", ["暂停", "回顾"])):
            old = getattr(card, direction)
            meaning = {
                **old,
                "keywords": words,
                "meaning": f"测试数据·{card.name}·{words[0]}自己的节奏。",
                "inspiration": f"测试数据·今天可以{words[1]}一件小事。",
                "review": "隔离夹具",
                "translation": "zh-test-1",
                "approved": True,
                "test_data": True,
            }
            setattr(card, direction, meaning)
    deck.state = "active"
    await db.flush()
    return deck, cards


@pytest_asyncio.fixture
async def ready_deck(star_store, tmp_path):
    sessions, _ = star_store
    async with sessions.begin() as db:
        await seed_deck(db, tmp_path)
    return tmp_path
