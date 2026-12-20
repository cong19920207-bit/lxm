"""一次性上传与本人草稿。票据、转写、识别线索和对象定位不进入客户端状态。"""
import asyncio
from backend.services import chat_voice_usage as meter
from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
import hmac
import json
import logging
import os
import secrets
import subprocess
from uuid import uuid4

from sqlalchemy import or_, select

from backend.database import async_session_maker
from backend.models import ChatVoiceMessage, User, VoiceDraft
from backend.services.chat_voice_admin import environment, verification
from backend.services.chat_voice_asr import StreamingASR, End
from backend.services.chat_voice_capabilities import ASR_RESOURCE, ChatContext, decide, load_published, resource_identity
from backend.services.chat_voice_storage import StoredAudio, StorageError, VoiceStorage
from backend.services.chat_voice_tts import inspect_mp3
from backend.services.memory_business_guard import guard_business_write

RATE = 16000
LIMIT = RATE * 60
IDLE = timedelta(minutes=10)
ACTIVE = ("receiving", "recognizing", "retryable", "ready")
TERMINAL = ("cancelled", "expired", "rerecord")
logger = logging.getLogger(__name__)


class DraftError(Exception):
    pass


def now():
    return datetime.utcnow()


def status(row):
    state = "expired" if row.state in ACTIVE and row.expires_at <= now() else row.state
    return dict(draft_id=row.draft_id, state=state, received_samples=row.samples,
                expires_at=row.expires_at.isoformat()+"Z", can_submit=state=="ready")


def media(row):
    return StoredAudio(row.audio_id, row.object_key, "user", row.sha256, row.byte_size)


def clear_media(row):
    row.audio_id = row.object_key = row.sha256 = row.byte_size = row.cleanup_due = None


def revoke(row, reason):
    if row.state not in ACTIVE:
        return
    row.state = reason if row.expires_at > now() else "expired"
    row.ticket_hash = row.transcript = row.cues = row.pcm_hash = None
    if row.object_key and row.cleanup_due is None:
        row.cleanup_due = now()


async def owned(db, user_id, draft_id, *, lock=False):
    q = select(VoiceDraft).where(VoiceDraft.draft_id == draft_id, VoiceDraft.user_id == user_id)
    if lock:
        await guard_business_write(db)
        q = q.with_for_update().execution_options(populate_existing=True)
    result = await db.scalar(q)
    if not result:
        raise DraftError("not_found")
    return result


async def check_user(db, user_id, lock=False):
    q = select(User.id).where(User.id==user_id, User.is_banned.is_(False))
    if not await db.scalar(q.with_for_update() if lock else q):
        raise DraftError("unavailable")


async def create(db, user_id, body, *, sessions=None):
    env = environment()
    pub = await load_published(env, sessions or async_session_maker)
    await guard_business_write(db)
    await check_user(db, user_id, lock=True)
    ctx = ChatContext(user_id, body.terminal, True, body.can_record, False,
                      body.notice_accepted, body.mic_authorized)
    proof = await verification(db, pub, body.terminal)
    if not decide(pub, ctx, proof).can_record or not body.pressed or not pub.asr:
        raise DraftError("unavailable")
    start = now()
    # 账号级串行计数，轮询不会重新签发票据。
    recent = await db.scalars(select(VoiceDraft.draft_id).where(
        VoiceDraft.user_id==user_id, VoiceDraft.created_at > start-timedelta(minutes=1)
    ).limit(12).with_for_update())
    if len(recent.all()) >= 12:
        raise DraftError("rate_limited")
    nonce = secrets.token_urlsafe(32)
    row = VoiceDraft(draft_id=str(uuid4()), user_id=user_id, request_id=body.client_message_id.encode(),
                     terminal=body.terminal, environment=env, asr_ref=pub.asr.reference,
                     asr_revision=pub.asr.revision, config_version=pub.version, samples=0,
                     ticket_hash=sha256(nonce.encode()).digest(), ticket_expires_at=start+timedelta(seconds=30),
                     created_at=start, expires_at=start+IDLE, state="receiving")
    db.add(row)
    await db.flush()
    return {**status(row), "ticket":f"{user_id}.{nonce}", "max_seconds":60,
            "ticket_expires_at":row.ticket_expires_at.isoformat()+"Z"}


def resource(row):
    r = resource_identity(row.environment, ASR_RESOURCE, row.asr_ref)
    if not r or r.revision != row.asr_revision or row.environment != environment():
        raise DraftError("unavailable")
    return r


async def consume(sessions, user_id, draft_id, nonce):
    async with sessions.begin() as db:
        await check_user(db,user_id,lock=True)
        row = await owned(db,user_id,draft_id,lock=True)
        if (row.state!="receiving" or row.ticket_expires_at<=now() or not row.ticket_hash
                or not hmac.compare_digest(row.ticket_hash,sha256(nonce.encode()).digest())):
            raise DraftError("ticket_rejected")
        r = resource(row)
        row.ticket_hash = None
        return r


async def retry_upload(db, user_id, draft_id):
    """本人明确重试完整录音。只有原声仍在客户端且尾帧摘要匹配才可就绪。"""
    await check_user(db,user_id,lock=True)
    row = await owned(db,user_id,draft_id,lock=True)
    if row.state!="retryable" or row.expires_at<=now() or not row.pcm_hash or row.object_key:
        raise DraftError("not_retryable")
    resource(row)
    nonce=secrets.token_urlsafe(32)
    row.ticket_hash=sha256(nonce.encode()).digest()
    row.ticket_expires_at=now()+timedelta(seconds=30)
    row.state="receiving"
    row.samples=0
    return {**status(row),"ticket":f"{user_id}.{nonce}","max_seconds":60,
            "ticket_expires_at":row.ticket_expires_at.isoformat()+"Z"}


async def cleanup(sessions, user_id, draft_id, *, storage=None):
    """锁内检查无正式引用后再删。丢失删除回执时保留定位，下轮重试。"""
    async with sessions.begin() as db:
        row = await owned(db,user_id,draft_id,lock=True)
        if row.state in ACTIVE and row.expires_at<=now():
            revoke(row,"expired")
        if (row.state not in TERMINAL or row.bound_message_id is not None or not row.object_key
                or row.environment!=environment() or (row.cleanup_due and row.cleanup_due>now())):
            return
        ref = media(row)
        if await db.scalar(select(ChatVoiceMessage.audio_id).where(or_(
                ChatVoiceMessage.audio_id==ref.audio_id, ChatVoiceMessage.object_key==ref.object_key
        )).with_for_update()):
            return
        try:
            store = storage or VoiceStorage.configured(row.environment)
            await meter.storage_io(sessions,store,"delete",ref,ref)
        except StorageError:
            row.cleanup_due = now()+timedelta(minutes=1)
            return
        clear_media(row)


async def cancel(sessions, user_id, draft_id, reason="cancelled", *, storage=None):
    async with sessions.begin() as db:
        row = await owned(db,user_id,draft_id,lock=True)
        revoke(row,reason)
        result = status(row)
        pending = bool(row.object_key and row.state in TERMINAL)
    if pending:
        await cleanup(sessions,user_id,draft_id,storage=storage)
    return result


async def revoke_account(db, user_id):
    rows = (await db.scalars(select(VoiceDraft).where(
        VoiceDraft.user_id==user_id,VoiceDraft.state.in_(ACTIVE)).with_for_update())).all()
    for row in rows:
        revoke(row,"cancelled")


async def sweep(sessions=async_session_maker, *, storage=None):
    async with sessions() as db:
        q = select(VoiceDraft.user_id,VoiceDraft.draft_id).where(
            VoiceDraft.environment==environment(), or_(
                VoiceDraft.state.in_(ACTIVE) & (VoiceDraft.expires_at<=now()),
                VoiceDraft.state.in_(TERMINAL) & (VoiceDraft.cleanup_due<=now())))
        ids = (await db.execute(q.order_by(VoiceDraft.expires_at).limit(50))).all()
    for uid,did in ids:
        await cleanup(sessions,uid,did,storage=storage)


async def run_cleanup():
    while True:
        try:
            if environment()!="unconfigured":
                await sweep()
        except Exception:
            logger.warning("chat_voice_draft_cleanup_deferred")
        await asyncio.sleep(30)


class Recording:
    """每帧为 4 字节大端连续序号和最多 200 ms 的 s16le。尾帧核验累计样本和摘要。"""
    def __init__(self):
        self.data = bytearray()
        self.seq = 0
        self.started = False
        self.inside = False
        self.closed = False

    def push(self, event):
        if self.closed:
            raise DraftError("closed")
        if event["type"]=="websocket.disconnect":
            raise DraftError("incomplete")
        raw = event.get("bytes")
        if raw is not None:
            if (not self.started or not 6<=len(raw)<=6404 or len(raw)%2
                    or int.from_bytes(raw[:4],"big")!=self.seq or len(self.data)+len(raw)-4>LIMIT*2
                    or self.seq>=6000):
                raise DraftError("invalid_frame")
            chunk = raw[4:]
            if not self.seq and chunk.startswith((b"RIFF",b"OggS",b"ID3",b"fLaC",b"\x1aE\xdf\xa3")):
                raise DraftError("invalid_format")
            self.data.extend(chunk)
            self.seq+=1
            return chunk
        text = event.get("text")
        if not isinstance(text,str) or len(text)>512:
            raise DraftError("invalid_control")
        msg = json.loads(text)
        if not isinstance(msg,dict):
            raise DraftError("invalid_control")
        if msg.get("type")=="cancel":
            self.closed = True
            return "cancel"
        if not self.started:
            if msg!={"type":"start","format":"pcm_s16le","rate":RATE,"channels":1} or type(msg["channels"])!=int:
                raise DraftError("invalid_format")
            self.started=True
            return
        if msg.get("type")=="zone" and type(msg.get("inside"))==bool:
            self.inside = msg["inside"]
            return
        if msg.get("type")!="end":
            raise DraftError("invalid_control")
        self.closed=True
        if self.inside or msg.get("inside") is True:
            return "cancel"
        if (set(msg)!={"type","seq","samples","sha256","inside"} or msg["inside"] is not False
                or type(msg["seq"])!=int or msg["seq"]!=self.seq or type(msg["samples"])!=int
                or msg["samples"]*2!=len(self.data) or msg["sha256"]!=sha256(self.data).hexdigest()
                or len(self.data)<2*RATE or not any(self.data)):
            raise DraftError("invalid_tail")
        return "end"


def transcode(pcm):
    result = subprocess.run([os.getenv("CHAT_VOICE_FFMPEG","ffmpeg"), "-nostdin","-loglevel","error",
        "-protocol_whitelist","pipe","-f","s16le","-ar","16000","-ac","1","-i","pipe:0",
        "-ac","1","-map_metadata","-1","-f","mp3","pipe:1"], input=pcm,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,check=True)
    if not result.stdout or inspect_mp3(result.stdout,sample_rate=RATE)[0]!="success":
        raise DraftError("encoding_failed")
    return result.stdout


class Upload:
    def __init__(self, sessions, uid, did, asr, storage):
        self.sessions, self.uid, self.did = sessions, uid, did
        self.asr, self.storage = asr, storage
        self.frames = asyncio.Queue(maxsize=64)
        self.recording = Recording()

    async def stream(self):
        while True:
            chunk = await self.frames.get()
            yield chunk
            if isinstance(chunk, End):
                return

    async def usage(self, item):
        async with self.sessions.begin() as db:
            row = await owned(db,self.uid,self.did,lock=True)
            await meter.record(db,meter.entry(row.environment,"asr",self.did,asdict(item),testing=item.testing))
            prior = row.usage or {}
            row.usage = {**asdict(item),"started_at":item.started_at.isoformat(),
                         "prior":prior.get("prior",[])+([{k:v for k,v in prior.items() if k!="prior"}] if prior else [])}

    async def progress(self, expected, next_state, ref=None, result=None, *, usable=None):
        async with self.sessions.begin() as db:
            await check_user(db,self.uid)
            row = await owned(db,self.uid,self.did,lock=True)
            if row.state!=expected or row.expires_at<=now():
                raise DraftError("inactive")
            resource(row)
            if expected=="receiving" and next_state=="recognizing":
                digest=sha256(self.recording.data).digest()
                if row.pcm_hash and row.pcm_hash!=digest:
                    raise DraftError("different_recording")
                row.pcm_hash=digest
            row.samples=len(self.recording.data)//2
            row.state=next_state
            row.expires_at=now()+IDLE
            if ref:
                row.audio_id,row.object_key,row.sha256,row.byte_size=ref.audio_id,ref.object_key,ref.sha256,ref.byte_size
                # 发生进程中断也保留本次定位，避免清理与尚在进行的 PUT 竞态。
                row.cleanup_due=now()+timedelta(minutes=2)
            if result:
                row.cleanup_due=None
                row.transcript=result.text.strip()
                row.cues=[asdict(x) for x in result.cues]
            if usable is not None:
                row.usage={**(row.usage or {}),"usable":usable}
            return status(row)

    async def receive(self, socket):
        task = None
        try:
            loop=asyncio.get_running_loop()
            async with asyncio.timeout(75):
                while True:
                    async with asyncio.timeout(10):
                        event=await socket.receive()
                    item=self.recording.push(event)
                    if item=="cancel":
                        return await cancel(self.sessions,self.uid,self.did,storage=self.storage)
                    if item=="end":
                        released=loop.time()
                        break
                    if not isinstance(item,bytes):
                        continue
                    await self.progress("receiving","receiving")
                    if task is None:
                        task=asyncio.create_task(self.asr.recognize(
                            self.stream(),self.did,testing=False,record_usage=self.usage))
                    if task.done():
                        raise DraftError("early_end")
                    await self.frames.put(item)
            await self.progress("receiving","recognizing")
            try:
                async with asyncio.timeout_at(released+10):
                    await self.frames.put(End(released))
                    result=await task
            except TimeoutError:
                return await self.progress("recognizing","retryable")
            if result.usage.outcome in ("interrupted","timeout","provider_error"):
                return await self.progress("recognizing","retryable")
            usable=bool(result.final_received and result.usage.outcome=="success" and (result.text or "").strip())
            await self.progress("recognizing","recognizing",usable=usable)
            if not usable:
                raise DraftError("no_final")
            mp3=await asyncio.to_thread(transcode,bytes(self.recording.data))
            ref=self.storage.reserve("user",mp3)
            await self.progress("recognizing","recognizing",ref=ref)
            try:
                await meter.storage_io(self.sessions,self.storage,"upload",ref,"user",mp3,reserved=ref)
                return await self.progress("recognizing","ready",result=result)
            finally:
                result.clear_cues()
                async with self.sessions.begin() as db:
                    row=await owned(db,self.uid,self.did,lock=True)
                    if row.state!="ready" and row.object_key:
                        row.cleanup_due=now()
        except (DraftError, ValueError, TimeoutError, OSError, StorageError, subprocess.SubprocessError):
            return await cancel(self.sessions,self.uid,self.did,"rerecord",storage=self.storage)
        finally:
            self.recording.data.clear()
            if task:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
