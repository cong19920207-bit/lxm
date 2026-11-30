"""经过当前牌组/资源状态检查后读取私有 OSS。"""

from fastapi import HTTPException, Response
from starlette.concurrency import run_in_threadpool

from backend.models.daily_star import StarTarotCard, StarTarotDeck
from backend.services import daily_star_assets as assets
from backend.services import daily_star_runtime as rt


def bucket_factory():
    return assets.project_bucket


async def image_response(db, version, card, hash_prefix, open_bucket, *, draft=False):
    deck = await db.get(StarTarotDeck, version)
    if (
        not deck
        or deck.state == "withdrawn"
        or (
            not draft
            and (deck.state not in {"active", "retired"} or not (await rt.read_switches(db)).enabled)
        )
    ):
        raise HTTPException(404)
    if card == "back":
        asset = deck.card_back
    else:
        row = await db.get(StarTarotCard, (version, card))
        if not row or row.state == "withdrawn":
            raise HTTPException(404)
        asset = row.asset
    if (
        not assets.owns_asset(asset, version, card)
        or asset.get("withdrawn")
        or asset["version"] != hash_prefix
        or (not draft and not asset.get("approved"))
    ):
        raise HTTPException(404)
    try:
        data = await run_in_threadpool(lambda: assets.read_verified(open_bucket(), asset))
    except Exception:
        raise HTTPException(503, "图像暂时不可用") from None
    return Response(
        data,
        media_type="image/webp",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
