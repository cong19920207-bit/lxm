"""生产分端人工放行。保留 V2 已签发的六个许可，新增许可逐方向验证和撤回。"""
from dataclasses import dataclass, replace
import os
from typing import get_args

from backend.services.chat_voice_capabilities import (
    ACCEPTANCE_TERMINALS, STANDARD, Terminal, TerminalScope, acceptance_window,
)
from backend.services.chat_voice_storage import StorageError, VoiceStorage

KEY = "chat_voice_manual_release_v2"
PATHS = frozenset(f"terminals.{t}.{side}" for t in get_args(Terminal)
                  for side in ("recording", "reply"))
INITIAL_PATHS = frozenset(k for k in PATHS if k.split(".")[1] in ACCEPTANCE_TERMINALS)


@dataclass(frozen=True)
class Plan:
    signature: str
    bindings: dict[str, str]


def pin(identity, receipt, scope):
    from backend.services.chat_voice_admin import digest
    if not identity or scope.mode == "off":
        return None
    # 全量沿用 V2 的摘要格式。指定账号必须绑定本次名单，不能沿用全量或其他名单的授权。
    parts = [identity, receipt]
    if scope.mode == "accounts":
        parts.append(scope.model_dump(mode="json"))
    return digest(parts)


def ready(pub):
    if (os.getenv("CHAT_VOICE_ENV") != "production" or pub.config.environment != "production"
            or pub.preview_scope or os.getenv("VOICE_ALLOW_INSECURE_LOCAL") == "1"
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
    """只接受范围变更，且仅豁免未完成的分端验收。发布时在配置锁内复算。"""
    from backend.services.chat_voice_admin import digest
    pub = state.candidate
    if (not missing or not diff or diff.keys() - PATHS or not state.revision
            or state.live.version < 1 or not ready(pub)):
        return None
    checks, versions = evidence
    pins = versions.get("manual_bindings", {})
    deadline = None
    if state.live.version == 1:
        # 首次 V1 → V2 的限定条件保持不变，不能用新入口扩大旧窗口。
        c = pub.config
        window = acceptance_window(state.live, checks["desktop_chrome"])
        if (state.revision != 1 or diff.keys() != INITIAL_PATHS or not window or window.account != 1
                or not pub.voice or pub.voice.config_version != 5 or c.enhancements
                or c.asr_ref != "doubao_s2s" or c.tts_ref != "doubao_s2s"
                or any(before["mode"] != "off" or after["mode"] != "all" for before, after in diff.values())
                or any(scope != TerminalScope() for t, scope in c.terminals.items() if t not in ACCEPTANCE_TERMINALS)):
            return None
        deadline = window.expires_at
    elif state.checked.get("rollback") == [state.live.version, state.revision]:
        # 恢复历史范围不恢复旧许可，需明确另存为新草稿。
        return None

    approvals = {}
    for path, (_, after) in diff.items():
        if after["mode"] == "off":
            continue
        _, terminal, side = path.split(".")
        v = checks[terminal]
        if side == "recording":
            if not pub.asr or v.asr != pub.asr:
                return None
            if v.input_passed:
                continue
        else:
            if (not pub.voice or v.voice != pub.voice or not pub.tts or v.tts != pub.tts
                    or v.standard_model != STANDARD):
                return None
            if v.output_passed:
                continue
            if pub.config.enhancements:
                return None
        if not pins.get(path):
            return None
        approvals[path] = pins[path]
    if not approvals or len(approvals) != len(missing):
        return None
    return Plan(digest([KEY, stamp, deadline, approvals, missing]), approvals)


def apply(pub, checks, pins, decision):
    """只给仍绑定的方向授予运行许可，不把实测字段置为通过。"""
    saved = decision.get("bindings")
    if (pub.version < 2 or decision.get("version") != pub.version
            or not isinstance(saved, dict) or not saved or not ready(pub)):
        return
    for t, v in checks.items():
        def allowed(side):
            path = f"terminals.{t}.{side}"
            return bool(pins.get(path) and pins[path] == saved.get(path))
        rec = allowed("recording") and v.asr is not None and not v.input_passed
        reply = allowed("reply") and v.tts is not None and not v.output_passed
        checks[t] = replace(v, manual_recording=rec, manual_reply=reply,
                            private_recording=v.private_recording or rec)


async def publish(db, state, operator, diff, plan=None):
    """关停、换范围、正式发布均只替换变更项；不把草稿中的未变更项当作新授权。"""
    from backend.services.chat_voice_admin import read_proof, record
    version = state.live.version
    if state.live.config.environment != "production" or (version < 2 and not plan):
        return
    old = await read_proof(db, KEY, lock=True)
    pins = {}
    if version >= 2 and old.get("version") == version and isinstance(old.get("bindings"), dict):
        pins = {k: v for k, v in old["bindings"].items() if k in PATHS and k not in diff}
    if plan:
        pins.update(plan.bindings)
    if old or pins:
        await record(db, KEY, {"version": version + 1, "bindings": pins}, operator)
