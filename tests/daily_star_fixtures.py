"""星语业务测试仅使用隔离配置和明确标注的测试内容。"""

import json
from datetime import date, datetime, timezone

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models.admin_config import AdminConfig
from backend.models.daily_star import STAR_PUBLIC_TABLES
from backend.models.daily_star_private import STAR_PRIVATE_TABLES
from backend.models.visitor import VISITOR_TABLE_NAMES
from backend.services import daily_star_runtime as rt

DAY = date(2026, 11, 29)


def clock():
    return datetime(2026, 11, 29, 4, tzinfo=timezone.utc)


class LocalCache:
    def __init__(self):
        self.values = {"banned_keywords": "[]", "active_config:persona": "测试数据·公共人设"}

    async def get(self, name):
        return self.values.get(name)

    async def setex(self, name, ttl, value):
        self.values[name] = value

    async def eval(self, *args):
        # 生成集成用例只检查数据库中的实际尝试；Redis 脚本另行实测。
        return 1


def copy_for(day, sign):
    return {
        "date": str(day),
        "sign": sign,
        "keyword": "留心",
        "theme": "让步子慢一点",
        "overview": "测试数据，试着留意身边一件小事。",
        "career": "把今天最想做的事记下来。",
        "wealth": "给日常支出留一点余地。",
        "relationship": "听对方说完再回应。",
        "life": "找一段喜欢的音乐听一听。",
        "color_name": "雾霾蓝",
        "color_hex": "#93A6C1",
        "number": 0,
        "item": "笔记本",
        "do": ["散步"],
        "avoid": ["匆忙决定"],
        "greeting": "小梦陪你，也希望你能为自己留点时间。",
    }


async def good_sender(spec, messages, attempt_id):
    data = json.loads(messages[-1]["content"])
    return {
        "model": spec.model,
        "choices": [{"message": {"content": json.dumps(copy_for(data["date"], data["sign"]))}}],
        "usage": {"prompt_tokens": 19, "completion_tokens": 8},
    }


@pytest_asyncio.fixture
async def star_store(monkeypatch):
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")
    engine = create_async_engine("sqlite+aiosqlite://")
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
    sessions = async_sessionmaker(engine, expire_on_commit=False, info={"daily_star_test_data": True})
    async with sessions.begin() as db:
        records = {
            rt.SWITCH_KEY: {"enabled": True, "zodiac": True, "tarot": True, "wish": True},
            rt.SCHEDULE_KEY: {"pregenerate_at": "22:00", "timeout_seconds": 12, "extra_retries": 1},
            "daily_star_model_public": {
                "model": "deepseek-v4-pro",
                "prompt_version": "fixture-public-1",
                "prompt": "测试数据·公共语气",
                "max_tokens": 1024,
                "thinking": "off",
            },
            "daily_star_fallback": {
                "kind": "fallback",
                "approved": True,
                "text": "测试数据·休息片刻",
                "version": 1,
            },
        }
        db.add_all(
            AdminConfig(
                config_key=key,
                config_value=json.dumps(val, ensure_ascii=False),
                is_active=True,
                is_draft=False,
            )
            for key, val in records.items()
        )
    try:
        yield sessions, LocalCache()
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def star_client(star_store, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.database import get_db
    from backend.models.user import User
    from backend.redis_client import get_redis
    from backend.routers import daily_star
    from backend.utils import auth_middleware

    sessions, cache = star_store
    async with sessions.begin() as db:
        db.add_all(User(id=i, username=f"fixture{i}", password_hash="fixture") for i in (21, 22))

    async def get_session():
        async with sessions() as db:
            yield db

    async def get_cache():
        return cache

    app = FastAPI()
    app.include_router(daily_star.router)
    app.dependency_overrides.update(
        {
            get_db: get_session,
            get_redis: get_cache,
            daily_star.star_clock: lambda: clock,
            daily_star.star_sessions: lambda: sessions,
        }
    )
    monkeypatch.setattr(auth_middleware, "get_redis", get_cache)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://star.test") as client:
        yield client


def auth(uid):
    from backend.utils.jwt_handler import create_token

    return {"Authorization": "Bearer " + create_token(uid)}
