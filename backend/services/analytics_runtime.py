"""Extend commissioned evidence only across consecutive successful release probes."""
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import httpx
from sqlalchemy import select

from backend.models.visitor import VisitorCoverage
from backend.services.visitor_events import lock_activation

PROFILE = Path("/app/analytics-release.json")
previous = {}


def checkpoint(db, proof, sources, at, prior, *, healthy):
    if not healthy:
        return {}
    lock_activation(db)
    armed = set(db.scalars(select(VisitorCoverage.source).where(
        VisitorCoverage.evidence == proof).distinct()))
    state = {}
    for source in armed.intersection(sources):
        last = prior.get(source)
        start = at
        if last and timedelta(0) < at - last[1] <= timedelta(seconds=90):
            start = last[0]
            db.merge(VisitorCoverage(source=source, starts_at=start, ends_at=at, evidence=proof))
        state[source] = (start, at)
    return state


async def probes_pass(client, probes):
    for probe in probes:
        try:
            response = await client.get(probe["url"], headers=probe.get("headers", {}))
        except httpx.HTTPError:
            return False
        if response.status_code != probe.get("status", 200):
            return False
        if "digest" in probe and sha256(response.content).hexdigest() != probe["digest"]:
            return False
        if "contains" in probe and probe["contains"] not in response.text:
            return False
    return bool(probes)


async def check_release(sessions):
    if not PROFILE.is_file():
        return
    profile = json.loads(PROFILE.read_text())
    groups = profile["groups"]
    async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
        results = await asyncio.gather(*(probes_pass(client, group["probes"]) for group in groups))
    at = datetime.now(timezone.utc).replace(tzinfo=None)
    for group, healthy in zip(groups, results):
        proof = profile["evidence"] + "/" + group["name"]
        async with sessions.begin() as db:
            state = await db.run_sync(checkpoint, proof, group["sources"], at, previous.get(proof, {}), healthy=healthy)
        previous[proof] = state
