"""仅针对生产 V1/R1 的一次人工发布。与分端实测报告分开存储、撤回。"""
from dataclasses import replace
import os

from backend.services.chat_voice_capabilities import (
    ACCEPTANCE_TERMINALS, TerminalScope, acceptance_window,
)
from backend.services.chat_voice_storage import StorageError, VoiceStorage

KEY = "chat_voice_manual_release_v2"
PATHS = frozenset(f"terminals.{t}.{side}" for t in ACCEPTANCE_TERMINALS
                  for side in ("recording", "reply"))


def ready(pub):
    c = pub.config
    if (os.getenv("CHAT_VOICE_ENV") != "production" or c.environment != "production"
            or c.asr_ref != "doubao_s2s" or c.tts_ref != "doubao_s2s" or c.enhancements
            or not pub.voice or pub.voice.config_version != 5 or pub.preview_scope
            or c.terminals.get("wechat", TerminalScope()) != TerminalScope()
            or os.getenv("VOICE_ALLOW_INSECURE_LOCAL") == "1"
            or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_USER_ID")
            or os.getenv("CHAT_VOICE_LOCAL_PREVIEW_ALL") == "1"
            or len(os.getenv("CHAT_VOICE_PLAYBACK_SECRET", "").encode()) < 32):
        return False
    try:
        VoiceStorage.configured("production")
    except StorageError:
        return False
    return True


def plan(state, diff, missing, evidence, stamp):
    """校验时只记录待决事项。发布时重新取锁、复算，禁止借用普通测试通过标志。"""
    from backend.services.chat_voice_admin import digest
    if (state.live.version != 1 or state.revision != 1 or diff.keys() != PATHS
            or not missing or any(pair[0]["mode"] != "off" or pair[1]["mode"] != "all"
                                  for pair in diff.values())):
        return None
    checks, versions = evidence
    window = acceptance_window(state.live, checks["desktop_chrome"])
    pins = versions.get("manual_bindings", {})
    if (not window or window.account != 1 or not ready(state.candidate)
            or pins.keys() != PATHS or not all(pins.values())):
        return None
    return digest([KEY, stamp, window.expires_at, pins, missing])


def apply(pub, checks, pins, decision):
    """只给仍绑定的方向授予运行许可，不把实测字段置为通过。"""
    saved = decision.get("bindings")
    if (pub.version < 2 or decision.get("version") != pub.version
            or not isinstance(saved, dict) or not saved or not ready(pub)):
        return
    for t in ACCEPTANCE_TERMINALS:
        scope = pub.config.terminals.get(t, TerminalScope())
        def allowed(side):
            path = f"terminals.{t}.{side}"
            return bool(getattr(scope, side).mode == "all" and pins.get(path)
                        and pins[path] == saved.get(path))
        v = checks[t]
        rec = allowed("recording") and v.asr is not None and not v.input_passed
        reply = allowed("reply") and v.tts is not None and not v.output_passed
        checks[t] = replace(v, manual_recording=rec, manual_reply=reply,
                            private_recording=v.private_recording or rec)


async def publish(db, state, operator, diff, pins=None):
    """单侧关停时只保留未改动的方向。已撤回的范围不能通过恢复历史配置重新放行。"""
    from backend.services.chat_voice_admin import read_proof, record
    version = state.live.version
    if pins is None:
        if version < 2 or state.live.config.environment != "production":
            return
        old = await read_proof(db, KEY, lock=True)
        if old.get("version") != version or not isinstance(old.get("bindings"), dict):
            return
        pins = {k: v for k, v in old["bindings"].items() if k in PATHS and k not in diff}
        if diff.keys() - PATHS:
            pins = {}
    await record(db, KEY, {"version": version + 1, "bindings": pins}, operator)
