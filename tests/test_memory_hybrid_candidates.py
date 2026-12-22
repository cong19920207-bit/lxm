"""M4/010: independent channels, SQL truth, identity/ownership and stale ranks."""
from dataclasses import replace
import hashlib
import importlib
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.database import Base
from backend.models.memory_control import MemoryIdentity, MemoryRuntimeFence
from backend.services.memory_config_schema import vector_effective
from backend.services.memory_effective_config import EffectiveMemoryConfig
from backend.services.query_rewrite_service import parse_memory_queries
from backend.utils.memory_vector_client import QueryResult

FP = 'aa' * 32
ENC = 'test-encoder'


def config():
    return EffectiveMemoryConfig('snapshot', vector_effective(None), {}, {}, {}, 'reply', FP,
                                 target_epoch=1, encoder_version=ENC)


def doc(name, value, *, gen=1, owner=12, score=-.5, encoder=ENC):
    return {'id': name, 'score': score, 'fields': {
        'type': 'user', 'user_id': owner, 'content': value,
        'mr_epoch': 1, 'mr_generation': gen, 'mr_deleted': False,
        'mr_body_sha256': hashlib.sha256(value.encode()).hexdigest(),
        'mr_encoder_version': encoder,
    }}


@pytest_asyncio.fixture
async def store(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path / 'candidates.sqlite'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        db.add(MemoryRuntimeFence(environment_id='isolated:m4', target_epoch=1,
                                  target_fingerprint=bytes.fromhex(FP), mode='active'))
        for i, value in enumerate(['新正文', '第二条', '第三条'], 1):
            db.add(MemoryIdentity(id=i, target_epoch=1, target_fingerprint=bytes.fromhex(FP),
                partition_name='fixture', doc_id='mem_'+str(i), memory_type='user', owner_user_id=12,
                generation=2 if i == 1 else 1, allocated_generation=2 if i == 1 else 1,
                body_hash=hashlib.sha256(value.encode()).digest(), source_state='live',
                index_state='ready', encoder_version=ENC))
        await db.commit()
    yield sessions
    await engine.dispose()


def module():
    return importlib.import_module('backend.services.memory_hybrid_retrieval')


@pytest.mark.asyncio
@pytest.mark.parametrize('dense_body,sparse_body,expected', [
    ({'code': 0, 'output': None}, {'code': 0, 'output': None}, ('no_match', 'no_match')),
    ({'code': 0, 'output': None}, {'code': -1, 'output': None}, ('no_match', 'error')),
    ({'code': -1, 'output': None}, {'code': 0, 'output': None}, ('error', 'no_match')),
    ({'code': 0}, {'code': 0, 'output': None}, ('error', 'no_match')),
])
async def test_success_null_and_failed_channels_keep_distinct_status(store, dense_body, sparse_body, expected):
    from tests.test_memory_effective_config import ENV, record, FakeClient, FakeResponse
    from backend.services.memory_effective_config import provider_from_record
    from backend.utils.memory_vector_client import MemoryVectorClient

    async def embed(_question):
        return [1.0] + [0.0] * 1023

    encoder = SimpleNamespace(encoder_version=ENC, encode_query=lambda _text: {'123': 1.0})
    http = FakeClient([FakeResponse(dense_body), FakeResponse(sparse_body)])
    remote = MemoryVectorClient(provider_from_record('dashvector', record(), ENV), client=http)
    query = parse_memory_queries('{"UserProfileQueryQuestion":"饮食偏好","UserProfileQueryKeywords":"饮食"}', '饮食偏好').routes['user']
    validator = module().CandidateValidator(store, 'isolated:m4', allow_isolated=True)
    result = await module().retrieve_route('user', query, user_id=12, partition='fixture',
        config=config(), remote=remote, encoder=encoder, embed=embed, validator=validator)
    assert (result.dense_status, result.bm25_status) == expected
    assert result.candidates == () and result.reason is None
    assert len(http.requests) == 2
    assert all(request[2]['json']['filter'] == "type='user' AND user_id=12" for request in http.requests)


@pytest.mark.asyncio
async def test_legacy_prefix_without_version_proof_cannot_borrow_current_generation(store):
    stale = doc('mem_1', '新正文', gen=2, score=.99)
    for key in ('mr_epoch', 'mr_generation', 'mr_body_sha256'):
        stale['fields'].pop(key)
    candidates, removed = await module().CandidateValidator(store, 'isolated:m4', allow_isolated=True).merge(
        'user', 12, 'fixture', config(), [stale], [doc('mem_1', '新正文', gen=2, score=1)])
    assert len(candidates) == 1
    assert candidates[0].source_channels == ('bm25',)
    assert candidates[0].dense_rank is None
    assert removed[0].reason == 'unverified'


@pytest.mark.asyncio
async def test_legacy_missing_versions_require_confirmed_initial_baseline(store):
    from backend.models.memory_control import MemoryOperation
    from datetime import datetime, timedelta
    from uuid import uuid4
    op_id = str(uuid4())
    async with store() as db:
        row = await db.get(MemoryIdentity,2)
        row.current_operation_id = op_id
        db.add(MemoryOperation(operation_id=op_id,identity_id=2,generation=1,
            operation_kind='baseline',owner_actor_type='system',owner_actor_id=1,
            request_hash=b'x'*32,target_epoch=1,source_result='confirmed',index_result='ready',
            dispatch_state='confirmed',remote_tag=op_id,reconcile_until=datetime.utcnow()+timedelta(seconds=30)))
        await db.commit()
    legacy = doc('mem_2','第二条')
    for key in ('mr_epoch','mr_generation','mr_body_sha256'): legacy['fields'].pop(key)
    validator = module().CandidateValidator(store,'isolated:m4',allow_isolated=True)
    candidates,_ = await validator.merge('user',12,'fixture',config(),[legacy],[])
    assert len(candidates) == 1
    async with store() as db:
        row=await db.get(MemoryIdentity,2)
        row.allocated_generation=2
        await db.commit()
    candidates,_ = await validator.merge('user',12,'fixture',config(),[legacy],[])
    assert not candidates


@pytest.mark.asyncio
async def test_current_source_owns_ranks_and_negative_dense_scores_survive(store):
    m = module()
    validator = m.CandidateValidator(store, 'isolated:m4', allow_isolated=True)
    dense = [doc('mem_1', '旧正文', gen=1, score=.99), doc('mem_2', '第二条', score=-.7)]
    sparse = [doc('mem_1', '新正文', gen=2, score=2), doc('mem_2', '第二条', score=1)]
    candidates, removed = await validator.merge('user', 12, 'fixture', config(), dense, sparse)
    assert [c.doc_id for c in candidates] == ['mem_2', 'mem_1']
    assert candidates[0].dense_score == -.7
    assert candidates[1].dense_rank is None
    assert candidates[1].bm25_rank == 1
    assert candidates[1].value == '新正文'
    assert any(r.reason == 'stale' for r in removed)


@pytest.mark.asyncio
async def test_untrusted_owner_body_and_encoder_never_enter_rerank(store):
    m = module()
    validator = m.CandidateValidator(store, 'isolated:m4', allow_isolated=True)
    dense = [doc('mem_1', '新正文', gen=2, owner=99), doc('mem_2', '伪造正文')]
    sparse = [doc('mem_3', '第三条', encoder='old')]
    candidates, removed = await validator.merge('user', 12, 'fixture', config(), dense, sparse)
    assert not candidates
    assert {r.reason for r in removed} >= {'ownership', 'stale'}


@pytest.mark.asyncio
async def test_source_confirmed_index_pending_keeps_only_dense(store):
    async with store() as db:
        row = await db.get(MemoryIdentity, 2)
        row.index_state = 'not_ready'
        await db.commit()
    m = module()
    validator = m.CandidateValidator(store, 'isolated:m4', allow_isolated=True)
    row = doc('mem_2', '第二条')
    candidates, _ = await validator.merge('user', 12, 'fixture', config(), [row], [row])
    assert candidates[0].source_channels == ('dense',)


@pytest.mark.asyncio
async def test_bm25_runs_when_embedding_fails_and_receives_only_ownership_filter(store):
    m = module()
    requests = []
    class Remote:
        async def query_dense(self, *args, **kwargs):
            pytest.fail('failed embedding must not send dense query')
        async def query_sparse(self, partition, sparse, **kwargs):
            requests.append((partition, sparse, kwargs))
            return QueryResult('confirmed', (doc('mem_2', '第二条', score=2),))
    class Encoder:
        encoder_version = ENC
        def encode_query(self, text):
            assert text == '字面 词组'
            return {1: 2.0}
    async def embed(text):
        assert text == '完整的问题'
        raise RuntimeError('private-provider-message')
    query = parse_memory_queries('{"UserProfileQueryQuestion":"完整的问题","UserProfileQueryKeywords":"字面 词组","UserProfileCandidateKeys":["错误-分类"]}', '').routes['user']
    result = await m.retrieve_route('user', query, user_id=12, partition='fixture', config=config(),
        remote=Remote(), encoder=Encoder(), embed=embed,
        validator=m.CandidateValidator(store, 'isolated:m4', allow_isolated=True))
    assert result.dense_status == 'error'
    assert result.bm25_status == 'ok'
    assert [c.doc_id for c in result.candidates] == ['mem_2']
    assert requests == [('fixture', {1: 2.0}, {'top_k': 20, 'filter': "type='user' AND user_id=12"})]
    assert 'private-provider-message' not in repr(result)


@pytest.mark.asyncio
async def test_empty_encoding_never_sends_sparse_query(store):
    m = module()
    class Encoder:
        encoder_version = ENC
        def encode_query(self, text): return {}
    class Remote:
        async def query_sparse(self, *args, **kwargs): pytest.fail('empty sparse query')
        async def query_dense(self, *args, **kwargs): return QueryResult('confirmed')
    async def embed(text): return [1.0] + [0.0] * 1023
    result = await m.retrieve_route('user', parse_memory_queries('{}', '的').routes['user'],
        user_id=12, partition='fixture', config=config(), remote=Remote(), encoder=Encoder(), embed=embed,
        validator=m.CandidateValidator(store, 'isolated:m4', allow_isolated=True))
    assert result.bm25_status == 'no_terms'
    assert result.dense_status == 'no_match'
