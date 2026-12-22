"""独立单向流式合成。一次调用不做降级或重试，不接入实时通话。"""
import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime
import io
import json
import os
import subprocess
from time import monotonic
from uuid import uuid4
import wave

import httpx

from backend.config import get_chat_voice_credentials
from backend.services import chat_voice_ffmpeg
from backend.services.chat_voice_capabilities import (
    Capabilities, EXPRESSIVE, STANDARD, TTS_RESOURCE, Resource, VoiceSnapshot, resource_identity,
)

ENDPOINT = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
# v1 固定指令。变动时同时更新 MAPPING_VERSION，使旧验证结果失效。
DIRECTIONS = {
    "gentle": "声音柔和，语速自然，不刻意压低音量。",
    "comforting": "温和、稍慢，句间留一点停顿，不带哭腔。",
    "happy": "明快、有笑意，不喊叫。",
    "playful": "轻快，带一点笑意，避免讽刺。",
    "cute": "轻盈自然，不刻意变声或增添亲密称谓。",
    "shy": "稍有停顿、语尾轻收，避免故意结巴。",
    "sleepy": "轻柔、放松，句尾收稳，仍然清晰可听。",
}


@dataclass(frozen=True)
class Synthesis:
    call_id: str
    started_at: datetime
    elapsed_ms: int
    target_style: str
    model: str
    outcome: str
    ended: bool
    provider_code: int | None
    billed_chars: int | None
    duration_ms: int | None
    audio: bytes | None = field(repr=False)


def _failure(code, message, expressive):
    detail = str(message).lower()
    if code == 55001311 or any(k in detail for k in ("sensitive", "content safety", "unsafe", "moderation", "敏感")):
        return "safety_rejected"
    if code in (401, 403) or any(k in detail for k in (
            "permission denied", "access denied", "unauthorized", "invalid speaker", "invalidspeaker",
            "authentication failed", "未授权", "授权失效")):
        return "authorization_failed"
    if "timeout" in detail or code in (408, 504):
        return "timeout_unknown"
    if expressive:
        if any(k in detail for k in ("unsupported style", "style not supported", "context_texts not supported")):
            return "style_unsupported"
        if any(k in detail for k in ("invalidmodel", "expressive not supported", "unsupported model")):
            return "enhancement_unavailable"
    return "provider_error"


def inspect_mp3(data: bytes, *, sample_rate: int = 24000) -> tuple[str, int | None]:
    if not data:
        return "incomplete_audio", None
    try:
        proc = chat_voice_ffmpeg.run(
            [os.getenv("CHAT_VOICE_FFMPEG", "ffmpeg"), "-nostdin", "-loglevel", "error", "-xerror",
             "-protocol_whitelist", "pipe", "-f", "mp3", "-i", "pipe:0", "-vn", "-ac", "1",
             "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False)
        if proc.returncode:
            return "undecodable", None
        with wave.open(io.BytesIO(proc.stdout), "rb") as audio:
            if audio.getframerate() != sample_rate:
                return "invalid_format", None
            pcm = audio.readframes(audio.getnframes())
            if not pcm:
                return "incomplete_audio", None
            if not any(pcm):
                return "silent", None
            return "success", (len(pcm) * 500 + sample_rate - 1) // sample_rate
    except (OSError, subprocess.TimeoutExpired):
        return "decoder_unavailable", None
    except (EOFError, wave.Error):
        return "undecodable", None


async def _events(response):
    # HTTP 传输块不一定落在 JSON 边界。
    buffer = ""
    decoder = json.JSONDecoder()
    async for chunk in response.aiter_text():
        buffer = (buffer + chunk).lstrip()
        while buffer:
            try:
                event, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                if len(buffer) > 8 * 1024 * 1024:
                    raise ValueError("合成事件过大")
                break
            if not isinstance(event, dict):
                raise ValueError("合成响应无效")
            yield event
            buffer = buffer[end:].lstrip()
    if buffer:
        raise ValueError("合成响应不完整")


class ChatTTS:
    def __init__(self, *, transport=None):
        self.transport = transport

    async def synthesize(self, capabilities: Capabilities, text: str, style: str | None = None, *,
                         conflict=False, timeout: float) -> Synthesis:
        if not capabilities.can_reply or not capabilities.voice or not capabilities.tts:
            raise ValueError("语音输出不可用")
        target = style if not conflict and isinstance(style, str) and style in DIRECTIONS else "natural"
        return await self._request(capabilities.tts, capabilities.voice, text, target,
                                   enhanced=target in capabilities.styles, timeout=timeout)

    async def _request(self, resource: Resource, voice: VoiceSnapshot, text: str, target: str, *,
                       enhanced: bool, timeout: float) -> Synthesis:
        """供已验证的正式调用及单独授权的服务发现测试使用。"""
        if (resource.name != TTS_RESOURCE or resource.reference not in ("chat_tts", "doubao_s2s")
                or resource != resource_identity(resource.environment, resource.name, resource.reference)):
            raise ValueError("合成资源已失效")
        if timeout <= 0 or not text.strip():
            raise ValueError("无可用时间或台词")
        app_id, access = get_chat_voice_credentials(resource.reference)
        call_id = str(uuid4())
        headers = {"X-Api-App-Id": app_id, "X-Api-Access-Key": access, "X-Api-Request-Id": call_id,
                   "X-Api-Resource-Id": resource.name, "X-Control-Require-Usage-Tokens-Return": "*"}
        model = EXPRESSIVE if enhanced else STANDARD
        params = {"speaker": voice.voice_id, "text": text, "model": model,
                  "audio_params": {"format": "mp3", "sample_rate": 24000,
                                   "speech_rate": voice.speech_rate, "loudness_rate": voice.loudness_rate}}
        if enhanced:
            params["additions"] = json.dumps({"context_texts": [DIRECTIONS[target]]}, ensure_ascii=False)
        payload = {"user": {"uid": call_id}, "req_params": params}
        started_at, start = datetime.utcnow(), monotonic()
        data = bytearray()
        count = code = duration = None
        ended, outcome = False, "missing_end"
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(transport=self.transport, trust_env=False, timeout=timeout) as client:
                    async with client.stream("POST", ENDPOINT, headers=headers, json=payload) as response:
                        if response.status_code != 200:
                            code = response.status_code
                            outcome = _failure(code, "", enhanced)
                            if code == 400:
                                # 参数拒绝可能由 HTTP 状态承载，只取分类，不透出原始错误。
                                await response.aread()
                                try:
                                    error = response.json()
                                except ValueError:
                                    error = None
                                if isinstance(error, dict) and type(error.get("code")) is int:
                                    code = error["code"]
                                    outcome = _failure(code, error.get("message"), enhanced)
                            ended = outcome != "timeout_unknown"
                        else:
                            async for event in _events(response):
                                code = event.get("code")
                                if type(code) is not int:
                                    code = None
                                    raise ValueError("无合成状态")
                                usage = event.get("usage")
                                words = usage.get("text_words") if isinstance(usage, dict) else None
                                if type(words) is int and words >= 0:
                                    count = words
                                if code not in (0, 20000000):
                                    outcome = _failure(code, event.get("message"), enhanced)
                                    ended = outcome != "timeout_unknown"
                                    break
                                if event.get("data"):
                                    data.extend(base64.b64decode(event["data"], validate=True))
                                if code == 20000000:
                                    ended = True
                                    outcome, duration = await asyncio.to_thread(inspect_mp3, bytes(data))
                                    break
        except (TimeoutError, httpx.TimeoutException):
            outcome = "timeout_unknown"
        except (httpx.HTTPError, ValueError, TypeError):
            outcome = "invalid_response"
        return Synthesis(call_id, started_at, round((monotonic()-start)*1000), target, model,
                         outcome, ended, code, count, duration, bytes(data) if outcome == "success" else None)
