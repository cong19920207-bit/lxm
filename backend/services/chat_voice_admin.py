"""聊天语音后台。按环境、方向与修订发布，测试凭据只由服务端产生。"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from typing import get_args

from pydantic import ValidationError
from sqlalchemy import select

from backend.config import get_chat_voice_credentials
from backend.constants import (
    ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED,
    ADMIN_ERR_VOICE_CONFIG_CONFLICT, ADMIN_ERR_VOICE_CONFIG_INVALID,
)
from backend.models import AdminConfig, User
from backend.services import chat_voice_manual_release as manual
from backend.services.chat_client_timing import CLIENT_TIMING
from backend.services.chat_voice_capabilities import (
    CONFIG_KEY, EXPRESSIVE, MAPPING_VERSION, STANDARD, ChatVoiceConfig, Published, Terminal,
    ACCEPTANCE_TERMINALS, TerminalScope, Verification, acceptance_window, read_published_voice, runtime_view,
)
from backend.services.step5_5_service import STEP5_5_SWITCH_CONFIG_KEY, _is_switch_on
from backend.utils.admin_auth import log_operation

TERMINALS = get_args(Terminal)
SIDES = ("recording", "reply")
CHECK = "chat_voice_checked_revision"
REASONS = ("灰度验证", "范围调整", "紧急停用", "切换资源", "恢复历史配置")


def environment():
    return os.getenv("CHAT_VOICE_ENV") or "unconfigured"


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(obj):
    return sha256(encode(obj).encode()).hexdigest()


def values(config):
    result = config.model_dump(mode="json")
    result["enhancements"] = sorted(config.enhancements)
    for t in TERMINALS:
        result["terminals"].setdefault(t, TerminalScope().model_dump(mode="json"))
    return result


class Invalid(Exception):
    def __init__(self, field, message, code=ADMIN_ERR_VOICE_CONFIG_INVALID):
        self.field, self.message, self.code = field, message, code


def conflict():
    raise Invalid("revision", "版本已变更，请重新读取并比较", ADMIN_ERR_VOICE_CONFIG_CONFLICT)


def parse_config(payload):
    try:
        result = ChatVoiceConfig.model_validate_json(encode(payload))
    except ValidationError as e:
        loc = e.errors(include_input=False)[0]["loc"]
        raise Invalid(".".join(map(str, loc)) or "config", "字段只读或取值无效，请检查范围、账号和资源") from None
    if result.environment != environment():
        raise Invalid("environment", "环境与当前服务不匹配")
    if len(encode(payload).encode()) > 50000:
        raise Invalid("terminals", "账号范围超过配置容量")
    return result


def service_key(pub, side):
    """换应用、密钥、音色版本、模型或映射时，不继承旧验证。"""
    res = pub.asr if side == "recording" else pub.tts
    if not res or environment() == "unconfigured":
        return None
    identity = [res.environment, res.name, res.reference, res.revision.hex()]
    if side == "reply":
        if not pub.voice:
            return None
        identity.extend([asdict(pub.voice), STANDARD, EXPRESSIVE, MAPPING_VERSION])
    else:
        identity.append("bigmodel-2.0")
    return "chat_voice_proof_" + digest(identity)


async def internal(db, key, lock=False):
    if not key:
        return None
    stmt = select(AdminConfig).where(AdminConfig.config_key == key, AdminConfig.is_draft.is_(False))
    rows = (await db.scalars(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)).all()
    if len(rows) > 1:
        conflict()
    return rows[0] if rows else None


async def read_proof(db, key, lock=False):
    return proof_value(await internal(db, key, lock))


def proof_value(item):
    if item and item.is_active:
        try:
            value = json.loads(item.config_value)
            if isinstance(value, dict):
                return value
        except (TypeError, ValueError):
            pass
    return {}


@dataclass(frozen=True)
class ReplyCheck:
    name: str
    label: str
    default: bool

    @property
    def key(self):
        return f"chat_{self.name}_enabled"

    def state(self, item):
        enabled = proof_value(item).get("enabled")
        return {"enabled": enabled if type(enabled) is bool else self.default,
                "version": item.version if item else 0}


REPLY_CHECKS = {
    "fact-check": ReplyCheck("fact_check", "普通聊天事实校验", False),
    "voice-consistency": ReplyCheck("voice_consistency", "语音加工一致性校验", False),
}


async def change_reply_check(db, admin, check, body):
    if (not isinstance(body, dict) or set(body) != {"version", "enabled"}
            or type(body["version"]) is not int or type(body["enabled"]) is not bool):
        raise Invalid(check.name, f"请提交有效版本和{check.label}开关")
    # 与普通聊天配置共用编辑锁，串行化首次创建。此开关不改变语音草稿或发布版本。
    from backend.services.step5_reply_config import lock_edits
    await lock_edits(db)
    before = check.state(await internal(db, check.key, lock=True))
    if before["version"] != body["version"]:
        conflict()
    if before["enabled"] == body["enabled"]:
        return before
    await record(db, check.key, {"enabled": body["enabled"]}, admin.username)
    after = {"enabled": body["enabled"], "version": before["version"] + 1}
    note = ("开启" if after["enabled"] else "关闭") + check.label
    await log_operation(db, admin, "chat_voice", check.name, note,
                        before_value=encode(before), after_value=encode(after))
    return after


async def record(db, key, data, operator):
    obj = await internal(db, key, True)
    if not obj:
        obj = AdminConfig(config_key=key, version=0, is_draft=False)
        db.add(obj)
    if key.startswith("chat_voice_proof_"):
        from backend.services.chat_voice_acceptance import continuous_pass
        data = dict(data, passed_since=continuous_pass(obj,data))
    obj.config_value, obj.is_active, obj.updated_by = encode(data), True, operator
    obj.version += 1
    await db.flush()


async def evidence_set(db, pub, lock=False):
    """一次取齐两项服务及各端证据。发布时锁定并绑定证据版本。"""
    from backend.services.chat_voice_acceptance import accepted, binding, device_key, prompt_revision, reviewed_styles
    a, b = service_key(pub, "recording"), service_key(pub, "reply")
    devices = {t:device_key(pub.config.environment,t) for t in TERMINALS}
    keys = [key for key in (a, b, *devices.values()) if key]
    production = pub.config.environment == "production"
    if production and pub.version >= 2:
        keys.append(manual.KEY)
    stmt = select(AdminConfig).where(AdminConfig.config_key.in_(keys), AdminConfig.is_draft.is_(False))
    rows = (await db.scalars(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)).all()
    data = {r.config_key:r for r in rows}
    if len(data) != len(rows):
        conflict()
    asr, tts = proof_value(data.get(a)), proof_value(data.get(b))
    styles = tts.get("styles")
    verified = frozenset(k for k,v in styles.items() if v is True) if isinstance(styles,dict) else frozenset()
    prompt = await prompt_revision(db,lock) if tts.get("standard") is True else None
    results, pins = {}, {}
    for terminal, key in devices.items():
        device = proof_value(data.get(key))
        scope = pub.config.terminals.get(terminal,TerminalScope())
        rec_key = binding(terminal, "recording", data.get(a), None)
        out_key = binding(terminal, "reply", data.get(b), prompt)
        recording = accepted(device, "recording", rec_key, scope.recording)
        reply = accepted(device, "reply", out_key, scope.reply)
        if production:
            for side, identity in (("recording", rec_key), ("reply", out_key)):
                pins[f"terminals.{terminal}.{side}"] = manual.pin(identity, device.get(side), getattr(scope, side))
        # 未验收的端仍可展示服务试音结果，运行时还须该端通过并逐项核对。
        eligible = reviewed_styles(device["reply"], tts, verified) if reply else verified
        results[terminal] = Verification(
            pub.config.environment, terminal, recording, reply, recording,
            pub.asr if asr.get("passed") is True else None,
            pub.tts if tts.get("standard") is True else None,
            pub.voice if tts.get("standard") is True else None,
            STANDARD, EXPRESSIVE, MAPPING_VERSION, eligible if tts.get("standard") is True else frozenset(),
        )
    versions = {name:[k, data[k].version if k in data else 0]
                for name,k in {"recording":a,"reply":b,**devices}.items()}
    if production:
        versions["manual_bindings"] = pins
        manual.apply(pub, results, pins, proof_value(data.get(manual.KEY)))
    return results, versions


async def verification(db, pub, terminal):
    """服务实测和分端验收分开保存。分端证据由 STEP-047 录入，管理表单无写入入口。"""
    if terminal not in TERMINALS:
        return Verification(pub.config.environment,terminal)
    return (await evidence_set(db, pub))[0][terminal]


def missing_requirements(pub, v, side):
    issues = []
    if side == "recording":
        if not v.input_passed:
            issues.append("采集及本人回放、网关和账号范围的验收记录")
        if not v.private_recording:
            issues.append("私有存储验收记录")
        if not pub.asr or v.asr != pub.asr:
            issues.append("识别授权及实测")
    else:
        if not v.output_passed:
            issues.append("播放与恢复、模型评审和账号范围的验收记录")
        if (not pub.voice or v.voice != pub.voice or not pub.tts
                or v.tts != pub.tts or v.standard_model != STANDARD):
            issues.append("合成授权及同音色基线")
    return issues


@dataclass
class State:
    live: Published
    draft: ChatVoiceConfig
    revision: int
    history: dict
    draft_row: AdminConfig | None
    checked: dict

    @property
    def candidate(self):
        return Published(self.live.version, self.draft, self.live.voice)


async def state(db, lock=False):
    # 首次保存也须串行。用锁定读取得通话源，避免沿用身份校验时的事务快照。
    voice = await read_published_voice(db, lock=lock)
    stmt = select(AdminConfig).where(AdminConfig.config_key == CONFIG_KEY).order_by(AdminConfig.version)
    rows = (await db.scalars(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)).all()
    active = [r for r in rows if r.is_active and not r.is_draft]
    drafts = [r for r in rows if r.is_draft]
    history = {r.version: r for r in rows if not r.is_draft}
    if (len(active) != int(bool(history)) or len(drafts) > 1 or len(history) + len(drafts) != len(rows)
            or (active and active[0].version != max(history))):
        conflict()
    version = active[0].version if active else 0
    config = parse_config(json.loads(active[0].config_value)) if active else ChatVoiceConfig(environment=environment())
    row = drafts[0] if drafts else None
    if row and row.version != version:
        conflict()
    draft = parse_config(json.loads(row.config_value)) if row else config
    return State(Published(version, config, voice), draft,
                 (row.draft_revision or 0) if row else 0, history, row, await read_proof(db, CHECK, lock))


def check_revision(s, body):
    for key, expected in (("version", s.live.version), ("revision", s.revision)):
        if type(body.get(key)) is not int or body[key] != expected:
            conflict()


def restore(s, body):
    side = body.get("direction")
    target = body.get("target_version")
    if side not in SIDES:
        raise Invalid("direction", "请选择回滚方向")
    if type(target) is not int or not 0 <= target < s.live.version:
        raise Invalid("target_version", "请选择已有历史版本")
    if target and target not in s.history:
        raise Invalid("target_version", "历史版本不存在")
    prev = (parse_config(json.loads(s.history[target].config_value)) if target
            else ChatVoiceConfig(environment=environment()))
    base, old = values(s.live.config), values(prev)
    for t in TERMINALS:
        base["terminals"][t][side] = old["terminals"][t][side]
    for k in (["asr_resource", "asr_ref"] if side == "recording" else ["tts_resource", "tts_ref", "enhancements"]):
        base[k] = old[k]
    return parse_config(base)


async def valid_accounts(db, s, lock=False):
    ids = {}
    for t, scopes in s.draft.terminals.items():
        for side in SIDES:
            scope = getattr(scopes, side)
            old = getattr(s.live.config.terminals.get(t, TerminalScope()), side)
            if scope != old:
                ids.update({i: f"terminals.{t}.{side}.accounts" for i in scope.accounts})
    if ids:
        if max(ids) > 2147483647:
            raise Invalid(ids[max(ids)], "账号超出范围")
        stmt = select(User.id).where(User.id.in_(ids), User.is_banned.is_(False))
        valid = set((await db.scalars(stmt.with_for_update() if lock else stmt)).all())
        for i in ids.keys() - valid:
            raise Invalid(ids[i], f"账号 {i} 不存在或已禁用")


def eligible_styles(config, checks):
    enabled = [t for t,v in config.terminals.items() if v.reply.mode!="off"]
    verified = [v.styles for t,v in checks.items() if v.output_passed and v.voice and v.tts
                and v.expressive_model==EXPRESSIVE and v.mapping_version==MAPPING_VERSION and (not enabled or t in enabled)]
    if enabled and len(verified)!=len(enabled):
        return frozenset()
    return frozenset().union(*verified) if not enabled else frozenset.intersection(*verified)


async def inspect_draft(db, s, lock=False, evidence=None):
    old, new = values(s.live.config), values(s.draft)
    pub = s.candidate
    diff, missing, dependencies = {}, [], {}
    for key in ("asr_resource", "tts_resource", "asr_ref", "tts_ref", "enhancements"):
        if old[key] != new[key]:
            diff[key] = [old[key], new[key]]
    checks, versions = evidence or await evidence_set(db, pub, lock)
    for t in TERMINALS:
        v = checks[t]
        for side in SIDES:
            before, after = (d["terminals"][t][side] for d in (old, new))
            path = f"terminals.{t}.{side}"
            changed_ref = ("asr_ref" if side == "recording" else "tts_ref") in diff
            if before != after or (changed_ref and after["mode"] != "off"):
                diff[path] = [before, after]
            if after["mode"] == "off" or path not in diff:
                continue
            dependencies[side], dependencies[t] = versions[side], versions[t]
            issues = missing_requirements(pub, v, side)
            if issues:
                missing.append(path + " 缺少" + "、".join(issues))
    for side, ref in zip(SIDES, ("asr_ref", "tts_ref")):
        if ref in diff:
            dependencies[side] = versions[side]
            if not get_chat_voice_credentials(new[ref]):
                missing.append(ref + " 未配置")
    if s.draft.enhancements and (not s.draft.enhancements.issubset(s.live.config.enhancements)
            or "tts_ref" in diff or any(k.endswith(".reply") and pair[1]["mode"]!="off" for k,pair in diff.items())):
        dependencies["reply"] = versions["reply"]
        dependencies.update({t:versions[t] for t in TERMINALS})
        allowed = eligible_styles(s.draft, checks)
        for style in sorted(s.draft.enhancements):
            if style not in allowed:
                missing.append("enhancements." + style + " 未通过同音色、语气或分端验证")
    stamp = digest([pub.version, s.revision, new, dependencies])
    return diff, missing, stamp


async def panel(db, writer, *, super_admin=False):
    s = await state(db)
    c, voice = s.live.config, s.live.voice
    switch = await db.scalar(select(AdminConfig.config_value).where(
        AdminConfig.config_key == STEP5_5_SWITCH_CONFIG_KEY, AdminConfig.is_active.is_(True),
        AdminConfig.is_draft.is_(False)))
    try:
        switch = json.loads(switch) if switch else False
    except ValueError:
        pass
    current = values(c)
    if not writer:
        for scopes in current["terminals"].values():
            for item in scopes.values():
                item.pop("accounts")
        for key in ("asr_ref", "tts_ref"):
            current.pop(key)
    checks, _ = await evidence_set(db, s.live)
    readiness = {t:{side:missing_requirements(s.live,v,side) for side in SIDES} for t,v in checks.items()}
    evidence = checks[TERMINALS[0]]
    info = dict(version=s.live.version, current=current, writer=writer, readiness=readiness,
                voice=dict(version=voice.config_version, voice_version=voice.voice_version,
                           speech_rate=voice.speech_rate, loudness_rate=voice.loudness_rate,
                           expressive=voice.expressive) if voice else None,
                polish=_is_switch_on(switch), window=CLIENT_TIMING["text_admission_reconcile_window_ms"] / 1000,
                status=dict(asr=bool(s.live.asr), tts=bool(s.live.tts), recognized=bool(evidence.asr),
                            compared=bool(evidence.voice and evidence.tts), styles=sorted(eligible_styles(c, checks))))
    for check in REPLY_CHECKS.values():
        info[check.name] = check.state(await internal(db, check.key))
    trial = runtime_view(s.live).preview_scope
    if trial:
        info["local_preview"] = {"all": True} if trial.mode == "all" else {
            "account": trial.accounts[0] if writer else None}
    window = acceptance_window(s.live, evidence)
    if window:
        info["acceptance_window"] = dict(account=window.account if writer else None,
                                         terminals=ACCEPTANCE_TERMINALS, expires_at=window.expires_at)
    active = [f"{t}-{side}" for t, v in checks.items() for side in SIDES if getattr(v, "manual_" + side)]
    if active:
        info["manual_active"] = active
    if writer:
        draft_evidence = await evidence_set(db, s.candidate)
        diff, missing, stamp = await inspect_draft(db, s, evidence=draft_evidence)
        candidate, _ = draft_evidence
        if super_admin:
            plan = manual.plan(s, diff, missing, draft_evidence, stamp)
            if plan:
                info["manual_paths"] = sorted(plan.bindings)
                if plan.signature == s.checked.get("manual"):
                    info["manual_available"] = True
            if s.checked.get("rollback") == [s.live.version, s.revision]:
                info["restored_draft"] = True
        info.update(revision=s.revision, draft=values(s.draft), missing=missing, diff=diff,
                    eligible_styles=sorted(eligible_styles(s.draft, candidate)),
                    tested=bool(s.revision and not missing and s.checked.get("stamp") == stamp),
                    history=[0] + sorted(k for k in s.history if k < s.live.version) if s.live.version else [],
                    credentials={k: bool(get_chat_voice_credentials(k)) for k in ("chat_asr","chat_tts","doubao_s2s")})
    return info


async def change(db, admin, action, body):
    if action in REPLY_CHECKS:
        return await change_reply_check(db, admin, REPLY_CHECKS[action], body)
    extras = {"draft": {"config"}, "rollback": {"direction", "target_version"},
              "test": set(), "publish": {"confirm"}, "manual-publish": {"confirm"}}
    if action not in extras or not isinstance(body, dict):
        raise Invalid("action", "无效操作")
    unknown = body.keys() - {"version", "revision", "reason"} - extras[action]
    if unknown:
        raise Invalid(sorted(unknown)[0], "不允许提交此字段")
    if body.get("reason") not in REASONS:
        raise Invalid("reason", "请选择操作事由")
    s = await state(db, lock=True)
    check_revision(s, body)
    note = f"V{s.live.version} R{s.revision} {body['reason']}"
    if action in ("draft", "rollback"):
        s.draft = restore(s, body) if action == "rollback" else parse_config(body.get("config"))
        await valid_accounts(db, s)
        s.revision += 1
        row = s.draft_row or AdminConfig(config_key=CONFIG_KEY, is_draft=True, is_active=False,
                                        version=s.live.version)
        row.draft_revision, row.config_value, row.updated_by = s.revision, encode(values(s.draft)), admin.username
        db.add(row)
        note += f" → R{s.revision}"
        if action == "rollback":
            note += f" 取 V{body['target_version']} {body['direction']}"
            await record(db, CHECK, {"rollback": [s.live.version, s.revision]}, admin.username)
    elif not s.draft_row:
        raise Invalid("revision", "请先保存草稿")
    else:
        await valid_accounts(db, s, lock=True)
    evidence = await evidence_set(db, s.candidate, lock=True)
    diff, missing, stamp = await inspect_draft(db, s, lock=True, evidence=evidence)
    plan = None
    if (action in ("test", "manual-publish") and admin.role == "super_admin"
            and admin.is_active is True and not getattr(admin, "is_locked", False)
            and body["reason"] == "范围调整"):
        plan = manual.plan(s, diff, missing, evidence, stamp)
    if action == "test":
        checked = {"stamp": None if missing else stamp}
        if s.checked.get("rollback") == [s.live.version, s.revision]:
            checked["rollback"] = [s.live.version, s.revision]
        if plan:
            checked["manual"] = plan.signature
        await record(db, CHECK, checked, admin.username)
    if action in ("publish", "manual-publish"):
        if action == "manual-publish":
            confirm = f"RELEASE V{s.live.version+1}"
            if body.get("confirm") != confirm:
                raise Invalid("confirm", f"请输入 {confirm}", ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID)
            if not plan or plan.signature != s.checked.get("manual"):
                raise Invalid("revision", "本次人工放行条件不符，请重新核对", ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED)
            note += f" 人工放行 {len(plan.bindings)} 项，分端验收未完成"
        elif body.get("confirm") != "CONFIRM":
            raise Invalid("confirm", "请输入 CONFIRM", ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID)
        elif missing or s.checked.get("stamp") != stamp:
            raise Invalid("revision", "草稿或依赖未通过同版验证", ADMIN_ERR_CONFIG_PUBLISH_TEST_NOT_PASSED)
        await manual.publish(db, s, admin.username, diff, plan)
        if s.live.version:
            s.history[s.live.version].is_active = False
        row = s.draft_row
        row.is_active, row.is_draft = True, False
        row.updated_by, row.version = admin.username, s.live.version + 1
        note += f" → V{row.version}"
    note += " 未通过" if action == "test" and missing else " 已执行"
    await log_operation(db, admin, "chat_voice", action, note,
                        after_value=encode({"fields": sorted(diff), "missing": missing,
                            "manual_paths": sorted(plan.bindings) if action == "manual-publish" else [], "scope": {
                            k: [v["mode"] + "/" + str(len(v["accounts"])) for v in pair]
                            for k, pair in diff.items() if k.startswith("terminals.")}}))
    result = {"missing": missing, "diff": diff, "revision": s.revision, "passed": not missing}
    if action == "manual-publish":
        result["manual_published"] = True
    return result
