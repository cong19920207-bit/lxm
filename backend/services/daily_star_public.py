"""公共星语候选。模型只接触公共变量，写回时重新核对日期与对象状态。"""

import json
import re
from datetime import date, timezone
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.models.daily_star import StarPublicDay, StarPublicVersion, StarTask
from backend.services import daily_star_llm as llm
from backend.services import daily_star_rules as rules
from backend.services import daily_star_runtime as rt
from backend.services import daily_star_sky as sky
from backend.services.daily_star_prompt import render

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
PublicText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
PALETTE = {
    "雾霾蓝": "#93A6C1",
    "海蓝": "#467DA5",
    "薄荷绿": "#A4D8BF",
    "杏色": "#F5D5AB",
    "丁香紫": "#B6A1CC",
    "珊瑚粉": "#ECA39B",
    "米白": "#F5F0E5",
    "深灰": "#54565A",
}
BODY_NAMES = dict(zip((b.name for b in sky.BODIES), ("太阳", "月亮", "水星", "金星", "火星", "木星", "土星")))
ANGLE_NAMES = {0: "合相", 60: "六合", 90: "刑相", 120: "拱相", 180: "对冲"}
_SKY_CLAIM = re.compile(
    r"合相|六合|六分相|刑相|四分相|拱相|三分相|对冲|对分相|逆行|顺行|"
    r"(?:太阳|月亮|水星|金星|火星|木星|土星|天王星|海王星|冥王星)(?:落在|位于|进入)|"
    r"新月|娥眉月|上弦月|盈凸月|满月|亏凸月|下弦月|残月"
)
_PRIVATE_OR_SCORE = re.compile(
    r"你(?:上次|昨天|曾经).{0,8}(?:告诉我|和我聊)|你的(?:聊天记录|心愿正文)|"
    r"(?:运势|幸运|事业|财富|感情).{0,4}\d{1,3}分|(?:运势|星座)排名"
)


class PublicCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    date: str
    sign: str
    keyword: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12)]
    theme: Short
    overview: PublicText
    career: PublicText
    wealth: PublicText
    relationship: PublicText
    life: PublicText
    color_name: Short
    color_hex: str
    number: int = Field(ge=0, le=9)
    item: Short
    do: list[Short] = Field(min_length=1, max_length=2)
    avoid: list[Short] = Field(min_length=1, max_length=2)
    greeting: PublicText


def validate_public(raw, day, sign, snapshot):
    copy = PublicCopy.model_validate(raw)
    if (
        copy.date != day.isoformat()
        or copy.sign != sign
        or PALETTE.get(copy.color_name) != copy.color_hex.upper()
    ):
        raise ValueError("日期、星座或幸运色无效")
    if re.search(r"[、,，;；\s]", copy.keyword):
        raise ValueError("需要一个关键词")
    result = copy.model_dump()
    result["color_hex"] = copy.color_hex.upper()
    text = json.dumps(result, ensure_ascii=False)
    if _PRIVATE_OR_SCORE.search(text):
        raise ValueError("公共文案边界不符")
    for aspect in snapshot.aspects or ():
        left, right = BODY_NAMES[aspect["left"]], BODY_NAMES[aspect["right"]]
        name = ANGLE_NAMES[aspect["angle"]]
        for a, b in ((left, right), (right, left)):
            text = text.replace(a + "与" + b + name, "")
    text = text.replace(snapshot.moon_phase, "") if snapshot.moon_phase else text
    if _SKY_CLAIM.search(text):
        raise ValueError("含未经核对的天象描述")
    return result


async def lock_day(db, day, sign):
    key = (day, sign)
    row = await db.get(StarPublicDay, key, with_for_update=True, populate_existing=True)
    if row is not None:
        return row
    try:
        async with db.begin_nested():
            row = StarPublicDay(
                business_date=day, sign=sign, revision=0, blocked=False, withdrawn=False, auto_replaced=False
            )
            db.add(row)
            await db.flush()
    except IntegrityError:
        row = await db.get(StarPublicDay, key, with_for_update=True, populate_existing=True)
        if row is None:
            raise
    return row


def public_messages(day, sign, snapshot, hit, persona, prompt):
    variables = {
        "date": day.isoformat(),
        "sign": sign,
        "sky": {
            "positions": snapshot.positions,
            "aspects": snapshot.aspects,
            "moon_phase": snapshot.moon_phase,
        },
        "rules": hit,
        "colors": PALETTE,
        "fields": list(PublicCopy.model_fields),
    }
    instructions = (
        "输出一个 JSON 对象。仅使用给定公共资料。天象由程序展示，不推测用户经历或吉凶。"
        "给 1 个关键词、1 句主题，综合建议 60～120 字，四类分项各 20～50 字，寄语 20～60 字。"
        "颜色名和 HEX 从给定配对选择，幸运数字 0～9，宜与忌各 1～2 项。"
    )
    resolved = render(prompt, {**variables, "persona": persona, "constraints": instructions})
    return [
        {"role": "system", "content": "\n".join((instructions, persona, resolved))},
        {"role": "user", "content": json.dumps(variables, ensure_ascii=False)},
    ]


def model_spec(settings, schedule):
    if not isinstance(settings, dict):
        return None
    try:
        return llm.ModelSpec(
            model=settings.get("model"),
            prompt_version=settings.get("prompt_version"),
            max_tokens=settings.get("max_tokens"),
            thinking=settings.get("thinking", "default"),
            timeout_seconds=schedule.timeout_seconds,
            extra_retries=settings.get("extra_retries", schedule.extra_retries),
        )
    except ValidationError:
        return None


async def public_persona(cache, db):
    try:
        cached = await cache.get("active_config:persona")
    except Exception:
        cached = None
    value = cached or await rt.active_setting("persona", db)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, dict):
        fields = ("background", "personality", "emotion_preference", "language_style", "behavior_pattern")
        value = "\n".join(
            value[k].strip() for k in fields if isinstance(value.get(k), str) and value[k].strip()
        )
    if isinstance(value, str) and value.strip():
        return value
    from backend.services.prompt_builder import DEFAULT_PERSONA

    return DEFAULT_PERSONA


async def store_candidate(db, task, content, kind, clock):
    refs = task.versions["references"]
    switches = await rt.read_switches(db, lock=True)
    row = await lock_day(db, task.business_date, task.sign)
    try:
        rt.check_job(
            switches,
            "public.generate",
            task.business_date,
            switch_revision=refs["switch_revision"],
            versions_match=row.revision == refs["day_revision"],
            blocked=row.blocked,
            withdrawn=row.withdrawn,
            clock=clock,
        )
    except rt.StarGateError:
        return False
    if "candidate" in task.versions:
        return True
    latest = await db.scalar(
        select(func.max(StarPublicVersion.version)).where(
            StarPublicVersion.business_date == task.business_date, StarPublicVersion.sign == task.sign
        )
    )
    number = (latest or 0) + 1
    model = task.versions.get("model") or {}
    db.add(
        StarPublicVersion(
            business_date=task.business_date,
            sign=task.sign,
            version=number,
            kind=kind,
            state="validated",
            content=content,
            snapshot_id=refs.get("snapshot_id"),
            rule_version=refs.get("rule_version"),
            model_version=model.get("model"),
            prompt_version=model.get("prompt_version"),
        )
    )
    task.versions = {**task.versions, "candidate": number, "candidate_kind": kind}
    if kind == "formal":
        suggested = {
            "overview": (60, 120),
            "career": (20, 50),
            "wealth": (20, 50),
            "relationship": (20, 50),
            "life": (20, 50),
            "greeting": (20, 60),
        }
        task.versions = {
            **task.versions,
            "length_advisories": [
                field for field, (low, high) in suggested.items() if not low <= len(content[field]) <= high
            ],
        }
    await db.flush()
    return True


async def generate_one(
    sessions,
    day: date,
    sign: str,
    *,
    clock=rt.utc_now,
    request_key="scheduled",
    send=llm.request_once,
    cache=None,
    automatic=True,
    expected=None,
):
    if sign not in sky.SIGNS:
        raise ValueError("无效星座")
    cache = cache if cache is not None else await llm.get_redis()
    async with sessions.begin() as db:
        switches = await rt.read_switches(db, lock=True)
        if not switches.enabled or not switches.zodiac:
            return {"state": "skipped"}
        row = await lock_day(db, day, sign)
        if expected is not None and expected != (switches.revision, row.revision):
            return {"state": "stale"}
        try:
            rt.check_job(
                switches,
                "public.generate",
                day,
                switch_revision=switches.revision,
                versions_match=True,
                blocked=row.blocked,
                withdrawn=row.withdrawn,
                clock=clock,
            )
        except rt.StarGateError:
            return {"state": "skipped"}
        snapshot = await sky.snapshot_for_day(db, day)
        settings = await rt.model_settings("public", db)
        spec = model_spec(settings, await rt.read_schedule(db))
        key = f"public:{day}:{sign}:{request_key}"
        started = await db.scalar(select(StarTask).where(StarTask.task_key == key))
        previous_rules = started.versions.get("references", {}).get("rule_version") if started else None
        hit = rules.match(snapshot, sign, previous_rules) if snapshot.status == "ready" else None
        refs = {
            "snapshot_id": snapshot.id,
            "rule_version": hit["version"] if hit else None,
            "match": hit,
            "switch_revision": switches.revision,
            "day_revision": row.revision,
        }
        task = await llm.ensure_task(db, key, day, "public", spec, sign=sign, references=refs)
        if not automatic and task.versions.get("automatic") is not False:
            task.versions = {**task.versions, "automatic": False}
        tid = task.id
        if "candidate" in task.versions:
            return {"state": "candidate", "task_id": tid, "version": task.versions["candidate"]}
        if task.versions["references"] != refs:
            return {"state": "stale", "task_id": tid}
        if "prompt" not in task.versions:
            if task.versions["model"] != (spec.model_dump() if spec else None):
                return {"state": "stale", "task_id": tid}
            task.versions = {**task.versions, "prompt": str((settings or {}).get("prompt", ""))}
        spec = llm.ModelSpec.model_validate(task.versions["model"]) if task.versions["model"] else None
        messages = None
        if hit and spec:
            persona = await public_persona(cache, db)
            messages = public_messages(day, sign, snapshot, hit, persona, task.versions["prompt"])
        else:
            task.status = "failed"
            task.error_code = "calculation" if not hit else "configuration"
            task.finished_at = clock().astimezone(timezone.utc).replace(tzinfo=None)
        # 脱离当前会话后只访问已读取的公共快照字段。
        db.expunge(snapshot)
    if messages:

        async def preflight(db):
            switches = await rt.read_switches(db, lock=True)
            current = await db.get(StarPublicDay, (day, sign), with_for_update=True)
            if current is None:
                return False
            try:
                rt.check_job(
                    switches,
                    "public.retry",
                    day,
                    switch_revision=refs["switch_revision"],
                    versions_match=current.revision == refs["day_revision"],
                    blocked=current.blocked,
                    withdrawn=current.withdrawn,
                    clock=clock,
                )
            except rt.StarGateError:
                return False
            return True

        async def accept(db, task, payload):
            return await store_candidate(db, task, payload, "formal", clock)

        try:
            status = await llm.run_task(
                sessions,
                tid,
                messages,
                lambda raw: validate_public(raw, day, sign, snapshot),
                accept,
                send=send,
                cache=cache,
                preflight=preflight,
            )
        except llm.ProviderUnavailable:
            status = "failed"
            async with sessions.begin() as db:
                task = await db.get(StarTask, tid, with_for_update=True)
                if task.status == "pending":
                    task.status, task.error_code = "failed", "configuration"
        if status in {"running", "stale"}:
            return {"state": status, "task_id": tid}
    async with sessions.begin() as db:
        task = await db.get(StarTask, tid, with_for_update=True)
        if "candidate" not in task.versions:
            template = await rt.reviewed_template("fallback", db)
            if not template:
                return {"state": "empty", "task_id": tid}
            if "content" in template and snapshot.status == "ready":
                try:
                    fallback = validate_public(
                        {**template["content"], "date": day.isoformat(), "sign": sign}, day, sign, snapshot
                    )
                except (ValueError, TypeError):
                    return {"state": "empty", "task_id": tid}
            elif isinstance(template.get("text"), str) and template["text"].strip():
                fallback = {"text": template["text"].strip()}
            else:
                return {"state": "empty", "task_id": tid}
            if not await store_candidate(db, task, fallback, "fallback", clock):
                return {"state": "skipped", "task_id": tid}
            task.versions = {**task.versions, "fallback_version": template.get("version")}
        return {
            "state": "candidate",
            "task_id": tid,
            "version": task.versions["candidate"],
            "kind": task.versions["candidate_kind"],
        }
