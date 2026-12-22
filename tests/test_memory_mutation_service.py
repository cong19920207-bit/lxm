"""Real SQLite state-machine tests; remote is explicit in-memory, no cache."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models.memory_control import (MEMORY_CONTROL_TABLE_NAMES, MemoryRuntimeFence, MemoryIdentity,
    MemoryOperation, MemoryIndexTask, MemoryUseClaim, MemoryUseItem)
from backend.services.memory_config_publication import get_or_create_publish_id
from backend.services.memory_mutation_service import MemoryMutationService, MutationTarget, MutationError
from backend.utils.character_knowledge_validate import build_doc_id

ENV = 'isolated:step004'
TARGET_HASH = hashlib.sha256(b'isolated-new-collection').digest()
KEY = 'topic-item-key'
TARGET = MutationTarget('test_partition', build_doc_id('user', KEY, 1), 'user', 1, 1, TARGET_HASH)


def document(value='value'):
    return {'id': TARGET.doc_id, 'vector': [2.0] + [0.0] * 1023,
            'fields': {'type': 'user', 'user_id': 1, 'key': KEY, 'content': KEY + '：' + value,
                       'last_write_source': 'admin', 'fact_time': '2026-10-09'}}


class Remote:
    def __init__(self):
        self.documents, self.calls = {}, []
        self.status, self.fetch_status = 'confirmed', None
        self.pause, self.entered = None, asyncio.Event()

    async def full_upsert(self, partition, doc):
        self.calls.append(deepcopy(doc))
        self.entered.set()
        if self.pause:
            await self.pause.wait()
        if self.status != 'rejected':
            self.documents[(partition, doc['id'])] = deepcopy(doc)
        return SimpleNamespace(status=self.status, reason=None)

    async def fetch(self, partition, doc_id):
        value = self.documents.get((partition, doc_id))
        return SimpleNamespace(status=self.fetch_status or ('found' if value else 'not_found'),
                               document=deepcopy(value), reason=None)


@pytest_asyncio.fixture
async def fixture(tmp_path):
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path / "mutation.db"}', connect_args={'timeout': 15})
    @event.listens_for(engine.sync_engine, 'connect')
    def fks(connection, _):
        connection.execute('PRAGMA foreign_keys=ON')
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[Base.metadata.tables[n] for n in MEMORY_CONTROL_TABLE_NAMES | {"memory_reset_run"}]))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(MemoryRuntimeFence(environment_id=ENV, target_epoch=1, target_fingerprint=TARGET_HASH, mode='active'))
        await db.commit()
    remote = Remote()
    service = MemoryMutationService(sessions, remote, ENV, 'encoder-v1', allow_isolated=True)
    yield sessions, service, remote
    await engine.dispose()


async def write(service, *, kind='create', value='value', request_id=None, actor=1):
    return await service.write(target=TARGET, kind=kind, document=document(value), actor_type='admin',
                               actor_id=actor, client_request_id=request_id, source_entry='user-memory')


@pytest.mark.asyncio
async def test_prepare_persists_before_send_and_confirm_is_atomic(fixture):
    sessions, service, remote = fixture
    receipt = await service.prepare(target=TARGET, kind='create', document=document(), actor_type='admin', actor_id=1)
    assert receipt['dispatch_state'] == 'prepared' and remote.calls == []
    async with sessions() as db:
        op = await db.get(MemoryOperation, receipt['internal_operation_id'])
        identity = await db.get(MemoryIdentity, receipt['identity_id'])
        assert op.pending_payload and identity.inflight_operation_id == op.operation_id
        assert identity.generation == 0 and identity.allocated_generation == 1
    result = await service.dispatch(receipt['internal_operation_id'], actor_type='admin', actor_id=1)
    assert result['source_result'] == 'confirmed' and result['index_result'] == 'pending'
    assert len(remote.calls) == 1 and 'sparse_vector' not in remote.calls[0]
    assert remote.calls[0]['vector'][0] == 1
    async with sessions() as db:
        op = await db.get(MemoryOperation, receipt['internal_operation_id'])
        identity = await db.get(MemoryIdentity, receipt['identity_id'])
        assert op.pending_payload is None and op.receipt_summary is not None
        assert identity.generation == 1 and identity.source_state == 'live' and identity.inflight_operation_id is None
        assert await db.scalar(select(func.count()).select_from(MemoryIndexTask)) == 1


@pytest.mark.asyncio
async def test_exact_actor_request_replay_and_conflict(fixture):
    sessions, service, remote = fixture
    request_id = get_or_create_publish_id()
    first = await write(service, request_id=request_id)
    same = await write(service, request_id=request_id)
    assert first['operation_id'] == request_id and same['internal_operation_id'] == first['internal_operation_id']
    assert len(remote.calls) == 1
    assert await service.get_receipt(request_id, actor_type='admin', actor_id=2) is None
    with pytest.raises(MutationError) as error:
        await write(service, value='different', request_id=request_id)
    assert error.value.code == 20121


@pytest.mark.asyncio
async def test_unknown_keeps_fence_until_exact_matching_readback(fixture):
    sessions, service, remote = fixture
    remote.status = 'unknown'
    first = await write(service)
    assert first['source_result'] == 'unknown'
    with pytest.raises(MutationError):
        await write(service, kind='update', value='later')
    remote.fetch_status = 'not_found'
    pending = await service.reconcile(first['internal_operation_id'], actor_type='admin', actor_id=1)
    assert pending['source_result'] == 'unknown'
    remote.fetch_status = None
    result = await service.reconcile(first['internal_operation_id'], actor_type='admin', actor_id=1)
    assert result['source_result'] == 'confirmed' and len(remote.calls) == 1


@pytest.mark.asyncio
async def test_failed_generation_is_never_reused(fixture):
    sessions, service, remote = fixture
    remote.status = 'rejected'
    first = await write(service)
    assert first['source_result'] == 'failed' and first['generation'] == 1
    remote.status = 'confirmed'
    second = await write(service)
    assert second['generation'] == 2


@pytest.mark.asyncio
async def test_delete_tombstone_recreate_and_old_receipt(fixture):
    sessions, service, remote = fixture
    first = await write(service)
    deleted = await write(service, kind='delete')
    tombstone = remote.calls[-1]
    assert deleted['source_result'] == 'confirmed' and deleted['index_result'] == 'not_required'
    assert tombstone['fields']['content'] == tombstone['fields']['key'] == ''
    assert tombstone['fields']['mr_deleted'] is True and 'sparse_vector' not in tombstone
    assert tombstone['vector'] == [1.0] + [0.0] * 1023
    assert tombstone['fields']['fact_time'] == '2026-10-09'
    newer = await write(service, value='new')
    assert newer['generation'] == 3
    old = await service.reconcile(deleted['internal_operation_id'], actor_type='admin', actor_id=1)
    assert old['source_result'] == 'confirmed' and len(remote.calls) == 3
    async with sessions() as db:
        assert (await db.get(MemoryIndexTask, first['task_id'])).state == 'superseded'


@pytest.mark.asyncio
async def test_use_claim_blocks_without_allocating_and_owner_mismatch_rejected(fixture):
    sessions, service, remote = fixture
    saved = await write(service)
    async with sessions() as db:
        identity = await db.get(MemoryIdentity, saved['identity_id'])
        claim = MemoryUseClaim(claim_id=str(uuid4()), consumer_kind='chat', execution_id=str(uuid4()),
            request_hash=hashlib.sha256(b'fixture-claim').digest(),
            target_epoch=1, owner_id=str(uuid4()), state='unknown', created_deadline_at=datetime.utcnow()-timedelta(seconds=1))
        db.add(claim)
        await db.flush()
        db.add(MemoryUseItem(claim_id=claim.claim_id, identity_id=identity.id, generation=identity.generation,
                             body_hash=identity.body_hash, route='user', ordinal=0))
        await db.commit()
    with pytest.raises(MutationError):
        await write(service, kind='update')
    async with sessions() as db:
        assert (await db.get(MemoryIdentity, saved['identity_id'])).allocated_generation == 1
    bad = document(); bad['fields']['user_id'] = 2
    with pytest.raises(MutationError):
        await service.prepare(target=TARGET, kind='update', document=bad, actor_type='admin', actor_id=1)
    assert len(remote.calls) == 1


@pytest.mark.asyncio
async def test_duplicate_dispatch_does_not_send_second_remote(fixture):
    sessions, service, remote = fixture
    remote.pause = asyncio.Event()
    prepared = await service.prepare(target=TARGET, kind='create', document=document(), actor_type='admin', actor_id=1)
    args = dict(actor_type='admin', actor_id=1)
    first = asyncio.create_task(service.dispatch(prepared['internal_operation_id'], **args))
    await remote.entered.wait()
    second = await service.dispatch(prepared['internal_operation_id'], **args)
    assert second['dispatch_state'] in {'dispatching','unknown'} and len(remote.calls) == 1
    remote.pause.set()
    assert (await first)['source_result'] == 'confirmed'


@pytest.mark.asyncio
async def test_activation_requires_explicit_isolation_and_matching_epoch(fixture):
    sessions, _, remote = fixture
    service = MemoryMutationService(sessions, remote, ENV, 'encoder-v1')
    with pytest.raises(MutationError) as error:
        await write(service)
    assert error.value.reason == 'activation_unverified' and not remote.calls


@pytest.mark.asyncio
async def test_readback_body_or_owner_mismatch_is_not_evidence(fixture):
    _, service, remote = fixture
    remote.status = 'unknown'
    first = await write(service)
    remote.documents[(TARGET.partition_name,TARGET.doc_id)]['fields']['content'] = 'key：changed'
    result = await service.reconcile(first['internal_operation_id'], actor_type='admin', actor_id=1)
    assert result['source_result'] == 'unknown' and len(remote.calls) == 1


@pytest.mark.asyncio
async def test_invalid_payload_cannot_contact_remote(fixture):
    _, service, remote = fixture
    bad = document(); bad['vector'] = [0.0] * 1024
    with pytest.raises(MutationError):
        await service.prepare(target=TARGET, kind='create', document=bad, actor_type='admin', actor_id=1)
    bad = document('x' * (1024*1024))
    with pytest.raises(MutationError):
        await service.prepare(target=TARGET, kind='create', document=bad, actor_type='admin', actor_id=1)
    assert remote.calls == []

@pytest.mark.asyncio
async def test_sql_intent_failure_never_sends_or_leaves_allocated_generation(fixture):
    sessions, service, remote = fixture
    def fail(mapper, connection, target):
        raise RuntimeError('sensitive-driver-message')
    event.listen(MemoryOperation, 'before_insert', fail)
    try:
        with pytest.raises(MutationError) as error:
            await write(service)
        assert error.value.code == 20129 and 'sensitive' not in str(error.value)
    finally:
        event.remove(MemoryOperation, 'before_insert', fail)
    assert not remote.calls
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(MemoryIdentity)) == 0


@pytest.mark.asyncio
async def test_remote_applied_sql_confirmation_failure_reconciles_without_rewrite(fixture):
    sessions, service, remote = fixture
    def fail(mapper, connection, target):
        raise RuntimeError('sensitive-task-insert-message')
    event.listen(MemoryIndexTask, 'before_insert', fail)
    try:
        unknown = await write(service)
    finally:
        event.remove(MemoryIndexTask, 'before_insert', fail)
    assert unknown['source_result'] == 'unknown' and len(remote.calls) == 1
    async with sessions() as db:
        identity = await db.get(MemoryIdentity, unknown['identity_id'])
        assert identity.generation == 0 and identity.inflight_operation_id
        assert await db.scalar(select(func.count()).select_from(MemoryIndexTask)) == 0
    recovered = await service.reconcile(unknown['internal_operation_id'], actor_type='admin', actor_id=1)
    assert recovered['source_result'] == 'confirmed' and len(remote.calls) == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(MemoryIndexTask)) == 1


@pytest.mark.asyncio
async def test_confirmation_commit_ack_loss_reads_exact_receipt(fixture):
    from sqlalchemy.ext.asyncio import AsyncSession
    sessions, _, remote = fixture
    class LostAck(AsyncSession):
        failed = False
        async def commit(self):
            confirmation = any(isinstance(row, MemoryOperation) and row.source_result == 'confirmed' for row in self.dirty)
            await super().commit()
            if confirmation and not LostAck.failed:
                LostAck.failed = True
                raise RuntimeError('secret commit response')
    factory = async_sessionmaker(sessions.kw['bind'], class_=LostAck, expire_on_commit=False)
    service = MemoryMutationService(factory, remote, ENV, 'encoder-v1', allow_isolated=True)
    result = await write(service)
    assert LostAck.failed and result['source_result'] == 'confirmed' and len(remote.calls) == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(MemoryIndexTask)) == 1


@pytest.mark.asyncio
async def test_failed_dispatch_mark_does_not_contact_remote(fixture):
    from sqlalchemy.ext.asyncio import AsyncSession
    sessions, _, remote = fixture
    class FailDispatch(AsyncSession):
        async def commit(self):
            if any(isinstance(row, MemoryOperation) and row.dispatch_state == 'dispatching' for row in self.dirty):
                raise RuntimeError('dispatch persistence unavailable')
            await super().commit()
    factory = async_sessionmaker(sessions.kw['bind'], class_=FailDispatch, expire_on_commit=False)
    service = MemoryMutationService(factory, remote, ENV, 'encoder-v1', allow_isolated=True)
    result = await write(service)
    assert result['source_result'] == 'unknown' and not remote.calls
    await service.dispatch(result['internal_operation_id'], actor_type='admin', actor_id=1)
    assert not remote.calls


@pytest.mark.asyncio
async def test_lease_expiry_never_releases_unknown_identity(fixture):
    sessions, service, remote = fixture
    remote.status = 'unknown'
    result = await write(service)
    async with sessions() as db:
        op = await db.get(MemoryOperation, result['internal_operation_id'])
        op.lease_until = datetime.utcnow() - timedelta(days=1)
        await db.commit()
    repeated = await service.dispatch(result['internal_operation_id'], actor_type='admin', actor_id=1)
    assert repeated['source_result'] == 'unknown' and len(remote.calls) == 1
    with pytest.raises(MutationError) as error:
        await write(service)
    assert error.value.reason == 'memory_source_unverified'


@pytest.mark.asyncio
async def test_reconcile_deadline_marks_manual_without_dropping_payload(fixture):
    sessions, service, remote = fixture
    remote.status = 'unknown'
    result = await write(service)
    service.clock = lambda: datetime.utcnow() + timedelta(minutes=3)
    result = await service.reconcile(result['internal_operation_id'], actor_type='admin', actor_id=1)
    assert result['source_result'] == 'unknown' and result['index_result'] == 'manual'
    async with sessions() as db:
        op = await db.get(MemoryOperation, result['internal_operation_id'])
        assert op.pending_payload is not None and op.terminal_at is None
        assert (await db.get(MemoryIdentity, result['identity_id'])).inflight_operation_id == op.operation_id


@pytest.mark.asyncio
async def test_concurrent_same_request_is_one_generation_and_one_send(fixture):
    sessions, service, remote = fixture
    identity = get_or_create_publish_id()
    results = await asyncio.gather(write(service, request_id=identity), write(service, request_id=identity))
    assert len({r['internal_operation_id'] for r in results}) == 1 and len(remote.calls) == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(MemoryOperation)) == 1
        assert await db.scalar(select(func.count()).select_from(MemoryIndexTask)) == 1


@pytest.mark.asyncio
async def test_epoch_change_or_maintenance_blocks_before_generation(fixture):
    sessions, service, remote = fixture
    async with sessions() as db:
        fence = await db.get(MemoryRuntimeFence, ENV)
        fence.target_epoch = 2
        await db.commit()
    with pytest.raises(MutationError) as error:
        await write(service)
    assert error.value.reason == 'runtime_target_changed' and not remote.calls
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(MemoryIdentity)) == 0


@pytest.mark.asyncio
async def test_receipt_expiry_does_not_reexecute_and_no_body_in_summary(fixture):
    sessions, service, remote = fixture
    identity = get_or_create_publish_id()
    result = await write(service, value='sensitive-memory-body', request_id=identity)
    async with sessions() as db:
        op = await db.get(MemoryOperation, result['internal_operation_id'])
        assert 'sensitive-memory-body' not in str(op.receipt_summary)
        assert 'sensitive-memory-body' not in str(result)
        op.receipt_until = datetime.utcnow() - timedelta(seconds=1)
        await db.commit()
    repeated = await write(service, value='sensitive-memory-body', request_id=identity)
    assert repeated['receipt_state'] == 'expired' and len(remote.calls) == 1

@pytest.mark.asyncio
async def test_recognized_stable_key_cannot_cross_owner_or_change_key(fixture):
    _, service, remote = fixture
    target = MutationTarget('test_partition', build_doc_id('user', 'key', 2), 'user', 1, 1, TARGET_HASH)
    with pytest.raises(MutationError) as error:
        await service.prepare(target=target, kind='create', document=document(), actor_type='admin', actor_id=1)
    assert error.value.reason == 'memory_owner_mismatch'
    bad = document(); bad['fields']['key'] = 'another-key'
    with pytest.raises(MutationError) as error:
        await service.prepare(target=TARGET, kind='create', document=bad, actor_type='admin', actor_id=1)
    assert error.value.reason == 'memory_stable_key_mismatch' and remote.calls == []


@pytest.mark.asyncio
async def test_trusted_free_memory_create_keeps_whole_body_and_no_new_restriction(fixture):
    _, service, remote = fixture
    target = MutationTarget('test_partition', 'mem_' + uuid4().hex, 'user', 1, 1, TARGET_HASH)
    doc = document(); doc['id'] = target.doc_id
    doc['fields']['content'] = 'free body：entire text'
    doc['fields'].pop('key')
    result = await service.write(target=target, kind='create', document=doc, actor_type='text', actor_id=1)
    assert result['source_result'] == 'confirmed'
    assert remote.calls[0]['fields']['mr_body_sha256'] == hashlib.sha256(b'free body\xef\xbc\x9aentire text').hexdigest()

@pytest.mark.asyncio
async def test_recovery_keeps_prepared_encoder_and_concurrent_probe_single_task(fixture):
    sessions, service, remote = fixture
    remote.status = 'unknown'
    result = await write(service)
    changed = MemoryMutationService(sessions, remote, ENV, 'encoder-v2', allow_isolated=True)
    answers = await asyncio.gather(*[changed.reconcile(result['internal_operation_id'], actor_type='admin', actor_id=1) for _ in range(2)])
    assert all(r['source_result'] == 'confirmed' for r in answers) and len(remote.calls) == 1
    async with sessions() as db:
        tasks = list((await db.scalars(select(MemoryIndexTask))).all())
        assert len(tasks) == 1 and tasks[0].encoder_version == 'encoder-v1'


@pytest.mark.asyncio
async def test_failed_update_preserves_previous_current_source(fixture):
    sessions, service, remote = fixture
    first = await write(service)
    remote.status = 'rejected'
    rejected = await write(service, kind='update', value='rejected-value')
    assert rejected['source_result'] == 'failed'
    async with sessions() as db:
        row = await db.get(MemoryIdentity, first['identity_id'])
        assert row.generation == 1 and row.allocated_generation == 2 and row.source_state == 'live'
        assert row.inflight_operation_id is None
    remote.status = 'confirmed'
    assert (await write(service, kind='update', value='accepted-value'))['generation'] == 3


@pytest.mark.asyncio
async def test_nonempty_unverified_reset_marker_does_not_enable_production(fixture):
    sessions, _, remote = fixture
    async with sessions() as db:
        fence = await db.get(MemoryRuntimeFence, ENV)
        from backend.models.memory_backfill import MemoryResetRun
        run=MemoryResetRun(run_id=str(uuid4()),environment_id=ENV,manifest_hash=b'a'*32,protocol_version='s15-v1',
            target_epoch=1,target_fingerprint=TARGET_HASH,phase='seal',state='maintenance',operator_id=1)
        db.add(run);await db.flush()
        fence.reset_run_id = run.run_id
        await db.commit()
    service = MemoryMutationService(sessions, remote, ENV, 'encoder-v1')
    with pytest.raises(MutationError) as error:
        await write(service)
    assert error.value.reason == 'activation_unverified' and not remote.calls
