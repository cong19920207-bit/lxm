"""后台付费测试、盲听与验证记录。仅服务端保存目标映射，评分前不返回模型标识。"""
import asyncio
from backend.services import chat_voice_usage as meter
import base64
from datetime import datetime, timezone
import json
import re
import secrets

from backend.redis_client import get_redis
from backend.services import chat_voice_admin as cfg, chat_voice_samples as samples
from backend.services.chat_voice_capabilities import EXPRESSIVE, MAPPING_VERSION, STANDARD
from backend.utils.admin_auth import log_operation

TTL = 1800
CHOICES = {
    "same": ("yes", "no", "unsure"),
    "tone": ("natural", *samples.DIRECTIONS, "unsure"),
    "quality": ("good", "unclear", "mismatch", "instruction"),
    "preference": ("dislike", "neutral", "like"),
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def exact(body, fields):
    if set(body) != set(fields):
        raise cfg.Invalid("body", "只接受专用测试素材及指定字段")


def check_id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}",value):
        raise cfg.Invalid("id", "测试编号无效")
    return value


def evaluate(keys, votes):
    if (not isinstance(votes,dict) or set(votes) != set(keys)
            or not {"natural","call"}.issubset(keys.values())):
        raise cfg.Invalid("votes","请完成全组盲听")
    answers = {}
    for letter, target in keys.items():
        item = votes[letter]
        if (not isinstance(item, dict) or item.keys() != CHOICES.keys()
                or any(item[k] not in allowed for k, allowed in CHOICES.items())):
            raise cfg.Invalid("votes."+letter, "请填写音色、语气、字句和偏好")
        answers[target] = item
    def clear(name):
        return answers[name]["quality"]=="good" and answers[name]["same"]=="yes"
    def preference(name):
        return CHOICES["preference"].index(answers[name]["preference"])

    baseline = clear("call") and clear("natural") and preference("natural") > 0
    items = {}
    for name, answer in answers.items():
        if name in samples.DIRECTIONS:
            similar = clear("call") and answer["same"]=="yes"
            effective = answer["tone"] == name and answer["quality"]=="good"
            items[name] = dict(same=similar, effective=effective, passed=(
                baseline and similar and effective and preference(name) >= preference("natural")))
    return dict(standard=baseline, results=items)


def cache_key(operator, trial):
    return f"chat_voice:trial:{cfg.environment()}:{operator.id}:{check_id(trial)}"


def trial_key(operator, trial):
    # 请求号由浏览器生成，跨账号、跨环境不得覆盖原试听记录。
    return "chat_voice_trial_" + cfg.digest(cache_key(operator, trial))


async def reserve(admin, trial):
    # 请求号复用时不重复计费。客户端网络超时后用 GET 恢复，禁止自动重发。
    cache = await get_redis()
    if not await cache.set(cache_key(admin, trial), "running", ex=TTL, nx=True):
        raise cfg.Invalid("id","该请求已受理，请恢复最近一次测试")
    return cache


async def current_packet(admin, trial):
    cache = await get_redis()
    raw = await cache.get(cache_key(admin, trial))
    if not raw or raw == "running":
        raise cfg.Invalid("id", "测试未完成或已过期，未重新生成")
    return json.loads(raw)


async def status(db, writer):
    s = await cfg.state(db)
    pub = s.candidate if writer else s.live
    asr = await cfg.read_proof(db, cfg.service_key(pub, "recording"))
    tts = await cfg.read_proof(db, cfg.service_key(pub, "reply"))
    voice = pub.voice
    return dict(
        environment=pub.config.environment, version=pub.version, revision=s.revision if writer else 0,
        asr_resource=pub.config.asr_resource, tts_resource=pub.config.tts_resource,
        asr_configured=bool(pub.asr), tts_configured=bool(pub.tts),
        call_configured=bool(voice and cfg.get_chat_voice_credentials("doubao_s2s")),
        voice_label="林小梦 · 已发布通话音色" if voice else None,
        voice_config=voice.config_version if voice else None,
        voice_version=voice.voice_version if voice else None,
        speech_rate=voice.speech_rate if voice else None, loudness_rate=voice.loudness_rate if voice else None,
        expressive=voice.expressive if voice else None,
        recognition=asr.get("passed") is True, recognized_at=asr.get("at"),
        baseline=tts.get("standard") is True, compared_at=tts.get("at"),
        models=[STANDARD, EXPRESSIVE], mapping=MAPPING_VERSION,
        styles={k:{"passed":tts.get("standard") is True and tts.get("styles",{}).get(k) is True,
                   "at":tts.get("times",{}).get(k)} for k in samples.DIRECTIONS},
        texts=samples.TEXTS if writer else {},
    )


async def start(db, admin, kind, body):
    if kind not in ("recognize","compare"):
        raise cfg.Invalid("kind","未知测试")
    compare = kind=="compare"
    fields = {"id","version","revision","confirm_cost"}
    exact(body,fields | ({"sample","style"} if compare else set()))
    if body["confirm_cost"] is not True:
        raise cfg.Invalid("confirm_cost","真实测试可能计费，请先确认")
    trial = check_id(body["id"])
    s = await cfg.state(db)
    cfg.check_revision(s,body)
    pub = s.candidate
    side = "reply" if compare else "recording"
    key = cfg.service_key(pub,side)
    if not key:
        raise cfg.Invalid(side,"请检查环境、服务凭据和已发布音色")
    if compare:
        sample, style = body["sample"], body["style"]
        if sample not in tuple(samples.TEXTS) or style not in ("all",*samples.DIRECTIONS):
            raise cfg.Invalid("sample","请选择专用短句和固定语气")
        try:
            snapshot = await samples.call_config(db,pub.voice)
        except (TypeError,ValueError,KeyError):
            raise cfg.Invalid("voice", "通话应用或音色不可用") from None
    operator = admin.username
    if compare and await cfg.internal(db, trial_key(admin,trial)):
        raise cfg.Invalid("id","本组已有生成记录，不能重复计费")
    cache = await reserve(admin,trial)
    await log_operation(db,admin,"chat_voice","test_start",f"{kind} {trial} V{pub.version} R{s.revision}")
    # 实测可能跨数十秒，不在网络调用期间持有配置锁或事务。
    await db.commit()
    if not compare:
        started = datetime.utcnow()
        try:
            result = await samples.recognize(pub.asr)
        except (TimeoutError, ValueError, OSError):
            result = dict(outcome="unavailable", passed=False, testing=True, text=None, cues=[])
        await meter.record(db,meter.entry(pub.config.environment,"asr",trial,result,testing=True,at=started))
        await db.commit()
        proof = {k:v for k,v in result.items() if k not in ("text","cues")}
        proof.update(at=now(),sample="admin-demo-v1")
        # 不将测试正文、分句情绪或录音写入业务表和日志。
        await cfg.record(db,key,proof,operator)
        await log_operation(db,admin,"chat_voice","test_asr",trial,after_value=cfg.encode(proof))
        packet = dict(id=trial,kind=kind,result=result)
    else:
        targets = samples.SAMPLES if style=="all" else ("call","natural",style)
        clips, stats = [], []
        for target in targets:
            started = datetime.utcnow()
            try:
                meta, raw = await samples.generate(sample,target,snapshot,pub.voice,pub.tts)

            except Exception:
                # 供应商或解码器错误不可透传，尤其不能携带鉴权头。
                meta,raw = dict(target=target, outcome="unavailable", testing=True),None
            kind = "call" if target=="call" else "tts"
            await meter.record(db,meter.entry(pub.config.environment,kind,trial,meta,testing=True,at=started))
            await db.commit()
            if raw:
                try:
                    wav = await asyncio.to_thread(samples.listening_wav,target,raw)
                    clips.append((target,base64.b64encode(wav).decode("ascii")))
                except Exception:
                    meta = {**meta,"outcome":"undecodable"}
            stats.append(meta)
            if meta["outcome"]!="success" or not clips or clips[-1][0]!=target:
                break
        success = len(clips)==len(targets)
        audit = dict(at=now(),sample=sample,testing=True,environment=pub.config.environment,
                     mapping=MAPPING_VERSION,stats=stats,complete=success)
        await log_operation(db,admin,"chat_voice","test_compare",trial,after_value=cfg.encode(audit))
        if not success:
            # 已确认授权失效不沿用旧结论。超时和未知结果不做成功记录。
            if stats[-1]["outcome"]=="authorization_failed":
                await cfg.record(db,key,dict(standard=False,styles={},at=now()),operator)
            raise cfg.Invalid("sample","本次样音不完整，已停止。部分请求可能已计费，未自动重试。")
        secrets.SystemRandom().shuffle(clips)
        keys = {chr(65+i):target for i,(target,_) in enumerate(clips)}
        packet = dict(id=trial,kind=kind, text=samples.TEXTS[sample],
                      clips={letter:clip[1] for letter,clip in zip(keys,clips)})
        # 评分以服务端记录的模型、环境、顺序和账号为准，不采信客户端回传的目标。
        await cfg.record(db,trial_key(admin,trial),dict(owner=admin.id,key=key,keys=keys,
                         version=pub.version,revision=s.revision,audit=audit),operator)
    await cache.set(cache_key(admin,trial),cfg.encode(packet),ex=TTL)
    return packet


async def review(db, admin, body):
    exact(body, {"id","votes"})
    trial = check_id(body["id"])
    await current_packet(admin,trial)
    state = await cfg.state(db,lock=True)
    record_key = trial_key(admin,trial)
    record = await cfg.read_proof(db,record_key,lock=True)
    if not record or record["owner"] != admin.id or "decision" in record:
        raise cfg.Invalid("id","无可评分的测试，或本组已完成")
    cfg.check_revision(state,record)
    key = cfg.service_key(state.candidate, "reply")
    if not key or key != record["key"]:
        raise cfg.Invalid("voice","依赖版本已变更，旧试听不可用于新版本")
    result = evaluate(record["keys"],body["votes"])
    proof = await cfg.read_proof(db,key,lock=True)
    if not result["standard"]:
        proof["styles"] = {}
    proof.update(standard=result["standard"], at=now(), mapping=MAPPING_VERSION, trial=trial)
    for name,item in result["results"].items():
        proof.setdefault("styles",{})[name] = item["passed"]
        proof.setdefault("times",{})[name] = proof["at"]
    await cfg.record(db,key,proof,admin.username)
    record.update(votes=body["votes"], decision=result, reviewed_at=proof["at"])
    await cfg.record(db,record_key,record,admin.username)
    await log_operation(db,admin,"chat_voice","test_review",trial,after_value=cfg.encode(result))
    return public_review(record)


def public_review(record):
    return dict(decision=record["decision"],keys=record["keys"],stats=record["audit"]["stats"],
                at=record["reviewed_at"])


async def replay(db, admin, trial):
    packet = await current_packet(admin,trial)
    record = await cfg.read_proof(db,trial_key(admin,trial))
    if record.get("owner")==admin.id and "decision" in record:
        packet["review"] = public_review(record)
    return packet
