"""Per-post device/visit unions and current business records in a Beijing period."""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select

from backend.models import FeedComment, FeedLike, FeedPost
from backend.models.visitor import VisitorEvent
from backend.services.analytics_coverage import READ_SOURCES


def post_report(facts, page=1, page_size=30):
    db = facts.db
    # scheduled_publish_time uses a Beijing wall clock. Business interaction
    # created_at and visitor observations both use naive UTC.
    eligible = (FeedPost.generation_status == "ready",
                FeedPost.scheduled_publish_time < facts.window.end + timedelta(hours=8))
    total = db.scalar(select(func.count(FeedPost.id)).where(*eligible))
    ids = db.scalars(select(FeedPost.id).where(*eligible).order_by(FeedPost.id.desc())
                     .offset((page-1)*page_size).limit(page_size)).all()
    origins = (*READ_SOURCES, "total")
    coverage = {origin: facts.coverage("feed.read."+origin) for origin in origins}
    readings = defaultdict(lambda: (set(), set()))
    e = VisitorEvent
    for post, entry, actor, device, visit, at in db.execute(select(
            e.subject_id, e.entry, e.identity, e.visitor_id, e.visit_id, e.occurred_at).where(
            e.action == "post_read", e.subject_id.in_(ids), e.visitor_id.is_not(None), e.visit_id.is_not(None),
            e.occurred_at >= facts.window.start, e.occurred_at < facts.window.end, e.occurred_at > facts.cutoff)):
        if entry == "public/feed" and actor == "guest":
            origin = "public"
        elif entry == "main/feed" and (actor == "guest" or actor.isdecimal()):
            origin = "main_guest" if actor == "guest" else "main_login"
        else:
            continue
        for source in (origin, "total"):
            if coverage[source].contains(at):
                devices, visits = readings[post, source]
                devices.add(device)
                visits.add(visit)
    interactions = {}
    for key, model in (("likes", FeedLike), ("comments", FeedComment)):
        c = coverage[key] = facts.window.for_metric("feed."+key)
        query = select(model.post_id, func.count(model.id)).where(
            model.post_id.in_(ids), c.where(model.created_at)).group_by(model.post_id)
        if model is FeedComment:
            query = query.where(model.is_hidden == 0)
        interactions[key] = dict(db.execute(query).all())
    rows = []
    for pid in ids:
        row = {"post_id": pid}
        for source in origins:
            devices, visits = readings[pid, source]
            row[source] = {"devices": len(devices) if coverage[source].spans else None,
                           "visits": len(visits) if coverage[source].spans else None}
        for key, counts in interactions.items():
            row[key] = counts.get(pid, 0) if coverage[key].spans else None
        rows.append(row)
    return {"rows": rows, "total": total, "page": page, "page_size": page_size,
            "coverage": {k: c.describe() for k,c in coverage.items()}}
