"""私有对象只经服务端读取，客户端票据不能直接访问 OSS。"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import logging
import re
from uuid import uuid4

import httpx
import jwt
from sqlalchemy import and_, select

from backend import config
from backend.services.chat_voice_usage import request, storage_io
from backend.models import ChatVoiceMessage as Audio, ConversationLog as Message

logger = logging.getLogger(__name__)
PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "Pragma": "no-cache", "Vary": "Authorization"}


class StorageError(Exception):
    def __init__(self, reason, *, pending=None):
        super().__init__(reason)
        self.pending = pending


class AccessDenied(Exception):
    headers = PRIVATE_HEADERS


class AudioRevoked(AccessDenied):
    """仅当本人已获授权且正式消息仍存在时区分已撤销。"""


class TicketExpired(AccessDenied):
    pass


class InvalidRange(AccessDenied):
    def __init__(self, size):
        self.size = size


def byte_interval(value, size):
    if value is None:
        return None
    match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", value)
    if not match or not (match[1] or match[2]):
        raise InvalidRange(size)
    if match[1]:
        start, end = int(match[1]), min(int(match[2]), size - 1) if match[2] else size - 1
    else:
        start, end = max(0, size - int(match[2])), size - 1
    if not 0 <= start <= end < size:
        raise InvalidRange(size)
    return start, end


@dataclass(frozen=True)
class StoredAudio:
    audio_id: str
    object_key: str = field(repr=False)
    role: str
    sha256: str
    byte_size: int


@dataclass(frozen=True)
class AudioPart:
    data: bytes = field(repr=False)
    headers: dict[str, str]
    status: int


class VoiceStorage:
    def __init__(self, bucket, environment: str):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", environment):
            raise StorageError("invalid_environment")
        self.bucket = bucket
        self.prefix = f"chat-voice/{environment}/"

    @classmethod
    def configured(cls, environment: str):
        import oss2
        host = config.get_oss_endpoint().removeprefix("https://").rstrip("/")
        bucket = config.get_oss_bucket()
        access, secret = config.get_oss_access_key_id(), config.get_oss_access_key_secret()
        if (not re.fullmatch(r"[a-z0-9.-]+\.aliyuncs\.com", host)
                or not all((bucket, access, secret))):
            raise StorageError("storage_unavailable")
        return cls(oss2.Bucket(oss2.Auth(access, secret), "https://" + host, bucket, connect_timeout=5),
                   environment)

    def _key(self, ref: StoredAudio):
        if (ref.role not in ("user", "assistant")
                or not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", ref.audio_id)
                or not re.fullmatch(re.escape(self.prefix + ref.role) + r"/\d{4}/\d{2}/\d{2}/"
                                    + re.escape(ref.audio_id) + r"\.mp3", ref.object_key)):
            raise StorageError("invalid_object")
        return ref.object_key

    def anonymous_denied(self, ref: StoredAudio) -> bool:
        # 不将签名传给匿名客户端，且不跟随重定向。
        url = self.bucket.sign_url("GET", self._key(ref), 60, slash_safe=True).split("?", 1)[0]
        return url.startswith("https://") and request("HEAD",httpx.head,
            url, timeout=5, follow_redirects=False, trust_env=False).status_code == 403

    def _check(self, ref: StoredAudio):
        key = self._key(ref)
        head = request("HEAD",self.bucket.head_object,key)
        if (head.content_length != ref.byte_size or head.headers.get("x-oss-meta-sha256") != ref.sha256):
            raise StorageError("metadata_mismatch")
        try:
            private = request("ACL",self.bucket.get_object_acl,key).acl == "private"
        except Exception as error:
            if getattr(error, "status", None) != 403 or getattr(error, "code", None) != "AccessDenied":
                raise
            private = self.anonymous_denied(ref)
        if not private:
            raise StorageError("object_not_private")
        self.read(ref)

    def reserve(self, role: str, mp3: bytes) -> StoredAudio:
        if not mp3 or role not in ("user", "assistant"):
            raise StorageError("invalid_audio")
        uid = str(uuid4())
        key = f"{self.prefix}{role}/{datetime.now(timezone.utc):%Y/%m/%d}/{uid}.mp3"
        return StoredAudio(uid, key, role, sha256(mp3).hexdigest(), len(mp3))

    def upload(self, role: str, mp3: bytes, *, reserved=None) -> StoredAudio:
        ref = reserved or self.reserve(role, mp3)
        key = self._key(ref)
        if role != ref.role or len(mp3) != ref.byte_size or sha256(mp3).hexdigest() != ref.sha256:
            raise StorageError("content_mismatch")
        try:
            request("PUT",self.bucket.put_object,key, mp3, headers={
                "Content-Type": "audio/mpeg", "Cache-Control": "private, no-store",
                "x-oss-object-acl": "private", "x-oss-forbid-overwrite": "true",
                "x-oss-meta-sha256": ref.sha256,
            })
        except Exception as error:
            if getattr(error, "status", None) == 409:
                raise StorageError("object_exists") from None
            # PUT 回执可能丢失，仅核对本次随机键，不重写文件。
        try:
            self._check(ref)
        except Exception:
            raise StorageError("upload_unverified", pending=ref) from None
        return ref

    def read(self, ref: StoredAudio, interval: tuple[int, int] | None = None) -> bytes:
        key = self._key(ref)
        start, end = interval or (0, ref.byte_size - 1)
        if not 0 <= start <= end < ref.byte_size:
            raise StorageError("invalid_range")
        try:
            raw = request("GET",self.bucket.get_object,key, byte_range=interval).read()
        except Exception:
            raise StorageError("read_failed") from None
        if (len(raw) != end - start + 1
                or (interval is None and sha256(raw).hexdigest() != ref.sha256)):
            raise StorageError("content_mismatch")
        return raw

    def delete(self, ref: StoredAudio) -> None:
        """只接受已由上层核实撤权或无引用的对象，并验证删除结果。"""
        key = self._key(ref)
        try:
            head = request("HEAD",self.bucket.head_object,key)
        except Exception as error:
            if getattr(error, "status", None) == 404:
                return
            raise StorageError("delete_unconfirmed") from None
        if head.headers.get("x-oss-meta-sha256") != ref.sha256 or head.content_length != ref.byte_size:
            raise StorageError("metadata_mismatch")
        try:
            request("DELETE",self.bucket.delete_object,key)
        except Exception:
            # DELETE 回执不确定时仍以同一对象的 HEAD 核实。
            pass
        try:
            request("HEAD",self.bucket.head_object,key)
        except Exception as error:
            if getattr(error, "status", None) == 404:
                return
        raise StorageError("delete_unconfirmed")


def _ref(row):
    return StoredAudio(row.audio_id, row.object_key, row.role, row.sha256, row.byte_size)


def _owned(user_id, audio_id):
    return select(Audio).where(Audio.user_id == user_id, Audio.audio_id == audio_id)


async def authorized_message(db, user_id, audio_id, authorize, *, lock=False):
    if (type(user_id) is not int or user_id <= 0 or not isinstance(audio_id, str)
            or not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", audio_id)):
        raise AccessDenied()
    query = _owned(user_id, audio_id).join(Message, and_(
        Message.id == Audio.conversation_id, Message.user_id == Audio.user_id,
        Message.role == Audio.role, Message.message_type == "voice",
    ))
    if lock:
        query = query.with_for_update()
    row = await db.scalar(query.execution_options(populate_existing=True))
    if row is None or await authorize(db, user_id, row.conversation_id) is not True:
        raise AccessDenied()
    if row.availability != "available" or row.cleanup_status != "none":
        raise AudioRevoked()
    return row


async def revoke(db, user_id: int, audio_id: str):
    """同清理决定一起提交。禁止在此事务内等待物理删除。"""
    row = await db.scalar(_owned(user_id, audio_id).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise AccessDenied()
    if row.availability == "available":
        row.availability, row.cleanup_status = "revoked", "pending"
        await db.flush()


async def delete_revoked(sessions, storage, user_id: int, audio_id: str) -> bool:
    async with sessions() as db:
        row = await db.scalar(_owned(user_id, audio_id))
        if not row or row.availability != "revoked":
            raise AccessDenied()
        if row.cleanup_status == "deleted":
            return True
        ref = _ref(row)
    try:
        await storage_io(sessions, storage, "delete", ref, ref)
        result = "deleted"
    except StorageError:
        result = "failed"
    async with sessions.begin() as db:
        row = await db.scalar(_owned(user_id, audio_id).with_for_update())
        if not row or row.availability != "revoked" or _ref(row) != ref:
            raise AccessDenied()
        if row.cleanup_status != "deleted":
            row.cleanup_status = result
        return row.cleanup_status == "deleted"


class VoiceAccess:
    """服务端代理。每次签发和使用都用新事务及当前会话授权，不依赖票据内的身份。"""
    def __init__(self, sessions, storage: VoiceStorage, signing_key: bytes, authorize):
        if not signing_key or len(signing_key) < 32:
            raise ValueError("需要独立的播放签名密钥")
        self.sessions, self.storage = sessions, storage
        self._key, self.authorize = signing_key, authorize

    async def _check(self, user_id, audio_id):
        async with self.sessions() as db:
            row = await authorized_message(db, user_id, audio_id, self.authorize)
            ref = _ref(row)
            self.storage._key(ref)
            return ref

    async def issue(self, user_id: int, audio_id: str) -> str:
        ref = await self._check(user_id, audio_id)
        return jwt.encode({"sub": str(user_id), "aud": "chat-voice", "audio": ref.audio_id,
                           "exp": datetime.now(timezone.utc) + timedelta(minutes=5), "jti": str(uuid4())},
                          self._key, algorithm="HS256")

    async def read(self, user_id: int, ticket: str, interval=None, *, expected_id=None, byte_range=None) -> AudioPart:
        try:
            claims = jwt.decode(ticket, self._key, algorithms=["HS256"], audience="chat-voice",
                                options={"require": ["exp", "sub", "audio", "jti"]})
        except jwt.ExpiredSignatureError:
            raise TicketExpired() from None
        except jwt.PyJWTError:
            raise AccessDenied() from None
        if claims["sub"] != str(user_id) or (expected_id is not None and claims["audio"] != expected_id):
            raise AccessDenied()
        ref = await self._check(user_id, claims["audio"])
        if byte_range is not None:
            interval = byte_interval(byte_range, ref.byte_size)
        data = await storage_io(self.sessions, self.storage, "read", ref, ref, interval, playback=True)
        # 存储读取期间可能已撤权，交付字节前再查一次。
        if await self._check(user_id, ref.audio_id) != ref:
            raise AccessDenied()
        headers = {**PRIVATE_HEADERS, "Content-Type": "audio/mpeg", "Accept-Ranges": "bytes",
                   "Content-Length": str(len(data))}
        if interval:
            headers["Content-Range"] = f"bytes {interval[0]}-{interval[1]}/{ref.byte_size}"
        logger.info("chat_voice_playback audio_id=%s result=ok", ref.audio_id)
        return AudioPart(data, headers, 206 if interval else 200)
