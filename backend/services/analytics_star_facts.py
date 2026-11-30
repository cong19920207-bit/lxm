"""Record only the effective gate and bounded, content-free success facts."""
from datetime import datetime, timezone
from hashlib import sha256
import hmac
from uuid import uuid4

from backend.config import get_jwt_secret
from backend.models.visitor import VisitorStarAction, VisitorTarotGate


def member_key(action, uid):
    return hmac.new(get_jwt_secret().encode(), f"usage-v1/{action}/{uid}".encode(), sha256).hexdigest()


def success(db, uid, action, instant):
    if instant.tzinfo:
        instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
    db.add(VisitorStarAction(id=str(uuid4()), action=action, occurred_at=instant, member=member_key(action,uid)))


async def gate(db, stream, enabled, instant):
    if instant.tzinfo:
        instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
    await db.merge(VisitorTarotGate(stream=stream, effective_at=instant, enabled=enabled))


async def deck_changed(db):
    from backend.services.daily_star_deck import active_deck
    await db.flush()
    await gate(db, "deck", bool(await active_deck(db)), datetime.now(timezone.utc))


async def snapshot_gate(db, at):
    from backend.services.daily_star_deck import active_deck
    from backend.services.daily_star_runtime import read_switches
    switches = await read_switches(db, lock=True)
    await gate(db, "switch", switches.enabled and switches.tarot, at)
    await gate(db, "deck", bool(await active_deck(db)), at)
