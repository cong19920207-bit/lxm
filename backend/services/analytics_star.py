"""Daily Star usage. All ratios intersect their independent source intervals."""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select

from backend.models.daily_star_private import StarActivityCount, StarWishDayCount
from backend.models.visitor import VisitorEvent, VisitorStarAction, VisitorTarotGate
from backend.services.analytics_coverage import Coverage, CoverageWindow, WISH_ACTIONS, intersect, midnight, unite
from backend.services.analytics_star_facts import member_key
from backend.services.analytics_visits import VisitFacts, measure
from backend.services.visitor_events import beijing_day


def dates(first, last):
    while first <= last:
        yield first
        first += timedelta(days=1)


def restrict(c, spans):
    return Coverage(c.start, c.end, intersect(c.spans, unite(spans)), c.evidence)


def gate_periods(db, start, end):
    # Each stream needs a preceding known state. A later verified transition
    # establishes only its own suffix, never the missing beginning of a day.
    results = {}
    for stream in ("switch", "deck"):
        q = select(VisitorTarotGate).where(VisitorTarotGate.stream == stream)
        prior = db.scalar(q.where(VisitorTarotGate.effective_at <= start)
                          .order_by(VisitorTarotGate.effective_at.desc()).limit(1))
        later = list(db.scalars(q.where(VisitorTarotGate.effective_at > start, VisitorTarotGate.effective_at < end)
                                .order_by(VisitorTarotGate.effective_at)))
        rows = ([prior] if prior else []) + later
        results[stream] = [(max(r.effective_at,start), rows[i+1].effective_at if i+1<len(rows) else end, r.enabled)
                           for i,r in enumerate(rows)]
    opened = intersect(unite((a,b) for a,b,v in results["switch"] if v),
                       unite((a,b) for a,b,v in results["deck"] if v))
    # An explicitly closed switch or unusable deck suffices to establish a pause.
    closed = unite((a,b) for states in results.values() for a,b,v in states if not v)
    return opened, unite(opened+closed)


def draw_rate(facts, actions):
    window = facts.window
    opened, known = gate_periods(facts.db,window.start,window.end)
    coverage = restrict(facts.coverage("star.draw_rate"),known)
    eligible_spans = restrict(coverage,opened)
    eligible = {(beijing_day(p.occurred_at), member_key("draw",p.identity)) for p in facts.pages
                if p.entry=="main/xingyu" and p.identity.isdecimal() and eligible_spans.contains(p.occurred_at)}
    winners = {(beijing_day(at),member) for kind,at,member in actions if kind=="draw" and coverage.contains(at)}
    m = measure(coverage,len(eligible & winners),len(eligible),ratio=True)
    m["paused"] = coverage.status=="complete" and not eligible_spans.spans
    return m


def business_counts(facts, facts_rows, first,last,now):
    window = facts.window
    counts = defaultdict(int)
    for model,action_col,amount in ((StarActivityCount,StarActivityCount.kind,StarActivityCount.events),
                                     (StarWishDayCount,StarWishDayCount.event_type,StarWishDayCount.event_count)):
        for day,kind,n in facts.db.execute(select(model.business_date,action_col,amount)
                                           .where(model.business_date.between(first,last))):
            counts[day,("wish." if model is StarWishDayCount else "")+kind]=n
    def count(kind,key,member_key_name=None):
        c = window.for_metric(key)
        stamps = [(at,member) for action,at,member in facts_rows if action==kind]
        n=0
        supported=[]
        for day in dates(first,last):
            a=midnight(day)
            b=min(midnight(day+timedelta(days=1)),now)
            if a>=b:continue
            spans=intersect(c.spans,[(a,b)])
            if spans==[(a,b)]:
                n+=counts[day,kind]
                supported+=spans
            elif spans:
                # Daily aggregates cannot be split at a mid-day deployment.
                exact=facts.coverage(member_key_name) if member_key_name else facts.coverage(key)
                parts=intersect(spans,exact.spans)
                supported+=parts
                n+=sum(any(x<=at<y for x,y in parts) for at,_ in stamps)
        return measure(restrict(c,supported),n)
    result={"saved_sign":count("select","star.saved_sign"),"first_draw":count("draw","star.first_draw","star.draw_members")}
    wishes={}
    for action in WISH_ACTIONS:
        kind="wish."+action
        m=facts.coverage(kind+".accounts")
        members={member for k,at,member in facts_rows if k==kind and m.contains(at)}
        wishes[action]={"accounts":measure(m,len(members)), "count":count(kind,kind+".count",kind+".accounts")}
    return result,wishes


def returns(db,first,last,now):
    today=beijing_day(now)
    all_facts=VisitFacts(db,first,min(last+timedelta(days=7),today),now)
    cohorts,coverage={},{}
    for day in dates(first,min(last+timedelta(days=7),today)):
        win=CoverageWindow(db,day,day,now)
        for group in ("device","account"):
            c=win.for_metric("star."+group+"_return",available_from=all_facts.cutoff)
            coverage[day,group]=c
            cohorts[day,group]=set()
    for row in all_facts.pages:
        if row.entry!="main/xingyu":continue
        day=beijing_day(row.occurred_at)
        for group,key in [("device",row.visitor_id),("account",row.identity if row.identity.isdecimal() else None)]:
            if key and coverage[day,group].contains(row.occurred_at):cohorts[day,group].add(key)
    rows=[]
    for day in dates(first,last):
        for group in ("device","account"):
            origin=coverage[day,group]
            base=cohorts[day,group]
            row={"day":str(day),"group":group}
            for n in (1,7):
                target=day+timedelta(days=n)
                c=coverage.get((target,group))
                denom=len(base) if origin.spans else None
                observed=c is not None and c.spans and origin.spans
                hits=len(base & cohorts[target,group]) if observed else None
                status=("not_due" if target>today else "uncollected" if not observed else
                        "partial" if origin.status!="complete" or c.status!="complete" else
                        "observing" if target==today else "complete")
                row["d"+str(n)]={"target":str(target),"status":status,"numerator":hits,"denominator":denom,
                                  "value":hits/denom if hits is not None and denom else None,
                                  "origin":origin.describe(),"observation":c.describe() if c else None}
            rows.append(row)
    return rows


def summary(db, first, last, now):
    facts=VisitFacts(db,first,last,now)
    e=VisitorEvent
    observed=defaultdict(list)
    for device,at,kind,action in db.execute(select(e.visitor_id,e.occurred_at,e.kind,e.action).where(
            e.entry=="main/xingyu",e.visitor_id.is_not(None),e.occurred_at>=facts.window.start,
            e.occurred_at<facts.window.end,e.occurred_at>facts.cutoff)):
        observed["guest_pick" if kind=="star_guest_pick" else action].append((device,at))
    c=facts.coverage("star.today_rate")
    def members(action,c):return {device for device,at in observed[action] if c.contains(at)}
    reached=members("today_page",c)
    today=measure(c,len(reached & members("today_shown",c)),len(reached),ratio=True)
    steps={}
    for action,key in [("public_message_shown","public_message"),("personal_message_shown","personal_message"),
                       *((k,k) for k in ("select_page","guest_pick","skip","public_history","public_record","tarot_history",
                                         "tarot_record","interpretation","reopen","wishes","wish"))]:
        cov=facts.coverage("star."+key)
        steps[key]=measure(cov,sum(cov.contains(at) for _,at in observed[action]) if key in ("skip","guest_pick","reopen")
                           else len(members(action,cov)))
    model=VisitorStarAction
    rows=list(db.execute(select(model.action,model.occurred_at,model.member).where(model.occurred_at>=facts.window.start,
                         model.occurred_at>facts.cutoff,model.occurred_at<facts.window.end)))
    business,wishes=business_counts(facts,rows,first,last,now)
    return {"first":str(first),"last":str(last),"today_rate":today,"steps":{**steps,**business},
            "draw_rate":draw_rate(facts,rows),"wishes":wishes,"returns":returns(db,first,last,now),
            "feature":next(row for row in facts.feature_rows() if row["feature"]=="xingyu")}
