"""运行看板只读取受控元数据与当日汇总。"""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select

from backend.models.daily_star import (
    StarAudit,
    StarOperation,
    StarTask,
    StarTaskAttempt,
)
from backend.models.daily_star_private import (
    StarActivityCount,
    StarTarotDraw,
    StarWish,
    StarWishDayCount,
)
from backend.models.visitor import VisitorActivation, VisitorEvent
from backend.services import daily_star_admin as sec
from backend.services import daily_star_editor as editor
from backend.services import daily_star_runtime as rt
from backend.services.visitor_events import beijing_day
from backend.services.visitor_reports import DETAIL_TTL


def ratio(n, d):
    return {"numerator": n, "denominator": d, "rate": n / d if n is not None and d else None}


async def visits(db, day, at):
    activation = await db.get(VisitorActivation, 1)
    today = at.astimezone(rt.SHANGHAI).date()
    stamp = at.astimezone(timezone.utc).replace(tzinfo=None)

    async def cohort(target):
        start = datetime.combine(target, time.min, rt.SHANGHAI).astimezone(timezone.utc).replace(tzinfo=None)
        if (
            target > today
            or start < stamp - DETAIL_TTL
            or not activation
            or beijing_day(activation.enabled_at) > target
        ):
            return None
        rows = await db.execute(
            select(VisitorEvent.identity, VisitorEvent.visitor_id, VisitorEvent.entry, VisitorEvent.kind)
            .where(
                VisitorEvent.day == target, VisitorEvent.occurred_at <= stamp,
                VisitorEvent.kind.notin_(("identity", "observe")),
            )
            .distinct()
        )
        site, star, guests, site_guests = set(), set(), set(), set()
        for identity, visitor, entry, kind in rows:
            if identity.isdecimal():
                site.add(identity)
                if entry == "main/xingyu":
                    star.add(identity)
            elif identity == "guest" and visitor:
                site_guests.add(visitor)
                if entry == "main/xingyu":
                    guests.add(visitor)
        return site, star, guests, site_guests

    base = await cohort(day)
    draw = await db.get(StarActivityCount, (day, "draw"))
    count = draw.members if draw else 0
    data = {
        "visit": ratio(len(base[1]), len(base[0])) if base else ratio(None, None),
        "participation": ratio(count, len(base[1]) if base else None),
        "guests": ratio(len(base[2]), len(base[3])) if base else ratio(None, None),
    }
    for offset in (1, 7):
        observe = await cohort(day + timedelta(days=offset)) if base else None
        data[f"return_d{offset}"] = ratio(
            len(base[1] & observe[1]) if observe else None, len(base[1]) if base else None
        )
        data[f"guest_return_d{offset}"] = ratio(
            len(base[2] & observe[2]) if observe else None, len(base[2]) if base else None
        )
    return data


def usage_summary(attempts):
    def total(field):
        values = [getattr(a, field) for a in attempts]
        return sum(values) if all(v is not None for v in values) else None

    bills = [a.price_receipt for a in attempts]
    cost = None
    if bills and all(isinstance(b, dict) and b.get("currency") == "CNY" and "amount" in b for b in bills):
        cost = {
            "amount": format(sum(Decimal(b["amount"]) for b in bills), "f"),
            "currency": "CNY",
            "basis": "各次请求的缓存命中、未命中、输出 Token 及北京时间档位",
            "sources": sorted({b["source"] for b in bills if b.get("source")}),
        }
    return {
        "requests": len(attempts),
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "missing_usage": sum(a.input_tokens is None or a.output_tokens is None for a in attempts),
        "cost": cost,
    }


async def summary(db, day, clock):
    now = clock()
    today = rt.business_day(clock)
    if day > today:
        raise HTTPException(422, "目标业务日尚未开始")
    signs = await editor.rows(db, day, today)
    groups = {
        key: [
            r["sign"]
            for r in signs
            if (r["front"] if r["front"] in {"formal", "fallback"} else "unavailable") == key
        ]
        for key in ("formal", "fallback", "unavailable")
    }
    tasks = list(
        await db.scalars(
            select(StarTask).where(StarTask.business_date == day, StarTask.kind.in_(("public", "personal")))
        )
    )
    by_id = {t.id: t for t in tasks}
    attempts = list(
        await db.scalars(
            select(StarTaskAttempt)
            .join(StarTask, StarTask.id == StarTaskAttempt.task_id)
            .where(StarTask.business_date == day, StarTask.kind.in_(("public", "personal")))
        )
    )
    usage = {
        k: usage_summary(
            [
                a
                for a in attempts
                if ("trial" if by_id[a.task_id].versions.get("trial") else by_id[a.task_id].kind) == k
            ]
        )
        for k in ("public", "personal", "trial")
    }
    persons = [t for t in tasks if t.kind == "personal" and not t.versions.get("trial")]
    personal = {
        "triggered": len(persons),
        "success": sum(t.status == "success" for t in persons),
        "failed": sum(t.status == "failed" for t in persons),
        "fallback": sum(t.versions.get("fallback") is True for t in persons),
    }
    personal["success_rate"] = ratio(personal["success"], personal["triggered"])
    wishes = {
        r.event_type: {"events": r.event_count, "members": r.participant_count}
        for r in await db.scalars(select(StarWishDayCount).where(StarWishDayCount.business_date == day))
    }
    for key in ("create", "realize", "archive"):
        wishes.setdefault(key, {"events": 0, "members": 0})
    retained = await db.execute(
        select(StarWish.status, StarWish.archived, func.count()).group_by(StarWish.status, StarWish.archived)
    )
    current = {"pending": 0, "realized": 0, "archived": 0, "total": 0}
    for status, archived, n in retained:
        current["archived" if archived else status] += n
        current["total"] += n
    activity = {
        r.kind: {"events": r.events, "members": r.members}
        for r in await db.scalars(select(StarActivityCount).where(StarActivityCount.business_date == day))
    }
    events = await db.execute(
        select(VisitorEvent.kind, func.count(), func.count(func.distinct(VisitorEvent.visitor_id)))
        .where(
            VisitorEvent.day == day,
            VisitorEvent.entry == "main/xingyu",
            VisitorEvent.kind.in_(("star_history", "star_detail", "star_guest_pick")),
        )
        .group_by(VisitorEvent.kind)
    )
    return {
        "day": day,
        "as_of": now.astimezone(rt.SHANGHAI),
        "coverage": groups,
        "restrictions": [r["sign"] for r in signs if r["blocked"] or r["withdrawn"]],
        "personal": personal,
        "usage": usage,
        "wishes": {"events": wishes, "current": current},
        "activity": activity,
        "page_events": {k: {"events": n, "devices": devices} for k, n, devices in events},
        **await visits(db, day, now),
    }


def safe_error(error):
    return (
        error
        if error
        in {
            "timeout",
            "provider",
            "validation",
            "unavailable",
            "stale",
            "cleared",
            "closed",
            "safety",
            "unchecked",
            "blocked",
            "configuration",
            "calculation",
            "interrupted",
        }
        else "provider"
        if error
        else None
    )


async def tasks(db, day, path, sign, state, prompt_version):
    if path and path not in {"public", "personal", "trial"}:
        raise HTTPException(422, "路径无效")
    q = select(StarTask).where(
        StarTask.business_date == day,
        StarTask.kind.in_(("public", "personal", "public.schedule", "admin.public")),
    )
    if sign:
        q = q.where(StarTask.sign == sign)
    if state:
        q = q.where(StarTask.status == state)
    rows = []
    for t in await db.scalars(q.order_by(StarTask.started_at.desc(), StarTask.id)):
        model = t.versions.get("model") or {}
        group = "trial" if t.versions.get("trial") else t.kind
        if path and group != path or prompt_version and model.get("prompt_version") != prompt_version:
            continue
        # 私人生产任务只按版本和状态观察，公开任务才给可逐条跳转的标识。
        if group == "personal":
            old = next(
                (
                    v
                    for v in rows
                    if v["path"] == group
                    and v["status"] == t.status
                    and v["prompt_version"] == model.get("prompt_version")
                ),
                None,
            )
            if old:
                old["accounts"] += 1
                continue
            rows.append(
                {
                    "path": group,
                    "status": t.status,
                    "prompt_version": model.get("prompt_version"),
                    "accounts": 1,
                }
            )
            continue
        rows.append(
            {
                "id": t.id,
                "date": day,
                "path": group,
                "sign": t.sign,
                "status": t.status,
                "retries": t.retry_count,
                "model": model.get("model"),
                "prompt_version": model.get("prompt_version"),
                "version": t.versions.get("candidate"),
                "processed_at": t.finished_at,
                "error": safe_error(t.error_code),
                "operation_id": t.operation_id,
            }
        )
    return rows


async def audit_rows(db, actor, day, action, oid, operator, page):
    q = sec.audit_query(actor.role)
    if day:
        start = datetime.combine(day, time.min, rt.SHANGHAI).astimezone(timezone.utc).replace(tzinfo=None)
        q = q.where(StarAudit.recorded_at >= start, StarAudit.recorded_at < start + timedelta(days=1))
    if action:
        q = q.where(StarOperation.action == action)
    if oid:
        q = q.where(StarOperation.id == str(oid))
    if operator is not None:
        q = q.where(StarOperation.actor_kind == "admin", StarOperation.actor_id == operator)
    rows = await db.execute(
        q.order_by(StarAudit.recorded_at.desc(), StarOperation.id).offset((page - 1) * 50).limit(51)
    )
    values = [sec.audit_view(op, audit, actor.role) for op, audit in rows]
    return {"items": values[:50], "page": page, "more": len(values) > 50}


async def debug(db, actor, kind, trace, reason):
    async def lookup(session, identifier):
        t = await session.get(StarTask, identifier)
        if not t or t.kind != kind or t.versions.get("trial"):
            return None
        if kind == "cleanup":
            return {
                "status": t.status,
                "processed_at": t.finished_at,
                "error_code": safe_error(t.error_code),
                "categories": ["sign", "tarot", "wish", "personal"],
            }
        if kind == "tarot_request":
            return {
                "business_date": t.business_date,
                "status": t.status,
                "processed_at": t.finished_at,
                "deck_version": t.versions.get("deck_version"),
            }
        rows = list(
            await session.scalars(select(StarTaskAttempt).where(StarTaskAttempt.task_id == identifier))
        )
        usage = usage_summary(rows)
        spec = t.versions.get("model") or {}
        return {
            "business_date": t.business_date,
            "status": t.status,
            "error_code": safe_error(t.error_code),
            "model_version": spec.get("model"),
            "prompt_version": spec.get("prompt_version"),
            "elapsed_ms": sum(a.elapsed_ms for a in rows)
            if rows and all(a.elapsed_ms is not None for a in rows)
            else None,
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        }

    return await sec.inspect_private(db, actor, kind=kind, trace=str(trace), reason=reason, lookup=lookup)
