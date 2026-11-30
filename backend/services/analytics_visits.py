"""V1 visit reports use the confirmed page and the current event-to-visit link."""
from collections import defaultdict
from datetime import timedelta
from itertools import groupby

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from backend.models.visitor import VisitorEvent
from backend.services.analytics_coverage import CoverageWindow, FEATURES
from backend.services.visitor_reports import DETAIL_TTL


def measure(coverage, numerator, denominator=None, *, ratio=False):
    value = numerator
    if not coverage.spans:
        numerator = denominator = value = None
    elif ratio:
        value = numerator / denominator if denominator else None
    return {"value": value, "numerator": numerator, "denominator": denominator, "coverage": coverage.describe()}


def disjoint_intervals(rows):
    """Keep each instant once per device. The most recent foreground start owns an overlap."""
    cuts = defaultdict(list)
    for row in rows:
        cuts[row.visitor_id].extend(((row.interval_start, True, row), (row.occurred_at, False, row)))
    for device, endpoints in cuts.items():
        active = {}
        previous = None
        for at, simultaneous in groupby(sorted(endpoints, key=lambda point: point[0]), key=lambda point: point[0]):
            if active and previous < at:
                owner = max(active.values(), key=lambda item: (item.interval_start, item.event_id))
                yield device, owner.entry, owner.visit_id, previous, at
            for _, begins, item in simultaneous:
                if begins:
                    active[item.event_id] = item
                else:
                    active.pop(item.event_id, None)
            previous = at


class VisitFacts:
    def __init__(self, db, first, last, now, device=None):
        self.db = db
        self.window = CoverageWindow(db, first, last, now)
        self.cutoff = now - DETAIL_TTL
        event = VisitorEvent
        query = select(event.event_id, event.visitor_id, event.visit_id, event.entry,
                       event.occurred_at, event.identity).where(
            event.action == "page_seen", event.occurred_at >= self.window.start,
            event.occurred_at < self.window.end, event.occurred_at > self.cutoff)
        if device is not None:
            query = query.where(event.visitor_id == device)
        self.pages = list(db.execute(query.order_by(event.occurred_at, event.event_id)))
        self.device = device
        self._intervals = None

    def coverage(self, key):
        return self.window.for_metric(key, available_from=self.cutoff)

    def intervals(self):
        if self._intervals is None:
            event, page = VisitorEvent, aliased(VisitorEvent)
            query = select(event.event_id, event.visitor_id, page.entry, page.visit_id,
                           event.interval_start, event.occurred_at).join(page, page.event_id == event.parent_event_id).where(
                event.action == "foreground", page.action == "page_seen", page.visit_id.is_not(None),
                event.interval_start < self.window.end, event.occurred_at > max(self.window.start, self.cutoff))
            if self.device is not None:
                query = query.where(event.visitor_id == self.device)
            self._intervals = list(disjoint_intervals(self.db.execute(query)))
        return self._intervals

    def devices(self, c, entry=None):
        return {p.visitor_id for p in self.pages if p.visitor_id and c.contains(p.occurred_at)
                and (p.entry == entry if entry else p.entry.startswith("main/"))}

    def seconds(self, c, entry=None):
        duration = timedelta()
        for _, page, _, start, end in self.intervals():
            if entry and page != entry:
                continue
            for lower, upper in c.spans:
                left, right = max(start, lower), min(end, upper)
                if left < right:
                    duration += right - left
        return duration.total_seconds()

    def duration(self):
        def reading(c, entry=None):
            seconds = self.seconds(c, entry)
            devices = len(self.devices(c, entry))
            total_coverage = self.coverage("main.duration")
            return {"total": measure(total_coverage, self.seconds(total_coverage, entry)),
                    "average": measure(c, seconds, devices, ratio=True)}
        return {"all": reading(self.coverage("main.average_seconds")),
                "pages": {key: reading(self.coverage(f"{key}.average_seconds"), "main/"+key)
                          for key in (*FEATURES, "index", "login", "settings")}}

    def end_visits(self, coverage, movements):
        # An observed transition with no confirmed destination leaves an unknown end.
        # At identical instants the visible page resolves the transition.
        latest, visited = {}, defaultdict(set)
        for row in movements:
            if coverage.contains(row.occurred_at):
                latest[row.visit_id] = (row.occurred_at, False, row.event_id, "unknown")
        for row in self.pages:
            if not row.visit_id or not row.entry.startswith("main/") or not coverage.contains(row.occurred_at):
                continue
            page = row.entry.removeprefix("main/")
            observed = (row.occurred_at, True, row.event_id, page)
            if row.visit_id not in latest or observed > latest[row.visit_id]:
                latest[row.visit_id] = observed
            visited[row.visit_id].add(page)
        return {key: (last[-1], visited[key]) for key, last in latest.items()}

    def movements(self):
        e = VisitorEvent
        query = select(e.event_id, e.visit_id, e.occurred_at).where(
            e.kind.in_(("open", "return", "navigate")), e.entry.like("main/%"), e.visit_id.is_not(None),
            e.occurred_at >= self.window.start, e.occurred_at > self.cutoff, e.occurred_at < self.window.end)
        if self.device is not None:
            query = query.where(e.visitor_id == self.device)
        return self.db.execute(query.order_by(e.occurred_at, e.event_id)).all()

    def ends(self):
        movements = self.movements()
        c = self.coverage("main.ends")
        all_visits = self.end_visits(c, movements)
        pages = (*FEATURES, "index", "login", "settings", "unknown")
        by_page = {key: measure(c, sum(last == key for last, _ in all_visits.values())) for key in pages}
        features = {}
        for feature in FEATURES:
            common = self.coverage(feature + ".exit_rate")
            visits = self.end_visits(common, movements)
            numerator = sum(last == feature for last, _ in visits.values())
            denominator = sum(feature in seen for _, seen in visits.values())
            features[feature] = measure(common, numerator, denominator, ratio=True)
        return {"distribution": by_page, "features": features}

    def overview(self):
        def business(c):
            return {row.visitor_id for row in self.pages if row.visitor_id and c.contains(row.occurred_at)
                    and row.entry.removeprefix("main/") in FEATURES}

        def opens(key, *conditions):
            c = self.coverage(key)
            n = self.db.scalar(select(func.count()).select_from(VisitorEvent).where(
                VisitorEvent.kind == "open", c.where(VisitorEvent.occurred_at), *conditions)) if c.spans else None
            return measure(c, n)

        main = self.coverage("main.devices")
        functions = self.coverage("main.business_devices")
        common = self.coverage("main.business_rate")
        return {"devices": measure(main, len(self.devices(main))),
                "business_devices": measure(functions, len(business(functions))),
                "business_rate": measure(common, len(business(common)), len(self.devices(common)), ratio=True),
                "unidentified_opens": opens("main.unidentified", VisitorEvent.visitor_id.is_(None), VisitorEvent.entry.like("main/%")),
                "public_opens": opens("public.opens", VisitorEvent.entry == "public/feed")}

    def feature_rows(self):
        rows = []
        for feature in FEATURES:
            entry = "main/" + feature
            devices = self.coverage(feature+".devices")
            rate = self.coverage(feature+".rate")
            freq = self.coverage(feature+".frequency")
            timed = self.coverage(feature+".average_seconds")
            visits = {row.visit_id for row in self.pages if row.entry == entry and row.visit_id and freq.contains(row.occurred_at)}
            rows.append({"feature": feature, "rank": None, "devices": measure(devices, len(self.devices(devices, entry))),
                         "visits": measure(freq, len(visits)),
                         "rate": measure(rate, len(self.devices(rate, entry)), len(self.devices(rate)), ratio=True),
                         "frequency": measure(freq, len(visits), len(self.devices(freq, entry)), ratio=True),
                         "average_seconds": measure(timed, self.seconds(timed, entry), len(self.devices(timed, entry)), ratio=True)})
        def order(row):
            rate = row["rate"]
            comparable = rate["coverage"]["status"] == "complete" and rate["value"] is not None
            return not comparable, -(rate["value"] or 0) if comparable else 0
        rows.sort(key=order)
        for index, row in enumerate(rows, 1):
            if not order(row)[0]:
                row["rank"] = index
        return rows
