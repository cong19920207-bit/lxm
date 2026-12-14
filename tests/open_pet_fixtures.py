"""Isolated fixtures for OpenAPI pet tests."""

from PIL import Image
from PIL import ImageDraw
from backend.database import Base
from backend.database import get_db
from backend.models.admin_user import AdminUser
from backend.models.pet import PetFactEvent
from backend.models.user import User
from backend.models.user_api_key import UserApiKey
from backend.services import pet_interactions
from backend.services import pet_records
from backend.services import pet_user_service
from backend.services.pet_config_service import defaults
from backend.services.pet_config_service import publish
from backend.services.pet_config_service import read_config
from backend.services.pet_config_service import save_draft
from backend.services.pet_config_service import validate_draft
from backend.services.pet_scene_resources import register_approved_resources
from backend.utils import open_api_auth
from contextlib import suppress
from datetime import datetime
from datetime import timezone
from fastapi import FastAPI
from httpx import ASGITransport
from httpx import AsyncClient
from importlib.util import find_spec
from sqlalchemy import event
from sqlalchemy import select
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from types import SimpleNamespace
import asyncio
import base64
import io
import os
import pytest
import pytest_asyncio


def pet_test_engine(tmp_path,name):
    url = os.getenv('PET_TEST_MYSQL_URL')
    if url:
        from sqlalchemy.engine import make_url
        if not (make_url(url).database or '').startswith('lxm_pet_test_'):
            raise ValueError('Use a disposable lxm_pet_test_ database')
    engine = create_async_engine(url or f'sqlite+aiosqlite:///{tmp_path / (name+".sqlite")}')
    if engine.dialect.name=='sqlite':
        @event.listens_for(engine.sync_engine,'connect')
        def connect(connection,_):
            connection.isolation_level=None
            connection.execute('PRAGMA foreign_keys=ON')
        @event.listens_for(engine.sync_engine,'begin')
        def begin(connection):connection.exec_driver_sql('BEGIN')
    return engine


ACTOR={'id':1,'role':'super_admin','token_version':0}


@pytest_asyncio.fixture
async def sessions(tmp_path,monkeypatch):
    # Publication time must precede the fixed simulated adoption clocks.
    monkeypatch.setattr('backend.services.pet_config_service.utcnow',lambda:datetime(2026,10,31))
    # These fixtures read snapshots at a fixed simulated date. Align insert defaults
    # for the records filtered by that date, independent of when pytest runs.
    from backend.models.pet_generation import PetGenerationTask
    fixture_time = lambda context: datetime(2026, 11, 2)
    monkeypatch.setattr(PetFactEvent.__table__.c.recorded_at.default, 'arg', lambda ctx:ctx.get_current_parameters()['occurred_at'])
    monkeypatch.setattr(PetGenerationTask.__table__.c.created_at.default, 'arg', fixture_time)
    engine=pet_test_engine(tmp_path,'config')
    tables=[t for t in Base.metadata.sorted_tables if t.name.startswith('pet_') or t.name in {'users','admin_users'}]
    async with engine.begin() as c:await c.run_sync(lambda c:Base.metadata.create_all(c,tables=tables))
    factory=async_sessionmaker(engine,expire_on_commit=False,autoflush=False)
    async with factory.begin() as db:
        db.add_all([AdminUser(id=1,username='super',password_hash='fixture',role='super_admin'),
                    AdminUser(id=2,username='ops',password_hash='fixture',role='ops_admin'),
                    AdminUser(id=3,username='tech',password_hash='fixture',role='tech_ops')])
        db.add(User(id=1,username='pet-owner',password_hash='fixture'))
    yield factory
    async with engine.begin() as c:await c.run_sync(lambda c:Base.metadata.drop_all(c,tables=tables))
    await engine.dispose()


async def publish_content(sessions,domain,content,op='publish-1'):
    async with sessions.begin() as db:
        current=await read_config(db,domain)
        saved=await save_draft(db,ACTOR,domain,content,expected_revision=current['draft_revision'],base_version=current['version'])
        await validate_draft(db,ACTOR,domain,revision=saved['draft_revision'])
    return await publish(sessions,ACTOR,domain,revision=saved['draft_revision'],base_version=current['version'],operation_id=op,reason='fixture')


async def setup_pet_config(sessions):
    await publish_content(sessions,'rules',defaults('rules'),'rules')
    async with sessions.begin() as db:
        appearance=await register_approved_resources(db)
        db.add(User(id=2,username='other-owner',password_hash='fixture'))
    await publish_content(sessions,'appearance',appearance,'appearance')


async def adopted(sessions):
    await setup_pet_config(sessions)
    now=datetime(2026,11,2,tzinfo=timezone.utc)
    async with sessions.begin() as db:pet=await pet_user_service.adopt(db,1,name='小满',acknowledged=True,request_key='adopt',clock=lambda:now)
    return pet,now


BASE = '/api/open/v1/pet'


KEYS = {1: 'sk-lxm-test-owner-one', 2: 'sk-lxm-test-owner-two'}


@pytest_asyncio.fixture
async def api(sessions, monkeypatch):
    await setup_pet_config(sessions)
    clock = SimpleNamespace(now=datetime(2026, 11, 2, tzinfo=timezone.utc))
    for module in (pet_interactions, pet_user_service, pet_records):
        monkeypatch.setattr(module, 'now_utc', lambda: clock.now)
    monkeypatch.setattr(open_api_auth, 'get_open_api_pepper', lambda: 'test-only-pepper')
    banned = set()
    class Cache:
        async def get(self, key):
            return b'1' if key in banned else None
    async def redis():
        return Cache()
    monkeypatch.setattr(open_api_auth, 'get_redis', redis)
    engine = sessions.kw['bind']
    async with engine.begin() as connection:
        await connection.run_sync(lambda c: UserApiKey.__table__.create(c))
    async with sessions.begin() as db:
        for user_id, key in KEYS.items():
            db.add(UserApiKey(user_id=user_id, key_hash=open_api_auth._hash_api_key(key), key_prefix='sk-lxm-test'))
    app = FastAPI()
    if find_spec('backend.routers.open.pet'):
        from backend.routers.open.pet import router
        app.include_router(router)
    from backend.routers.pet import router as h5_router
    app.include_router(h5_router, prefix='/api/pet')
    async def database():
        async with sessions() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise
    app.dependency_overrides[get_db] = database
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://fixture',
                           headers={'Authorization': 'Bearer ' + KEYS[1]}) as client:
        yield SimpleNamespace(client=client, sessions=sessions, clock=clock, banned=banned, app=app)
    async with engine.begin() as connection:
        await connection.run_sync(lambda c: UserApiKey.__table__.drop(c))


async def adopt(api, user_id=1):
    async with api.sessions.begin() as db:
        return await pet_user_service.adopt(db, user_id, name='小满', acknowledged=True,
                                           request_key='platform-adoption', clock=lambda:api.clock.now)


async def overlapping_requests(sessions, writer_action, waiting_action):
    """Hold the real owner lock while a second transaction submits its lock read.

    The ordinary user lookup models the read view created by API Key auth. SQL
    events only coordinate scheduling; all queries and locks execute in MySQL.
    """
    if sessions.kw['bind'].dialect.name != 'mysql':
        pytest.skip('requires disposable MySQL REPEATABLE READ')
    engine = sessions.kw['bind'].sync_engine
    lock_submitted = asyncio.Event()

    def observe_lock(connection, cursor, statement, parameters, context, executemany):
        if 'FROM users' in statement and 'FOR UPDATE' in statement:
            lock_submitted.set()

    task = None
    async with sessions.begin() as waiting:
        assert await waiting.scalar(text('SELECT @@transaction_isolation')) == 'REPEATABLE-READ'
        assert await waiting.scalar(select(User.id).where(User.id == 1)) == 1
        try:
            async with sessions.begin() as writer:
                first = await writer_action(writer)
                event.listen(engine, 'before_cursor_execute', observe_lock)
                task = asyncio.create_task(waiting_action(waiting))
                await asyncio.wait_for(lock_submitted.wait(), timeout=10)
            second = await asyncio.wait_for(task, timeout=10)
            return first, second
        finally:
            if event.contains(engine, 'before_cursor_execute', observe_lock):
                event.remove(engine, 'before_cursor_execute', observe_lock)
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


class Bucket:
    def __init__(self):self.objects={};self.lose_response=False
    def put_object(self,key,body,headers):
        if headers.get('x-oss-object-acl')!='private' or headers.get('x-oss-forbid-overwrite')!='true':raise AssertionError('unsafe image upload')
        if key in self.objects:raise RuntimeError('immutable object exists')
        self.objects[key]=(bytes(body),dict(headers))
        if self.lose_response:raise TimeoutError('response lost after commit')
    def head_object(self,key):
        if key not in self.objects:
            error=RuntimeError('missing');error.status=404;raise error
        body,headers=self.objects[key]
        return SimpleNamespace(content_length=len(body),headers=headers)
    def get_object_acl(self,key):return SimpleNamespace(acl='private')
    def sign_url(self,method,key,seconds,**kwargs):return 'https://private.invalid/'+key+'?expires='+str(seconds)
    def delete_object(self,key):self.objects.pop(key,None)


def store():
    from backend.services.pet_photo_storage import PhotoStorage
    return PhotoStorage(Bucket(),'pet-test','acceptance')


def snapshot(pet):
    image=Image.new('RGB',(160,240),'wheat');ImageDraw.Draw(image).ellipse((30,100,130,200),fill='brown')
    output=io.BytesIO();image.save(output,format='JPEG')
    return {'data_url':'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode(),'stage':pet['stage'],'record_version':pet['record_version'],'resource_version':'approved-v4'}
