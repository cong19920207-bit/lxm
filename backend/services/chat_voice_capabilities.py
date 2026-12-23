"""聊天语音配置与能力快照。开关、终端声明和服务端实测证据互不替代。"""
from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
import re
from time import time
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from backend.config import get_chat_voice_credentials
from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY
from backend.database import async_session_maker
from backend.models import AdminConfig
from backend.services.realtime_voice_config_service import (
    _validate_published_persona_ref, validate_trusted_voice_bundle,
)

CONFIG_KEY = "chat_voice_config"
ASR_RESOURCE = "volc.seedasr.sauc.duration"
TTS_RESOURCE = "seed-icl-2.0"
STANDARD = "seed-tts-2.0-standard"
EXPRESSIVE = "seed-tts-2.0-expressive"
MAPPING_VERSION = "v1"
Terminal = Literal["iphone_safari", "ios_chrome", "android_chrome", "wechat", "desktop_chrome"]
Style = Literal["gentle", "comforting", "happy", "playful", "cute", "shy", "sleepy"]


def browser_terminal(agent: str) -> Terminal | None:
    """终端分组只用于选取配置，开放仍须本人资格和同环境实测证据。"""
    ua = agent.lower()
    if "micromessenger/" in ua:
        return "wechat"
    if any(brand in ua for brand in ("edg/", "edga/", "opr/", "samsungbrowser/", "; wv)")):
        return None
    if "crios/" in ua and any(device in ua for device in ("iphone", "ipad", "ipod", "macintosh")):
        return "ios_chrome"
    if "iphone" in ua and "version/" in ua and "safari/" in ua:
        return "iphone_safari"
    if "chrome/" in ua:
        if "android" in ua:
            return "android_chrome"
        if "mobile" not in ua:
            return "desktop_chrome"
    return None


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Scope(_Config):
    mode: Literal["off", "accounts", "all"] = "off"
    accounts: tuple[int, ...] = ()

    @model_validator(mode="after")
    def check_list(self):
        if ((self.mode == "accounts") != bool(self.accounts)
                or any(i <= 0 for i in self.accounts) or len(self.accounts) != len(set(self.accounts))):
            raise ValueError("账号范围无效")
        return self

    def allows(self, user_id: int) -> bool:
        return self.mode == "all" or (self.mode == "accounts" and user_id in self.accounts)


class TerminalScope(_Config):
    recording: Scope = Scope()
    reply: Scope = Scope()


class ChatVoiceConfig(_Config):
    schema_version: Literal[1] = 1
    environment: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    terminals: dict[Terminal, TerminalScope] = Field(default_factory=dict)
    asr_resource: Literal["volc.seedasr.sauc.duration"] = ASR_RESOURCE
    tts_resource: Literal["seed-icl-2.0"] = TTS_RESOURCE
    asr_ref: Literal["chat_asr", "doubao_s2s"] = "chat_asr"
    tts_ref: Literal["chat_tts", "doubao_s2s"] = "chat_tts"
    enhancements: frozenset[Style] = frozenset()


@dataclass(frozen=True)
class VoiceSnapshot:
    config_version: int
    persona_version: int
    persona_hash: str
    voice_id: str = field(repr=False)
    voice_version: str
    speech_rate: int
    loudness_rate: int
    expressive: bool


@dataclass(frozen=True)
class Resource:
    environment: str
    name: str
    reference: str
    revision: bytes = field(repr=False)


def resource_identity(environment: str, name: str, reference: str) -> Resource | None:
    pair = get_chat_voice_credentials(reference)
    if not pair:
        return None
    # 仅在服务端比较凭据轮换前后的证据，不交给模型或客户端。
    return Resource(environment, name, reference, sha256("\0".join(pair).encode()).digest())


@dataclass(frozen=True)
class Published:
    version: int
    config: ChatVoiceConfig
    voice: VoiceSnapshot | None
    # 只存在于本机运行快照。不会从管理表单、请求体或验收记录反序列化。
    preview_scope: Scope | None = None

    @property
    def asr(self):
        c = self.config
        return resource_identity(c.environment, c.asr_resource, c.asr_ref)

    @property
    def tts(self):
        c = self.config
        return resource_identity(c.environment, c.tts_resource, c.tts_ref)


def local_preview_scope() -> Scope | None:
    """仅接受本机明确指定的一种试用范围。全部账号仅限本项目本机 Docker。"""
    if os.getenv("CHAT_VOICE_ENV") != "local" or os.getenv("VOICE_ALLOW_INSECURE_LOCAL") != "1":
        return None
    value = os.getenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID", "")
    all_accounts = os.getenv("CHAT_VOICE_LOCAL_PREVIEW_ALL", "")
    if all_accounts == "1" and not value and os.getenv("MEMORY_RUNTIME_ENVIRONMENT_ID") == "local-docker:lxmfor":
        return Scope(mode="all")
    if (all_accounts in ("", "0") and re.fullmatch(r"[1-9][0-9]{0,9}", value)
            and int(value) <= 2147483647):
        return Scope(mode="accounts", accounts=(int(value),))
    return None


def runtime_view(pub: Published) -> Published:
    """首次发布前的本机试用。沿用通话应用与已发布音色，不生成任何已通过的证据。"""
    scope = local_preview_scope()
    if not scope or pub.config.environment != "local" or pub.version != 0 or not pub.voice:
        return pub
    if len(os.getenv("CHAT_VOICE_PLAYBACK_SECRET", "").encode()) < 32:
        return pub
    from backend.services.chat_voice_storage import StorageError, VoiceStorage
    try:
        VoiceStorage.configured("local")  # 构造私有存储客户端，不发出请求
    except StorageError:
        return pub
    config = ChatVoiceConfig(environment="local", asr_ref="doubao_s2s", tts_ref="doubao_s2s")
    return Published(0, config, pub.voice, preview_scope=scope)


async def read_published_voice(db, *, lock=False) -> VoiceSnapshot | None:
    query = select(AdminConfig).where(
        AdminConfig.config_key == VOICE_CALL_CONFIG_KEY, AdminConfig.is_active.is_(True),
        AdminConfig.is_draft.is_(False)).limit(2)
    rows = (await db.scalars(query.with_for_update() if lock else query)).all()
    if len(rows) != 1 or rows[0].version < 1:
        return None
    try:
        config = json.loads(rows[0].config_value)
        if (validate_trusted_voice_bundle(VOICE_CALL_CONFIG_KEY, config)
                or await _validate_published_persona_ref(db, config)):
            return None
        persona, voice = config["persona_ref"], config["voice"]
        # 与通话客户端一致，只读当前生效音色，不从候选列表另选。
        return VoiceSnapshot(rows[0].version, persona["version"], persona["content_sha256"],
                             voice["voice_id"], voice["voice_version"], voice["speech_rate"],
                             voice["loudness_rate"], voice["expressive"])
    except (ValueError, KeyError, TypeError):
        return None


async def load_published(environment: str, sessions=async_session_maker) -> Published:
    """使用独立事务查询正式行，避免撤回后仍命中旧缓存或调用方的旧事务。"""
    closed = Published(0, ChatVoiceConfig(environment=environment), None)
    try:
        async with sessions() as db:
            rows = (await db.execute(select(AdminConfig.version, AdminConfig.config_value).where(
                AdminConfig.config_key == CONFIG_KEY, AdminConfig.is_active.is_(True),
                AdminConfig.is_draft.is_(False)).limit(2))).all()
            if not rows and environment == "local" and local_preview_scope():
                # 撤回、停用或配置损坏均不能重新触发试用。
                history = await db.scalar(select(AdminConfig.id).where(
                    AdminConfig.config_key == CONFIG_KEY, AdminConfig.is_draft.is_(False)).limit(1))
                if history is None:
                    return runtime_view(Published(0, closed.config, await read_published_voice(db)))
            if len(rows) != 1 or rows[0].version < 1:
                return closed
            config = ChatVoiceConfig.model_validate_json(rows[0].config_value)
            if config.environment != environment:
                return closed
            try:
                voice = await read_published_voice(db)
            except SQLAlchemyError:
                voice = None
            return Published(rows[0].version, config, voice)
    except (SQLAlchemyError, TypeError, ValueError):
        return closed


@dataclass(frozen=True)
class Verification:
    """由服务端提供仍有效的组合，默认没有任何验证。"""
    environment: str
    terminal: str
    input_passed: bool = False
    output_passed: bool = False
    private_recording: bool = False
    asr: Resource | None = None
    tts: Resource | None = None
    voice: VoiceSnapshot | None = None
    standard_model: str | None = None
    expressive_model: str | None = None
    mapping_version: str | None = None
    styles: frozenset[str] = frozenset()
    manual_recording: bool = False
    manual_reply: bool = False


ACCEPTANCE_TERMINALS = ("desktop_chrome", "iphone_safari", "android_chrome")


@dataclass(frozen=True)
class AcceptanceWindow:
    account: int
    expires_at: int


def acceptance_window(pub: Published, verified: Verification) -> AcceptanceWindow | None:
    """生产单人验收只读部署授权及服务实测，不改正式范围和分端记录。"""
    raw = os.getenv("CHAT_VOICE_ACCEPTANCE_WINDOW", "")
    if not raw:
        return None
    match = re.fullmatch(r"([1-9][0-9]{0,9}):([1-9][0-9]{0,9}):([1-9][0-9]{0,9}):([1-9][0-9]{9})", raw)
    if not match:
        return None
    account, version, voice_version, start = map(int, match.groups())
    end = start + 86400
    if (account > 2147483647 or not start <= time() < end
            or os.getenv("CHAT_VOICE_ENV") != "production" or pub.config.environment != "production"
            or verified.environment != "production" or verified.terminal not in ACCEPTANCE_TERMINALS
            or os.getenv("VOICE_ALLOW_INSECURE_LOCAL") == "1" or pub.preview_scope is not None
            or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID") or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_ALL") == "1"
            or len(os.getenv("CHAT_VOICE_PLAYBACK_SECRET", "").encode()) < 32
            or pub.version != version or not pub.voice or pub.voice.config_version != voice_version
            or any(s.recording.mode != "off" or s.reply.mode != "off" for s in pub.config.terminals.values())
            or not verified.asr or verified.asr != pub.asr or not verified.tts or verified.tts != pub.tts
            or verified.voice != pub.voice or verified.standard_model != STANDARD):
        return None
    return AcceptanceWindow(account, end)


@dataclass(frozen=True)
class ChatContext:
    user_id: int | None
    terminal: str
    h5_chat: bool
    can_record: bool
    can_play: bool
    notice_accepted: bool
    mic_authorized: bool
    time_available: bool = True


@dataclass(frozen=True)
class Capabilities:
    config_version: int
    recording_reason: str | None
    reply_reason: str | None
    voice: VoiceSnapshot | None = None
    styles: frozenset[str] = frozenset()
    tts: Resource | None = None

    @property
    def can_record(self) -> bool:
        return self.recording_reason is None

    @property
    def can_reply(self) -> bool:
        return self.reply_reason is None


def _preview_capabilities(published: Published, ctx: ChatContext) -> Capabilities:
    asr, tts = published.asr, published.tts
    recording = next((reason for ok, reason in (
        (ctx.can_record, "capture_unavailable"), (ctx.notice_accepted, "notice_required"),
        (ctx.mic_authorized, "microphone_required"), (asr is not None, "asr_unverified"),
    ) if ok is not True), None)
    reply = next((reason for ok, reason in (
        (ctx.can_play, "playback_unavailable"), (ctx.time_available, "insufficient_time"),
        (published.voice is not None and tts is not None, "tts_unverified"),
    ) if ok is not True), None)
    return Capabilities(published.version, recording, reply, published.voice if not reply else None,
                        tts=tts if not reply else None)


def decide(published: Published, context: ChatContext, verified: Verification) -> Capabilities:
    """合成前复查时仍须保留本轮原快照，不能因新发布而升级或替换。"""
    config, ctx = published.config, context
    scope = config.terminals.get(ctx.terminal, TerminalScope())
    if type(ctx.user_id) is not int or ctx.user_id <= 0:
        return Capabilities(published.version, "login_required", "login_required")
    if ctx.h5_chat is not True:
        return Capabilities(published.version, "unsupported_channel", "unsupported_channel")
    trial = published.preview_scope
    if (trial is not None or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID")
            or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_ALL") == "1"):
        # 试用范围必须与冻结时一致，不能通过表单、旧快照或正式发布扩展。
        if (trial is None or trial != local_preview_scope() or not trial.allows(ctx.user_id)
                or config.environment != "local" or published.version != 0
                or ctx.terminal not in get_args(Terminal)):
            return Capabilities(published.version, "recording_closed", "reply_closed")
        return _preview_capabilities(published, ctx)
    matches = verified.environment == config.environment and verified.terminal == ctx.terminal
    window = acceptance_window(published, verified) if matches else None
    if window and window.account == ctx.user_id:
        from backend.services.chat_voice_storage import StorageError, VoiceStorage
        try:
            VoiceStorage.configured(config.environment)
        except StorageError:
            return Capabilities(published.version, "private_storage_unavailable", "playback_unavailable")
        return _preview_capabilities(published, ctx)
    recording = next((reason for ok, reason in (
        (scope.recording.allows(ctx.user_id), "recording_closed"),
        (ctx.can_record, "capture_unavailable"), (ctx.notice_accepted, "notice_required"),
        (ctx.mic_authorized, "microphone_required"),
        (matches and (verified.input_passed or verified.manual_recording), "input_unverified"),
        (verified.private_recording, "private_storage_unavailable"),
        (verified.asr is not None and verified.asr == published.asr, "asr_unverified"),
    ) if ok is not True), None)
    reply = next((reason for ok, reason in (
        (scope.reply.allows(ctx.user_id), "reply_closed"), (ctx.can_play, "playback_unavailable"),
        (ctx.time_available, "insufficient_time"),
        (matches and (verified.output_passed or verified.manual_reply), "output_unverified"),
        (published.voice is not None and published.voice == verified.voice, "voice_unverified"),
        (verified.tts is not None and verified.tts == published.tts
         and verified.standard_model == STANDARD, "tts_unverified"),
    ) if ok is not True), None)
    styles = frozenset()
    if not reply and verified.output_passed and verified.expressive_model == EXPRESSIVE and verified.mapping_version == MAPPING_VERSION:
        styles = config.enhancements.intersection(verified.styles)
    return Capabilities(published.version, recording, reply, None if reply else published.voice,
                        styles, None if reply else verified.tts)


def may_finish_recording(started: Capabilities, *, identity_valid: bool, still_authorized: bool) -> bool:
    """仅用于已经合法开始的这一条，不可用来开启新录音。"""
    return started.can_record and identity_valid is True and still_authorized is True


def recheck_output(locked: Capabilities, current: Capabilities, *, still_authorized: bool) -> Capabilities:
    """合成前和提交前复核。仅收窄权限，原版本不可用时由调用方执行安全文字检查。"""
    if not locked.can_reply:
        return locked
    if not current.can_reply or not still_authorized or current.tts != locked.tts:
        return Capabilities(locked.config_version, locked.recording_reason, current.reply_reason or "authorization_lost")
    return Capabilities(locked.config_version, locked.recording_reason, None, locked.voice,
                        locked.styles & current.styles, locked.tts)
