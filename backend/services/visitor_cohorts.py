"""Increment cohort counters while the input event and its original visit still exist."""
from datetime import timedelta

from sqlalchemy import select

from backend.models.visitor import VisitorCohortDay, VisitorDevice, VisitorEvent

OFFSETS = (1, 7, 14, 30)
MASK = (1 << 31) - 1


def _tally(db, day, mask, known, delta):
    total = db.get(VisitorCohortDay, day)
    if total is None:
        total = VisitorCohortDay(day=day, firsts=0, uncertain=0, d1=0, d7=0, d14=0, d30=0)
        db.add(total)
        db.flush()
    if not known:
        total.uncertain += delta
        return
    total.firsts += delta
    for n in OFFSETS:
        if mask & (1 << n):
            key = "d" + str(n)
            setattr(total, key, getattr(total, key) + delta)


def _add_day(db, device, day):
    first, mask = device.main_first_day, device.main_days_mask or 0
    offset = (day-first).days if first else 0
    if offset > 30:
        return
    new_first = min(first, day) if first else day
    if offset < 0:
        new_mask = ((mask << -offset) & MASK) | 1
    else:
        new_mask = mask | (1 << offset)
    if first == new_first and mask == new_mask:
        return
    if first:
        _tally(db, first, mask, device.cohort_origin_known, -1)
    _tally(db, new_first, new_mask, device.cohort_origin_known, 1)
    device.main_first_day, device.main_days_mask = new_first, new_mask


def capture(db, event, first_visit_today):
    if not event.visitor_id or not event.visit_id:
        return
    if event.action == "page_seen":
        if not event.entry.startswith("main/"):
            return
    elif first_visit_today:
        # The visible-page receipt can reach us before its opening.
        linked = db.scalar(select(VisitorEvent.event_id).where(
            VisitorEvent.visitor_id == event.visitor_id, VisitorEvent.day == event.day,
            VisitorEvent.action == "page_seen", VisitorEvent.entry.like("main/%"),
            VisitorEvent.visit_id.is_not(None)).limit(1))
        if linked is None:
            return
    else:
        return
    device = db.get(VisitorDevice, event.visitor_id)
    if device and event.occurred_at - device.last_at < timedelta(days=90):
        _add_day(db, device, event.day)


def reconcile_device(db, device, now):
    """Replay retained days. A legacy lifetime needs proof back to its recorded birth."""
    from backend.services.analytics_coverage import CoverageWindow
    from backend.services.visitor_events import beijing_day, lock_activation
    from backend.services.visitor_reports import DETAIL_TTL
    lock_activation(db)
    if not device.cohort_origin_known and device.first_at > now-DETAIL_TTL:
        window = CoverageWindow(db, beijing_day(device.first_at), beijing_day(now), now)
        c = window.for_metric("main.devices")
        if any(a <= device.first_at and b >= now for a,b in c.spans):
            if device.main_first_day:
                _tally(db, device.main_first_day, device.main_days_mask, False, -1)
                _tally(db, device.main_first_day, device.main_days_mask, True, 1)
            device.cohort_origin_known = True
    days = db.scalars(select(VisitorEvent.day).where(
        VisitorEvent.visitor_id == device.visitor_id, VisitorEvent.occurred_at >= device.first_at,
        VisitorEvent.occurred_at > now-DETAIL_TTL, VisitorEvent.occurred_at <= now,
        VisitorEvent.visit_id.is_not(None), VisitorEvent.action == "page_seen",
        VisitorEvent.entry.like("main/%")).distinct().order_by(VisitorEvent.day))
    for day in days:
        _add_day(db, device, day)
    db.flush()


def retention(db, first_day, last_day, now):
    from backend.services.analytics_coverage import CoverageWindow
    from backend.services.visitor_events import beijing_day
    from backend.services.visitor_reports import aggregate_floor

    today = beijing_day(now)
    rows = []
    day = first_day
    while day <= last_day:
        total = db.get(VisitorCohortDay, day)
        origin = CoverageWindow(db, day, day, now).for_metric("main.cohort_origin")
        firsts = total.firsts if total else 0
        if day < aggregate_floor(today) or origin.status != "complete" or (total and total.uncertain and not firsts):
            firsts = None
        rates = {}
        for n in OFFSETS:
            target = day + timedelta(days=n)
            hits = value = None
            if target > today:
                state = "not_due"
            else:
                observation = CoverageWindow(db, target, target, now).for_metric("main.return_day")
                if firsts is None or observation.status != "complete":
                    state = "uncollected"
                elif total and total.uncertain:
                    state = "partial"
                else:
                    state = "observing" if target == today else "complete"
                if firsts is not None and observation.status == "complete":
                    hits = getattr(total, "d"+str(n)) if total else 0
                    value = hits/firsts if firsts else None
            rates["d"+str(n)] = {"status": state, "denominator": firsts, "numerator": hits, "value": value}
        rows.append({"day": str(day), "firsts": firsts, "uncertain": total.uncertain if total else 0, "rates": rates})
        day += timedelta(days=1)
    return rows
