"""Loopback-only browser fixture for the real shell, standalone pages and receipt API."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from secrets import token_hex
from shutil import copyfile

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from backend.appshell import h5_response
from backend.database import Base, get_db
from backend.models import AdminConfig, AdminUser, User
from backend.models.daily_star import STAR_PUBLIC_TABLES, StarPublicDay, StarPublicVersion
from backend.models.daily_star_private import STAR_PRIVATE_TABLES, StarAccountSign
from backend.models.visitor import VISITOR_TABLE_NAMES, VisitorActivation
from backend.redis_client import get_redis
from backend.routers import daily_star, visitors
from backend.routers import feed as feed_routes
from backend.services import feed_service as feed_module
from backend.services.read_aware_service import read_aware_service
from backend.models.feed_video import FeedPin
from tests.test_feed_video_schema import fixture_post
from backend.routers.admin import stats, daily_star as star_admin
from backend.services import daily_star_runtime as runtime, visitor_events
from backend.services.analytics_coverage import record_coverage
from backend.services.daily_star_sky import SIGNS
from backend.utils import auth_middleware
from backend.utils.admin_auth import create_admin_token
from scripts.build_appshell import build
from tests.daily_star_fixtures import DAY, LocalCache, auth, clock, copy_for
from tests.visitor_fixtures import visitor_migration


def make_app(root, as_of=None, report_samples=False):
    os.environ.update(JWT_SECRET=token_hex(32), ADMIN_JWT_SECRET=token_hex(32), MEMORY_RUNTIME_ENVIRONMENT_ID="")
    frontend = Path("frontend").resolve()
    shell, legacy = root / "shell", root / "legacy"
    assets = root / "static/app-builds"
    version = build(frontend, assets)["buildId"]
    shell.mkdir(exist_ok=True)
    legacy.mkdir(exist_ok=True)
    if not (legacy / "pages").exists():
        (legacy / "pages").symlink_to(frontend / "pages", target_is_directory=True)
    copyfile(assets / version / "app.html", shell / "app-entry.html")
    engine = create_async_engine("sqlite+aiosqlite:///" + str(root / "analytics.db"))
    sessions = async_sessionmaker(engine, expire_on_commit=False, info={"daily_star_test_data": True})
    cache = LocalCache()
    app = FastAPI()
    async def fixture_config(key, default):
        return default
    async def read_hook(*args, **kwargs):
        with (root / "business-read.log").open("a") as log:
            log.write("read\n")
    feed_module.get_life_feed_config = fixture_config
    from backend.services import feed_publish_service
    feed_publish_service.get_life_feed_config = fixture_config
    read_aware_service.on_feed_read = read_hook
    app.include_router(feed_routes.router)
    if as_of:
        visitor_events.utc_now = lambda: as_of

    async def database():
        async with sessions() as db:
            yield db
            await db.commit()

    async def local_cache():
        return cache

    auth_middleware.get_redis = local_cache
    app.dependency_overrides.update({get_db: database, get_redis: local_cache,
                                    daily_star.star_clock: lambda: clock, daily_star.star_sessions: lambda: sessions})
    app.include_router(daily_star.router)
    app.include_router(visitors.router)
    app.include_router(stats.router, prefix="/api/admin")
    app.include_router(star_admin.router)

    @app.on_event("startup")
    async def prepare():
        names = STAR_PUBLIC_TABLES | STAR_PRIVATE_TABLES | VISITOR_TABLE_NAMES | {"users", "admin_users", "admin_config", "admin_operation_logs"}
        names |= {n for n in Base.metadata.tables if n.startswith("feed_")}
        async with engine.begin() as conn:
            await conn.run_sync(visitor_migration)
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[Base.metadata.tables[n] for n in names]))
        async with sessions.begin() as db:
            if not await db.get(User, 21):
                (await db.get(VisitorActivation, 1)).enabled_at = datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=90)
                db.add(User(id=21, username="analytics-sample", password_hash="fixture"))
                db.add(AdminUser(id=1, username="analytics-observer", role="observer", password_hash="fixture"))
                db.add(AdminConfig(config_key=runtime.SWITCH_KEY, is_active=True, is_draft=False,
                                   config_value=json.dumps({"enabled": True, "tarot": False, "wish": True, "zodiac": True})))
                db.add(StarAccountSign(user_id=21, sign="aries"))
                for pid in (101, 102, 103):
                    post = fixture_post(pid)
                    post.scheduled_publish_time = post.actual_publish_time = feed_module.feed_now() - timedelta(minutes=pid)
                    db.add(post)
                await db.flush()
                db.add(FeedPin(post_id=101, position=1))
            for sign in SIGNS:
                if not await db.get(StarPublicDay, (DAY, sign)):
                    db.add(StarPublicVersion(business_date=DAY, sign=sign, version=1, kind="formal",
                                             state="published", content=copy_for(DAY, sign)))
                    await db.flush()
                    db.add(StarPublicDay(business_date=DAY, sign=sign, active_version=1))
            if as_of:
                for source in ("main.pages", "page.xingyu", "foreground.time"):
                    await db.run_sync(record_coverage, source, as_of-timedelta(hours=1), as_of, "browser-clock-sample")
            if report_samples and not (root / "tokens.json").exists():
                from tests.analytics_report_samples import seed
                await db.run_sync(seed, as_of)
                from tests.test_daily_star_reports_admin import seed as star_seed
                from tests.daily_star_deck_fixture import seed_deck
                await star_seed(db)
                await seed_deck(db, root)
                from sqlalchemy import select
                setting=await db.scalar(select(AdminConfig).where(AdminConfig.config_key==runtime.SWITCH_KEY))
                setting.config_value=json.dumps({"enabled":True,"zodiac":True,"tarot":True,"wish":True})
        (root / "tokens.json").write_text(json.dumps({"21": auth(21)["Authorization"][7:], "22": auth(22)["Authorization"][7:],
                                                      "23": auth(23)["Authorization"][7:],
                                                      "observer": create_admin_token(1, "observer", 0)}))
        print("Analytics fixture build", version, flush=True)

    app.mount("/static/app-builds", StaticFiles(directory=assets))
    app.mount("/static", StaticFiles(directory=frontend / "static"))
    app.mount("/admin", StaticFiles(directory="admin", html=True))

    @app.get("/pages/{page}.html")
    def document(page: str, request: Request):
        if request.url.hostname not in ("127.0.0.1", "localhost"):
            raise HTTPException(400)
        return h5_response(page, frontend=shell if request.url.hostname == "127.0.0.1" else legacy)

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat, help="固定隔离收件时钟，UTC")
    parser.add_argument("--report-samples", action="store_true")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    uvicorn.run(make_app(args.directory.resolve(), args.as_of, args.report_samples), host="127.0.0.1", port=args.port, access_log=False)
