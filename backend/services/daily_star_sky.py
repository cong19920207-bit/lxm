"""目标业务日正午的地心视黄经及可复用的天象快照。"""

import math
from datetime import date
from importlib.metadata import version
from itertools import combinations

from astronomy import Body, Ecliptic, GeoVector, MoonPhase, Time
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.models.daily_star import StarSkySnapshot
from backend.services.daily_star_runtime import reference_utc

BODIES = (Body.Sun, Body.Moon, Body.Mercury, Body.Venus, Body.Mars, Body.Jupiter, Body.Saturn)
SIGNS = (
    "aries",
    "taurus",
    "gemini",
    "cancer",
    "leo",
    "virgo",
    "libra",
    "scorpio",
    "sagittarius",
    "capricorn",
    "aquarius",
    "pisces",
)
PHASES = ("新月", "娥眉月", "上弦月", "盈凸月", "满月", "亏凸月", "下弦月", "残月")
ASPECTS = (0, 60, 90, 120, 180)
ORB = 5.0
STATIONARY_LIMIT = 0.01
COORDINATES = "geocentric-apparent-true-ecliptic-of-date"
SKY_RULE_VERSION = "sky-1"
LIBRARY_VERSION = version("astronomy-engine")


def sign_index(longitude: float) -> int:
    return math.floor((longitude % 360) / 30) % 12


def displacement(start: float, end: float) -> float:
    return (end - start + 180) % 360 - 180


def direction(start: float, end: float) -> str:
    change = displacement(start, end)
    if abs(change) <= STATIONARY_LIMIT:
        return "uncertain"
    return "direct" if change > 0 else "retrograde"


def matching_aspects(positions: dict) -> list:
    hits = []
    for left, right in combinations((b.name for b in BODIES if b.name in positions), 2):
        distance = abs(displacement(positions[left]["longitude"], positions[right]["longitude"]))
        nearest = min(ASPECTS, key=lambda angle: abs(angle - distance))
        deviation = abs(nearest - distance)
        if deviation <= ORB:
            hits.append(
                {"left": left, "right": right, "angle": nearest, "distance": distance, "deviation": deviation}
            )
    # 相同偏差时，保持上方固定天体编号顺序。
    return sorted(hits, key=lambda entry: entry["deviation"])


def longitude(body: Body, instant: Time) -> float:
    return Ecliptic(GeoVector(body, instant, True)).elon % 360


def calculate(day: date) -> dict:
    when = reference_utc(day)
    instant = Time.Make(when.year, when.month, when.day, when.hour, when.minute, when.second)
    positions = {}
    for body in BODIES:
        value = longitude(body, instant)
        item = {"longitude": value, "sign_index": sign_index(value)}
        if body not in (Body.Sun, Body.Moon):
            item["direction"] = direction(
                longitude(body, instant.AddDays(-0.5)), longitude(body, instant.AddDays(0.5))
            )
        positions[body.name] = item
    phase = math.floor(((MoonPhase(instant) + 22.5) % 360) / 45)
    return {"positions": positions, "aspects": matching_aspects(positions), "moon_phase": PHASES[phase]}


async def snapshot_for_day(db, day: date, *, retry_failed=False):
    query = select(StarSkySnapshot).where(StarSkySnapshot.business_date == day)
    row = await db.scalar(query)
    if row is None:
        try:
            async with db.begin_nested():
                row = StarSkySnapshot(
                    business_date=day,
                    reference_utc=reference_utc(day).replace(tzinfo=None),
                    coordinates=COORDINATES,
                    library_version=LIBRARY_VERSION,
                    rule_version=SKY_RULE_VERSION,
                    status="pending",
                )
                db.add(row)
                await db.flush()
        except IntegrityError:
            row = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
            if row is None:
                raise
    elif row.status == "failed" and retry_failed:
        row = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if row.status == "ready" or (row.status == "failed" and not retry_failed):
        return row
    try:
        values = calculate(day)
    except Exception:
        row.status, row.error_code = "failed", "calculation"
        row.positions = row.aspects = row.moon_phase = None
    else:
        row.positions, row.aspects, row.moon_phase = (
            values["positions"],
            values["aspects"],
            values["moon_phase"],
        )
        row.status, row.error_code = "ready", None
    row.library_version, row.rule_version = LIBRARY_VERSION, SKY_RULE_VERSION
    await db.flush()
    return row
