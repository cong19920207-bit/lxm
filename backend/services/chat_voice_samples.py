"""专用语音试验通道。只接受预置素材，不接收聊天正文、录音、外部地址或自由指令。"""
import asyncio
from dataclasses import asdict
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic
from uuid import uuid4
import wave

from sqlalchemy import select

from backend.config import get_chat_voice_credentials
from backend.constants.realtime_voice_config import VOICE_CALL_CONFIG_KEY
from backend.models import AdminConfig
from backend.services import chat_voice_ffmpeg
from backend.services.chat_voice_asr import End, StreamingASR
from backend.services.chat_voice_tts import ChatTTS, DIRECTIONS
from backend.services.realtime_voice_provider_service import VoiceProviderAdapter

TEXTS = {"chat": "好呀，那我就陪你聊一会儿。你想从哪里说起？",
         "walk": "今天的天气真好，我们一起出去走走吧。"}
ASR_DEMO = Path(__file__).resolve().parents[1] / "assets/chat_voice/asr-demo-v1.pcm"
ASR_HASH = "3ecd3f1116785821aaf9f5451326d5086deb69e9f5281a5bf6751a5b55d18e25"
SAMPLES = ("call", "natural", *DIRECTIONS)


async def recognize(resource):
    pcm = ASR_DEMO.read_bytes()
    if sha256(pcm).hexdigest() != ASR_HASH:
        raise ValueError("sample_changed")
    entries = []

    async def record(usage):
        entries.append(usage)

    async def frames():
        for i in range(0, len(pcm), 3200):
            await asyncio.sleep(.1)
            yield pcm[i:i+3200]
        yield End(asyncio.get_running_loop().time())

    start = monotonic()
    async with asyncio.timeout(24):
        result = await StreamingASR(resource).recognize(frames(), "admin-demo-v1", testing=True, record_usage=record)
    try:
        usage = result.usage
        if entries != [usage] or not usage.testing:
            raise ValueError("usage_unavailable")
        passed = (result.final_received and usage.outcome == "success"
                  and re.sub(r"[^\w]", "", result.text or "") == "今天天气很好我们去公园散步等我")
        return dict(text=result.text, cues=[asdict(x) for x in result.cues], call_id=usage.call_id,
                    model="bigmodel", duration_ms=usage.duration_ms, elapsed_ms=round((monotonic()-start)*1000),
                    outcome=usage.outcome, passed=passed, testing=True)
    finally:
        result.clear_cues()


async def call_config(db, voice):
    if not voice or not get_chat_voice_credentials("doubao_s2s"):
        raise ValueError("call_unavailable")
    raw = await db.scalar(select(AdminConfig.config_value).where(
        AdminConfig.config_key == VOICE_CALL_CONFIG_KEY, AdminConfig.is_active.is_(True),
        AdminConfig.is_draft.is_(False), AdminConfig.version == voice.config_version))
    config = json.loads(raw)
    if (config["voice"]["voice_id"] != voice.voice_id
            or config["s2s"]["credential_ref"] != "DOUBAO_S2S_ACCESS_KEY"):
        raise ValueError("stale_voice")
    # 行已由 read_published_voice 校验。只带协议和音色字段，不加载通话人设或历史。
    return {"s2s": config["s2s"], "voice": {k: config["voice"][k] for k in
            ("voice_id", "voice_version", "speech_rate", "loudness_rate", "expressive")}}


async def _call(snapshot, text):
    start, call_id = monotonic(), str(uuid4())
    adapter = VoiceProviderAdapter(call_id=call_id, config=snapshot, purpose="admin_test")
    pcm, reply_id = bytearray(), None
    try:
        async with asyncio.timeout(22):
            await adapter.inject_context("管理端专用试听", "")
            await adapter.create_connection(secret=get_chat_voice_credentials("doubao_s2s")[1])
            await adapter.start_session()
            await adapter.say_hello(text)
            while True:
                event = await adapter.receive_event()
                if event.kind == "tts_audio":
                    if not event.reply_id or (reply_id and event.reply_id != reply_id):
                        raise ValueError("unexpected_reply")
                    reply_id = event.reply_id
                    pcm.extend(event.payload)
                    if len(pcm) > 30 * 48000:
                        raise ValueError("duration_exceeded")
                elif event.kind == "tts_finished":
                    if not reply_id or event.reply_id != reply_id or not any(pcm) or len(pcm) % 2:
                        raise ValueError("invalid_audio")
                    break
                elif event.kind in ("session_finished", "error"):
                    raise ValueError("incomplete_audio")
        data = dict(call_id=call_id, model=snapshot["s2s"]["model_version"], control="通话 SayHello",
                    elapsed_ms=round((monotonic()-start)*1000), duration_ms=(len(pcm)+47)//48,
                    outcome="success", billed_chars=None, provider_code=None)
        return data, bytes(pcm)
    finally:
        await adapter.finish_session()


async def generate(sample, target, snapshot, voice, resource):
    """单次请求，无重试、无自动补生成。返回独立的计量和原格式音频。"""
    text = TEXTS[sample]
    if target == "call":
        data, audio = await _call(snapshot, text)
    elif target in SAMPLES:
        r = await ChatTTS()._request(resource, voice, text, target, enhanced=target in DIRECTIONS, timeout=12)
        data = dict(call_id=r.call_id, model=r.model, control=DIRECTIONS.get(target, "自然表达"),
                    elapsed_ms=r.elapsed_ms, duration_ms=r.duration_ms, outcome=r.outcome,
                    billed_chars=r.billed_chars, provider_code=r.provider_code)
        audio = r.audio if r.outcome == "success" else None
    else:
        raise ValueError("invalid_style")
    return {**data, "target":target, "testing":True, "voice_config":voice.config_version,
            "voice_version":voice.voice_version}, audio


def listening_wav(target, data):
    """统一单声道 24 kHz，保留音量、时长与停顿。去掉编码器标签。"""
    if target != "call":
        data = chat_voice_ffmpeg.run(
            [os.getenv("CHAT_VOICE_FFMPEG","ffmpeg"), "-nostdin", "-loglevel", "error", "-xerror",
             "-protocol_whitelist", "pipe", "-f", "mp3", "-i", "pipe:0", "-vn", "-ac", "1",
             "-ar", "24000", "-f", "s16le", "pipe:1"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True).stdout
    if not data or not any(data) or len(data) % 2:
        raise ValueError("invalid_pcm")
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(24000)
        f.writeframes(data)
    return out.getvalue()
