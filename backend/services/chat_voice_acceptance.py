"""STEP-047 内部验收记录。复用配置锁与审计，不提供从后台表单填「已通过」的入口。"""
from dataclasses import dataclass
import re
from typing import get_args

from backend.services import chat_voice_admin as cfg
from backend.services.chat_voice_capabilities import Scope, Style
from backend.services.chat_voice_permissions import WRITERS


COMMON = frozenset({"device", "hard_rules", "timing", "rollback"})
REQUIRED = {
    "recording": COMMON | {"gateway", "asr", "private_recording", "owner_playback"},
    "reply": COMMON | {"playback", "recovery", "model_review", "standard", "verbatim"},
}


def device_key(environment, terminal):
    return f"chat_voice_terminal_{environment}_{terminal}"


async def prompt_revision(db, lock=False):
    # 功能开关的发布本身不改变模型。只绑定普通聊天的模板、解析器及模型依赖。
    from backend.services.chat_prompt_governance import dependencies
    return cfg.digest(await dependencies(db, cfg.CONFIG_KEY, lock=lock))


def continuous_pass(service, data):
    """重测一个风格不撤掉仍然合格的基础能力。曾经失败的项必须重新验收。"""
    old = cfg.proof_value(service)
    since = old.get("passed_since", {})
    if not isinstance(since, dict):
        since = {}

    def passed(value):
        names = set()
        if value.get("passed") is True:
            names.add("recording")
        if value.get("standard") is True:
            names.add("reply")
            styles = value.get("styles")
            if isinstance(styles, dict):
                names.update(k for k in get_args(Style) if styles.get(k) is True)
        return names

    prior = passed(old)
    return {name: since.get(name, service.version) if name in prior else service.version + 1
            for name in passed(data)}


def binding(terminal, side, service, prompt):
    if not service or not service.is_active or service.version < 1:
        return None
    since = cfg.proof_value(service).get("passed_since", {})
    if not isinstance(since, dict):
        return None
    revision = since.get(side, service.version)
    if type(revision) is not int or not 1 <= revision <= service.version:
        return None
    return cfg.digest([terminal, side, service.config_key, revision, prompt if side == "reply" else None])


def reviewed_styles(receipt, tts, verified):
    approved = receipt.get("styles")
    version = receipt.get("service_revision")
    since = tts.get("passed_since", {})
    if not isinstance(approved, list) or type(version) is not int or not isinstance(since, dict):
        return frozenset()
    return frozenset(k for k in verified if k in approved and type(since.get(k)) is int and 0 < since[k] <= version)


def accepted(device, side, stamp, scope):
    """旧的资源键、其他端的结论或只覆盖部分账号的证据都不能支持扩大开放。"""
    receipt = device.get(side)
    if not stamp or not isinstance(receipt, dict) or receipt.get("binding") != stamp:
        return False
    checks = receipt.get("checks")
    if (not isinstance(checks, list) or checks != sorted(REQUIRED[side])
            or not isinstance(receipt.get("report_sha256"), str)
            or not re.fullmatch("[0-9a-f]{64}", receipt["report_sha256"])):
        return False
    try:
        tested = Scope.model_validate_json(cfg.encode(receipt.get("scope")))
    except (TypeError, ValueError):
        return False
    return tested.mode == "all" or (tested.mode == "accounts" and scope.mode != "all"
                                     and set(scope.accounts).issubset(tested.accounts))


@dataclass(frozen=True)
class Target:
    environment: str
    terminal: str
    side: str
    binding: str | None
    device_revision: int
    config_version: int
    draft_revision: int
    service_revision: int
    service_styles: frozenset[str]


async def target(db, terminal, side, *, lock=False):
    """评审前取快照，录入时重新检查，避免旧报告被绑定到新组合。"""
    if terminal not in cfg.TERMINALS or side not in cfg.SIDES:
        raise cfg.Invalid("terminal", "终端或方向无效")
    state = await cfg.state(db, lock=lock)
    pub = state.candidate
    key = cfg.service_key(pub, side)
    service = await cfg.internal(db, key, lock)
    proof = cfg.proof_value(service)
    current = await cfg.internal(db, device_key(pub.config.environment, terminal), lock)
    prompt = await prompt_revision(db,lock) if side=="reply" else None
    required = "passed" if side=="recording" else "standard"
    stamp = binding(terminal,side,service,prompt) if proof.get(required) is True else None
    reviewed = proof.get("styles")
    styles = frozenset(s for s in get_args(Style) if isinstance(reviewed,dict) and reviewed.get(s) is True)
    return Target(pub.config.environment, terminal, side, stamp, current.version if current else 0,
                  pub.version, state.revision, service.version if service else 0, styles)


async def register(db, actor, expected, *, report_sha256, scope, checks, styles=frozenset()):
    """仅由已鉴权的内部验收流程调用。报告摘要指向分端版本、实测结果和限制，不保存正文。"""
    if actor.role not in WRITERS or actor.is_active is not True or actor.is_locked is not False:
        raise cfg.Invalid("operator", "无权登记分端验收")
    terminal, side = expected.terminal, expected.side
    if expected != await target(db, terminal, side, lock=True):
        cfg.conflict()
    if (not isinstance(report_sha256, str) or not re.fullmatch("[0-9a-f]{64}", report_sha256)
            or not isinstance(scope,Scope) or not isinstance(checks, (set,frozenset))
            or not checks.issubset(REQUIRED[side]) or not isinstance(styles, (set,frozenset))
            or not styles.issubset(expected.service_styles) or (side=="recording" and styles)):
        raise cfg.Invalid("evidence", "验收报告或适用范围无效")
    key = device_key(cfg.environment(),terminal)
    device = await cfg.read_proof(db,key,lock=True)
    if scope.mode=="off":
        device.pop(side,None)
    else:
        if not expected.binding or checks!=REQUIRED[side]:
            raise cfg.Invalid("evidence", "本方向缺少实测依据")
        device[side] = dict(binding=expected.binding, report_sha256=report_sha256,
                            service_revision=expected.service_revision,
                            scope=scope.model_dump(mode="json"), checks=sorted(checks), styles=sorted(styles))
    await cfg.record(db,key,device,actor.username)
    if expected.environment == "production" and expected.config_version >= 2:
        # 首次正式评审即终止该方向的人工许可，撤销报告也不能恢复旧许可。
        from backend.services.chat_voice_manual_release import KEY
        decision = await cfg.read_proof(db, KEY, lock=True)
        path = f"terminals.{terminal}.{side}"
        if (decision.get("version") == expected.config_version
                and isinstance(decision.get("bindings"), dict) and path in decision["bindings"]):
            del decision["bindings"][path]
            await cfg.record(db, KEY, decision, actor.username)
    await cfg.log_operation(db,actor,"chat_voice","terminal_review",f"{terminal} {side} {scope.mode}",
                            after_value=cfg.encode(dict(report=report_sha256, checks=sorted(checks),
                                                       count=len(scope.accounts), styles=sorted(styles))))
