"""Intersect explicitly evidenced UTC intervals before selecting metric facts."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, func, or_, select

from backend.models.visitor import VisitorCoverage, VisitorEvent
from backend.services.visitor_events import BEIJING, beijing_day, lock_activation
from backend.services.visitor_reports import iso

FEATURES = ("chat", "feed", "diary", "memory", "relationship", "pet", "xingyu")
READ_SOURCES = ("main_login", "main_guest", "public")
WISH_ACTIONS = ("create", "edit", "realize", "reflect", "undo", "archive", "restore", "delete")

# Each name describes an independently verifiable stream. An old global
# activation or the first event in a stream never creates a coverage interval.
METRICS = {
    "main.devices": ("main.pages",),
    "main.unidentified": ("main.opens",),
    "public.opens": ("public.opens",),
    "main.business_devices": tuple("page." + f for f in FEATURES),
    "main.business_rate": ("main.pages", *("page." + f for f in FEATURES)),
    "main.duration": ("foreground.time",),
    "main.average_seconds": ("foreground.time", "main.pages"),
    "main.ends": ("main.pages", "visit.attribution"),
    "main.retention": ("main.cohorts", "main.returns"),
    "main.cohort_origin": ("main.cohorts",), "main.return_day": ("main.returns",),
    "chat.starts": ("chat.starts", "visit.attribution"),
    "chat.rounds": ("chat.starts", "chat.success", "visit.attribution"),
    "feed.likes": ("feed.likes",), "feed.comments": ("feed.comments",),
    "star.today_rate": ("star.today_page", "star.today_shown"),
    "star.public_message": ("star.public_message_shown",),
    "star.personal_message": ("star.personal_message_shown",),
    "star.draw_rate": ("star.open_intervals", "star.account_pages", "star.draw_members"),
    "star.draw_members": ("star.draw_members",),
    "star.device_return": ("star.device_pages",),
    "star.account_return": ("star.account_pages",),
    "star.content": ("star.content",), "star.generation": ("star.generation",),
    "star.model_usage": ("star.model_usage",), "star.wish_stock": ("star.wish_stock",),
}
for feature in FEATURES:
    page = "page." + feature
    METRICS.update({
        f"{feature}.devices": (page,), f"{feature}.rate": (page, "main.pages"),
        f"{feature}.frequency": (page, "visit.attribution"),
        f"{feature}.average_seconds": (page, "foreground.time"),
        f"{feature}.exit_rate": (page, "main.pages", "visit.attribution"),
    })
for name in ("select_page", "guest_pick", "saved_sign", "skip", "public_history", "public_record",
             "tarot_history", "tarot_record", "first_draw", "interpretation", "reopen", "wishes", "wish"):
    METRICS["star." + name] = ("star." + name,)
for auxiliary in ("index", "login", "settings"):
    METRICS[auxiliary + ".average_seconds"] = ("main.pages", "foreground.time")
for action in WISH_ACTIONS:
    METRICS["wish." + action + ".count"] = ("wish." + action + ".count",)
    METRICS["wish." + action + ".accounts"] = ("wish." + action + ".members",)
for origin in READ_SOURCES:
    METRICS["feed.read." + origin] = ("feed.read." + origin, "visit.attribution")
METRICS["feed.read.total"] = (*("feed.read." + origin for origin in READ_SOURCES), "visit.attribution")
SOURCES = frozenset(source for dependencies in METRICS.values() for source in dependencies)


def midnight(day):
    return datetime.combine(day, time.min) - BEIJING.utcoffset(None)


def unite(spans):
    merged = []
    for start, end in sorted(spans):
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    return merged


def intersect(left, right):
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        if max(a, c) < min(b, d):
            result.append((max(a, c), min(b, d)))
        if b <= d:
            i += 1
        if d <= b:
            j += 1
    return result


@dataclass
class Coverage:
    start: datetime
    end: datetime
    spans: list
    evidence: dict

    @property
    def status(self):
        if not self.spans:
            return "uncollected"
        return "complete" if self.spans == [(self.start, self.end)] else "partial"

    def contains(self, at):
        return any(start <= at < end for start, end in self.spans)

    def where(self, column):
        if not self.spans:
            return False
        return or_(*(and_(column >= a, column < b) for a, b in self.spans))

    def describe(self):
        return {"status": self.status, "as_of": iso(self.end),
                "covered_from": iso(self.spans[0][0]) if self.spans else None,
                "covered_until": iso(self.spans[-1][1]) if self.spans else None,
                "intervals": [[iso(a), iso(b)] for a, b in self.spans], "sources": self.evidence}

    def observation_devices(self, db, action):
        if not self.spans:
            return None
        return db.scalar(select(func.count(func.distinct(VisitorEvent.visitor_id))).where(
            self.where(VisitorEvent.occurred_at), VisitorEvent.kind == "observe", VisitorEvent.action == action))


class CoverageWindow:
    """One consistent report window, including any gaps between releases."""
    def __init__(self, db, first: date, last: date, now: datetime):
        if first > last or last > beijing_day(now):
            raise ValueError("日期超出可查范围")
        self.start = midnight(first)
        self.end = min(midnight(last + timedelta(days=1)), now)
        self.current = self.end == now
        self.sources = {}
        for row in db.scalars(select(VisitorCoverage).where(
                VisitorCoverage.starts_at < self.end, VisitorCoverage.ends_at > self.start
        ).order_by(VisitorCoverage.source, VisitorCoverage.starts_at)):
            self.sources.setdefault(row.source, []).append(row)

    def for_metric(self, metric, *, available_from=None):
        end = self.end
        if self.current:
            # Only completed probes contribute time. Use their common confirmed
            # cutoff for a still-live metric instead of estimating the open tail.
            checked = []
            for source in METRICS[metric]:
                latest = max((r.ends_at for r in self.sources.get(source, []) if r.evidence.startswith("live/")),default=None)
                if latest is None or not timedelta(0) <= self.end-latest <= timedelta(seconds=90):
                    break
                checked.append(latest)
            if len(checked) == len(METRICS[metric]):
                end = min(checked)
        spans = [(self.start, end)]
        if available_from is not None:
            spans = intersect(spans, [(available_from, self.end)])
        evidence = {}
        for source in METRICS[metric]:
            rows = self.sources.get(source, [])
            evidence[source] = [row.evidence for row in rows]
            spans = intersect(spans, unite((r.starts_at, r.ends_at) for r in rows))
        return Coverage(self.start, end, spans, evidence)


def record_coverage(db, source, start, end, evidence):
    """Register a verified interval. Replaying the same source/start corrects its end."""
    if source not in SOURCES or start >= end or not evidence or len(evidence) > 120:
        raise ValueError("覆盖来源、时间或证据编号无效")
    lock_activation(db)
    db.merge(VisitorCoverage(source=source, starts_at=start, ends_at=end, evidence=evidence))
    db.flush()
