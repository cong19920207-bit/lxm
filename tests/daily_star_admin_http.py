"""隔离后台测试入口，只监听本机随机端口，不读写业务库。"""

import asyncio
import json
import os
import socket
import sys
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base, get_db
from backend.models.admin_config import AdminConfig
from backend.models.admin_user import AdminUser
from backend.models.daily_star import STAR_PUBLIC_TABLES
from backend.models.daily_star_private import STAR_PRIVATE_TABLES
from backend.models.visitor import VISITOR_TABLE_NAMES
from backend.redis_client import get_redis
from backend.routers import daily_star as h5
from backend.routers.admin import daily_star as admin
from backend.utils.admin_auth import create_admin_token
from tests.daily_star_fixtures import LocalCache, clock

ROLES = ("super_admin", "ops_admin", "ai_trainer", "tech_ops", "observer")


def make_app(sessions, cache):
    app = FastAPI()

    async def get_session():
        async with sessions() as db:
            yield db

    app.include_router(admin.router)
    app.include_router(h5.router)
    from backend.routers.admin import operation_logs

    app.include_router(operation_logs.router, prefix="/api/admin")
    app.dependency_overrides.update(
        {
            get_db: get_session,
            get_redis: lambda: cache,
            h5.star_sessions: lambda: sessions,
            h5.star_clock: lambda: clock,
        }
    )
    app.mount("/admin", StaticFiles(directory="admin"))
    return app


async def seed_roles(sessions):
    async with sessions.begin() as db:
        db.add_all(
            AdminUser(id=i, username=role, role=role, password_hash="fixture")
            for i, role in enumerate(ROLES, 1)
        )
    return {r: create_admin_token(i, r, 0) for i, r in enumerate(ROLES, 1)}


async def serve(ticket):
    os.environ.update(ADMIN_JWT_SECRET="synthetic-browser-role-test-only", MEMORY_RUNTIME_ENVIRONMENT_ID="")
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False, info={"daily_star_test_data": True})
    names = (
        STAR_PUBLIC_TABLES
        | STAR_PRIVATE_TABLES
        | VISITOR_TABLE_NAMES
        | {"admin_config", "users", "admin_users", "admin_operation_logs"}
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Base.metadata.tables[n] for n in names])
        )
    tokens = await seed_roles(sessions)
    async with sessions.begin() as db:
        db.add(
            AdminConfig(
                config_key="daily_star_switches",
                config_value=json.dumps(dict(enabled=True, zodiac=True, tarot=True, wish=True)),
            )
        )
    app = make_app(sessions, LocalCache())
    from tests.daily_star_admin_fixtures import sample_sender

    app.dependency_overrides[admin.star_sender] = lambda: sample_sender
    from backend.services import daily_star_asset_response
    from tests.test_daily_star_deck_admin import SourceBucket

    app.dependency_overrides[daily_star_asset_response.bucket_factory] = lambda: SourceBucket
    examples = {}
    if os.getenv("STAR_RUNS_EXAMPLES") == "1":
        from tests.daily_star_run_examples import prepare

        examples = await prepare(sessions, LocalCache())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        ticket.write_text(json.dumps({"port": sock.getsockname()[1], "tokens": tokens, "examples": examples}))
        await uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False)).serve(sockets=[sock])
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1])))
