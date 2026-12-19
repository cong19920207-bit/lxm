"""B09、C16 的服务端代理及私有存储集成。真实 OSS 仅按显式授权单独执行。"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import BytesIO
import logging
import os
import secrets
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import jwt
import pytest
from backend.models import ChatVoiceMessage, ConversationLog
from backend.services.chat_voice_storage import (
    AccessDenied, StorageError, VoiceAccess, VoiceStorage, delete_revoked, revoke,
)
from tests.chat_voice_support import resource, voice_db


class Missing(Exception):
    status = 404


class Bucket:
    def __init__(self):
        self.data = {}
        self.fail_delete = False
        self.acl = "private"

    def put_object(self, key, data, headers):
        assert headers["x-oss-forbid-overwrite"] == "true"
        assert headers["x-oss-object-acl"] == "private"
        assert headers["Cache-Control"] == "private, no-store"
        assert key not in self.data
        self.data[key] = data, headers

    def get_object_acl(self, key):
        return SimpleNamespace(acl=self.acl)

    def head_object(self, key):
        if key not in self.data:
            raise Missing()
        raw, headers = self.data[key]
        return SimpleNamespace(content_length=len(raw), headers=headers)

    def get_object(self, key, byte_range=None):
        raw, _ = self.data[key]
        return BytesIO(raw if byte_range is None else raw[byte_range[0]:byte_range[1]+1])

    def delete_object(self, key):
        if self.fail_delete:
            raise ValueError("mock-secret")
        self.data.pop(key, None)


async def bind(sessions, ref):
    async with sessions.begin() as db:
        msg = ConversationLog(user_id=1, role=ref.role, content="不可外传的测试原稿", message_type="voice")
        db.add(msg)
        await db.flush()
        db.add(resource(msg, audio_id=ref.audio_id, object_key=ref.object_key,
                        byte_size=ref.byte_size, sha256=ref.sha256))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["assistant", "user"])
async def test_reauthorize_every_read(voice_db, caplog, role):
    bucket = Bucket()
    storage = VoiceStorage(bucket, "test")
    content = b"private-audio-test"
    ref = storage.upload(role, content)
    assert ref.object_key.startswith(f"chat-voice/test/{role}/")
    assert ref.object_key.endswith(f"/{ref.audio_id}.mp3")
    await bind(voice_db, ref)
    authorized = AsyncMock(return_value=True)
    key = secrets.token_bytes(32)
    proxy = VoiceAccess(voice_db, storage, key, authorized)
    caplog.set_level(logging.INFO)
    with pytest.raises(AccessDenied):
        await proxy.issue(2, ref.audio_id)
    old = await proxy.issue(1, ref.audio_id)
    with pytest.raises(AccessDenied):
        await proxy.read(2, old)
    future = datetime.now(timezone.utc) + timedelta(seconds=301)
    with patch.object(jwt.api_jwt, "datetime") as clock:
        clock.now.return_value = future
        with pytest.raises(AccessDenied):
            await proxy.read(1, old)
    ticket = await proxy.issue(1, ref.audio_id)
    assert ticket != old
    full = await proxy.read(1, ticket)
    assert full.data == content and full.headers["Cache-Control"] == "private, no-store"
    part = await proxy.read(1, ticket, (2, 5))
    assert part.status == 206 and part.data == content[2:6]
    assert part.headers["Content-Range"] == f"bytes 2-5/{len(content)}"
    authorized.return_value = False
    with pytest.raises(AccessDenied):
        await proxy.read(1, ticket)
    authorized.return_value = True
    with pytest.raises(AccessDenied):
        await delete_revoked(voice_db, storage, 1, ref.audio_id)
    async with voice_db.begin() as db:
        await revoke(db, 1, ref.audio_id)
    with pytest.raises(AccessDenied):
        await proxy.read(1, ticket, (6, 9))
    with pytest.raises(AccessDenied):
        await proxy.issue(1, ref.audio_id)
    bucket.fail_delete = True
    assert not await delete_revoked(voice_db, storage, 1, ref.audio_id)
    async with voice_db() as db:
        row = await db.get(ChatVoiceMessage, ref.audio_id)
        assert row.cleanup_status == "failed" and row.object_key == ref.object_key
    bucket.fail_delete = False
    assert await delete_revoked(voice_db, storage, 1, ref.audio_id)
    assert not bucket.data
    assert ref.audio_id in caplog.text
    for secret in (old, ticket, content.decode(), "mock-secret", "不可外传", ref.object_key):
        assert secret not in caplog.text


def test_reject_public_corruption_and_wrong_namespace():
    bucket = Bucket()
    storage = VoiceStorage(bucket, "test")
    bucket.acl = "public-read"
    with pytest.raises(StorageError) as err:
        storage.upload("user", b"test")
    assert err.value.pending.audio_id
    bucket.acl = "private"
    ref = storage.upload("user", b"test")
    with pytest.raises(StorageError):
        VoiceStorage(bucket, "prod").delete(ref)
    with pytest.raises(StorageError):
        storage.delete(replace(ref, object_key=ref.object_key.replace("user", "assistant")))
    with pytest.raises(StorageError):
        storage.read(replace(ref, sha256="b"*64))


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("CHAT_VOICE_OSS_PROBE") != "1", reason="仅在本次 OSS 实测获授权时运行")
async def test_one_private_oss_object(voice_db):
    env = "probe-" + secrets.token_hex(8)
    storage = VoiceStorage.configured(env)
    tone = subprocess.check_output([
        os.getenv("CHAT_VOICE_FFMPEG", "ffmpeg"), "-nostdin", "-v", "error",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.4", "-ar", "24000",
        "-ac", "1", "-f", "mp3", "pipe:1",
    ])
    ref = None
    try:
        try:
            ref = storage.upload("assistant", tone)
        except StorageError as error:
            ref = error.pending
            raise
        assert storage.anonymous_denied(ref)
        await bind(voice_db, ref)
        proxy = VoiceAccess(voice_db, storage, secrets.token_bytes(32), AsyncMock(return_value=True))
        ticket = await proxy.issue(1, ref.audio_id)
        assert (await proxy.read(1, ticket, (0, 31))).data == tone[:32]
        async with voice_db.begin() as db:
            await revoke(db, 1, ref.audio_id)
        with pytest.raises(AccessDenied):
            await proxy.read(1, ticket, (32, 63))
        assert await delete_revoked(voice_db, storage, 1, ref.audio_id)
        print("OSS", env, ref.audio_id, len(tone), "anonymous=403 range=206 revoked=denied deleted=404")
        ref = None
    finally:
        if ref is not None:
            print("OSS cleanup", env, ref.audio_id)
            storage.delete(ref)
