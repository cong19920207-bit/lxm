"""Disposable domain database. No production lifespan, workers or external credentials."""
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.admin_user import AdminUser
from backend.models.entry_copy import EntryCopyGroup
from backend.utils.admin_auth import create_admin_token

ROLES = ("super_admin", "ops_admin", "observer", "ai_trainer", "tech_ops")


async def prepare(path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(path))
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    tables = [m.__table__ for m in (AdminUser, AdminOperationLog, EntryCopyGroup)]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
    tokens = {}
    async with sessions.begin() as db:
        for uid, role in enumerate(ROLES, 1):
            db.add(AdminUser(id=uid, role=role, username=role, password_hash="unused"))
            tokens[role] = create_admin_token(uid, role, 0)
    return engine, sessions, tokens
