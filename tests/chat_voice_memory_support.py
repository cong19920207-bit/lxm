"""Local memory store. Actual durable writer and SQL, no provider credentials."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models.memory_control import MEMORY_CONTROL_TABLE_NAMES, MemoryRuntimeFence
from backend.models.memory_maintenance import MemoryMaintenanceEvent
from backend.services.memory_business_writer import MemoryBusinessWriter
from backend.services.memory_mutation_service import MemoryMutationService

ENVIRONMENT = "isolated:chat_voice"
TARGET = hashlib.sha256(b"chat-voice-local").digest()


class LocalIndex:
    def __init__(self):
        self.calls = []
        self.documents = {}
        self.status = "confirmed"

    async def full_upsert(self, partition, doc):
        self.calls.append(deepcopy(doc))
        if self.status == "confirmed":
            self.documents[partition, doc["id"]] = deepcopy(doc)
        return SimpleNamespace(status=self.status, reason=None)

    async def fetch(self, partition, doc_id):
        doc = self.documents.get((partition, doc_id))
        return SimpleNamespace(status="found" if doc else "not_found", document=deepcopy(doc), reason=None)


@pytest_asyncio.fixture
async def memory_store(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'voice.db'}")
    try:
        async with engine.begin() as conn:
            tables = [Base.metadata.tables[n] for n in MEMORY_CONTROL_TABLE_NAMES | {"memory_reset_run"}]
            await conn.run_sync(lambda db: Base.metadata.create_all(db, tables=tables + [MemoryMaintenanceEvent.__table__]))
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as db:
            db.add(MemoryRuntimeFence(environment_id=ENVIRONMENT, target_epoch=1, target_fingerprint=TARGET, mode="active"))
        remote = LocalIndex()
        config = SimpleNamespace(target_epoch=1, target_fingerprint=TARGET.hex(), encoder_version="local",
                                 config_snapshot_id="chat-voice-local")
        mutation = MemoryMutationService(sessions, remote, ENVIRONMENT, config.encoder_version, allow_isolated=True)
        embedded = []

        async def embed(value):
            embedded.append(value)
            return [2.] + [0.] * 1023

        writer = MemoryBusinessWriter(sessions, mutation, config, embed)
        yield SimpleNamespace(writer=writer, remote=remote, embedded=embedded, sessions=sessions)
    finally:
        await engine.dispose()
