"""看板隔离验收样本，写入均在调用方提供的合成数据会话中。"""

from uuid import uuid4

from sqlalchemy import select

from backend.models.admin_operation_log import AdminOperationLog
from backend.models.daily_star import (
    StarOperation,
    StarPublicDay,
    StarPublicVersion,
    StarTask,
)
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_cleanup as clean
from backend.services import daily_star_configuration as cfg
from backend.services import daily_star_deck as decks
from backend.services import daily_star_deck_admin as library
from backend.services import daily_star_editor as editor
from backend.services import daily_star_publish as publish
from backend.services import daily_star_reports as reports
from backend.services import daily_star_runtime as rt
from tests.daily_star_fixtures import DAY, clock, copy_for
from tests.test_daily_star_reports_admin import D, seed


async def prepare(sessions, cache):
    ops = sec.Actor("admin", 2, "ops_admin", 0)
    tech = sec.Actor("admin", 4, "tech_ops", 0)
    ids = {}

    def body(expected=None, target=None, value=None):
        return work.Change(
            operation_id=uuid4(),
            expected=expected,
            target=target,
            value=value or {},
            reason="content_review",
            confirmed=True,
        )

    async with sessions.begin() as db:
        traces = await seed(db)
        db.add(
            AdminOperationLog(
                id=701,
                admin_user_id=1,
                admin_username="super_admin",
                module="对照模块",
                action="配置核验",
                target_description="隔离测试对照行",
            )
        )
    async with sessions() as db:
        for i in (1, 2):
            rev = (i - 1) * 3
            await editor.change(
                db,
                ops,
                DAY,
                "libra",
                "save",
                body(rev, i, {**copy_for(DAY, "libra"), "theme": "修订" + str(i)}),
                clock=clock,
                cache=cache,
            )
            await editor.change(db, ops, DAY, "libra", "validate", body(rev + 1, i), clock=clock, cache=cache)
            result = await editor.change(
                db,
                ops,
                DAY,
                "libra",
                "publish" if i == 1 else "correct",
                body(rev + 2, i),
                clock=clock,
                cache=cache,
            )
        ids["content.correct"] = result["operation_id"]
        v = decks.ARTWORK["version"]
        await library.create(db, ops, v, body(None, v))
        _, _, revision = await library.read(db, v)
        await library.modify(db, ops, v, "review", body(revision, v, {"card": "all"}), cache)
        _, _, revision = await library.read(db, v)
        ids["deck.publish"] = (
            await library.modify(db, ops, v, "publish", body(revision, v, {"active_version": None}), cache)
        )["operation_id"]
        c = await cfg.read(db, "switches", clock)
        n = c["revision"] + 1
        await cfg.change(
            db, ops, "switches", "save", body(c["revision"], n, {**c["current"], "wish": False}), clock, cache
        )
        ids["switch.sub"] = (await cfg.change(db, ops, "switches", "publish", body(n, n), clock, cache))[
            "operation_id"
        ]
        await reports.debug(db, tech, "personal", traces[1], "support")
        ids["private.inspect"] = await db.scalar(
            select(StarOperation.id).where(StarOperation.action == "private.inspect")
        )
    async with sessions.begin() as db:
        for sign, kind, status in (
            ("aries", "formal", "success"),
            ("taurus", "fallback", "success"),
            ("gemini", None, "failed"),
            ("cancer", None, "running"),
            ("leo", None, "failed"),
            ("pisces", "fallback", "success"),
        ):
            if kind:
                db.add(
                    StarPublicVersion(
                        business_date=DAY,
                        sign=sign,
                        version=1,
                        kind=kind,
                        state="published",
                        content=copy_for(DAY, sign),
                    )
                )
                await db.flush()
            db.add(
                StarPublicDay(
                    business_date=DAY,
                    sign=sign,
                    active_version=1 if kind else None,
                    blocked=sign == "leo",
                    revision=0,
                )
            )
            db.add(
                StarTask(
                    task_key="example:" + sign,
                    kind="public",
                    sign=sign,
                    business_date=DAY,
                    status=status,
                    versions={},
                )
            )
        db.add(
            StarPublicVersion(
                business_date=DAY,
                sign="pisces",
                version=2,
                kind="formal",
                state="validated",
                content=copy_for(DAY, "pisces"),
            )
        )
        switches = await rt.read_switches(db)
        fill = StarTask(
            task_key="example:fill",
            kind="public",
            sign="pisces",
            business_date=DAY,
            status="success",
            versions={
                "candidate": 2,
                "references": {"switch_revision": switches.revision, "day_revision": 0},
            },
        )
        db.add(fill)
        await db.flush()
        fill_id = fill.id
    assert await publish.publish_task(sessions, fill_id, clock=clock) == "replaced"
    async with sessions() as db:
        ids["system.fill"] = await db.scalar(
            select(StarOperation.id).where(StarOperation.action == "system.fill")
        )
    clear_id = str(uuid4())
    # Use a different member so the source day's nine retained sample wishes remain observable.
    assert (
        await clean.clear_account(
            sessions,
            24,
            clean.Clear(account_id=24, generation=0, operation_id=clear_id, confirmed=True),
            clock,
        )
    )["state"] == "success"
    ids["account.clear"] = clear_id
    return {"operations": ids, "day": str(D), "trace": traces[1]}
