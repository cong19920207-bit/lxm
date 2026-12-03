"""双网关验收服务，基于既有项目的空业务数据结构副本，只监听本机。"""

import argparse
import json
import os
from datetime import timedelta
from pathlib import Path

import uvicorn
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command
from alembic.config import Config
from backend import config
from backend.models.admin_config import AdminConfig
from backend.models.daily_star import StarPublicDay, StarPublicVersion
from backend.models.daily_star_private import StarAccountSign, StarPersonalMessage
from backend.models.user import User
from backend.services import daily_star_public as public
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_sky as sky
from backend.utils import auth_middleware
from tests.daily_star_admin_http import make_app, seed_roles
from tests.daily_star_deck_fixture import seed_deck
from tests.daily_star_fixtures import DAY, LocalCache, auth, clock, copy_for
from tests.test_daily_star_private_schema import disposable_parent_copy


def write_ticket(path, obj):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), "w") as file:
        json.dump(obj, file)
    path.chmod(0o600)


def serve(port, gateway, state_dir):
    os.environ.update(
        JWT_SECRET="private-daily-star-gateway-synthetic-only",
        ADMIN_JWT_SECRET="private-admin-star-gateway-synthetic-only",
        MEMORY_RUNTIME_ENVIRONMENT_ID="",
        DEEPSEEK_API_KEY="",
    )
    with disposable_parent_copy(port) as root:
        url = root.url
        config.get_mysql_sync_migration_url = lambda: url.render_as_string(hide_password=False)
        command.upgrade(Config("alembic.ini"), "head")
        engine = create_async_engine(url.set(drivername="mysql+asyncmy"))
        sessions = async_sessionmaker(engine, expire_on_commit=False, info={"daily_star_test_data": True})
        cache = LocalCache()
        app = make_app(sessions, cache)

        async def fake_cache():
            return cache

        auth_middleware.get_redis = fake_cache

        @app.on_event("startup")
        async def seed():
            admin = await seed_roles(sessions)
            async with sessions.begin() as db:
                db.add_all(User(id=i, username=f"sample{i}", password_hash="unused") for i in range(21, 55))
                await db.flush()
                sw = await db.scalar(select(AdminConfig).where(AdminConfig.config_key == rt.SWITCH_KEY))
                assert json.loads(sw.config_value)["enabled"] is False
                sw.config_value = json.dumps(dict(enabled=True, zodiac=True, tarot=True, wish=True))
                db.add(
                    AdminConfig(
                        config_key="daily_star_blessing",
                        config_value=json.dumps(
                            dict(kind="blessing", approved=True, text="测试数据·愿你有好心情", version=1)
                        ),
                    )
                )
                for day in [DAY, DAY - timedelta(days=1), DAY - timedelta(days=29), DAY - timedelta(days=30)]:
                    signs = [s for s in sky.SIGNS if (day, s) != (DAY, "capricorn")]
                    for sign in signs:
                        db.add(
                            StarPublicVersion(
                                business_date=day,
                                sign=sign,
                                version=1,
                                kind="formal",
                                state="published",
                                content=copy_for(day, sign),
                            )
                        )
                    await db.flush()
                    for sign in signs:
                        db.add(StarPublicDay(business_date=day, sign=sign, active_version=1))
                folder = state_dir / "images"
                folder.mkdir(exist_ok=True)
                await seed_deck(db, folder)
                for uid in (21, 22):
                    db.add(StarAccountSign(user_id=uid, sign="aries" if uid == 21 else "leo"))
                    db.add(
                        StarPersonalMessage(
                            user_id=uid,
                            business_date=DAY,
                            status="generated",
                            body=f"测试数据·给账号{uid}的问候",
                        )
                    )
                snapshot = await sky.snapshot_for_day(db, DAY)
                snapshot.status = "failed"
                snapshot.positions = None
                snapshot.aspects = None
                snapshot.error_code = "calculation"
            result = await public.generate_one(sessions, DAY, "capricorn", clock=clock, cache=cache)
            if result["state"] != "empty":
                raise ValueError("天象失败与无安全备用样例准备失败")
            write_ticket(state_dir / "tokens.json", {i: auth(i)["Authorization"][7:] for i in range(21, 55)})
            write_ticket(state_dir / "admin-tokens.json", admin)

        uvicorn.run(app, host="127.0.0.1", port=gateway, log_level="warning", access_log=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql-port", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--state-dir", required=True, type=Path)
    values = parser.parse_args()
    serve(values.mysql_port, values.port, values.state_dir)
