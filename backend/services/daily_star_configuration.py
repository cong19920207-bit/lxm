"""星语配置的不可变草稿、生效历史和实际运行配置。"""

import json
import re
from datetime import timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from backend.models.admin_config import AdminConfig
from backend.models.daily_star import StarConfigVersion as Version
from backend.models.daily_star import StarOperation, StarTrial
from backend.services import daily_star_admin as sec
from backend.services import daily_star_admin_work as work
from backend.services import daily_star_llm as llm
from backend.services import daily_star_prompt as prompts
from backend.services import daily_star_runtime as rt
from backend.services.daily_star_schedule import next_run

KEYS = {
    "switches": rt.SWITCH_KEY,
    "schedule": rt.SCHEDULE_KEY,
    "model-public": "daily_star_model_public",
    "model-personal": "daily_star_model_personal",
    "template-fallback": "daily_star_fallback",
    "template-blessing": "daily_star_blessing",
}
MODEL_FIELDS = {"model", "prompt", "max_tokens", "thinking", "extra_retries"}
CN_TEMPLATES = json.loads(
    (Path(__file__).parents[1] / "constants" / "daily_star_templates_zh_cn_v1.json").read_text()
)
FIXED = {
    "日界": "北京时间 00:00",
    "天象参考": "12:00",
    "天体": 7,
    "星座": 12,
    "公开历史天数": 30,
    "大阿卡纳": 22,
    "逆位概率": "50%",
    "资格时限": "48 小时",
    "可参考话题": "7 天",
}


def bad(field, message):
    raise HTTPException(422, {"field": field, "message": message})


def defaults(path):
    if path == "switches":
        return rt.Switches().public_scope()
    if path == "schedule":
        return rt.Schedule().model_dump()
    return {}


def project(path, value):
    if path.startswith("template-"):
        return {k: v for k, v in value.items() if k in {"text", "content"}}
    if path.startswith("model-"):
        return {k: v for k, v in value.items() if k in MODEL_FIELDS}
    fields = set(defaults(path))
    return {k: v for k, v in value.items() if k in fields}


def check(path, value):
    try:
        if path.startswith("model-"):
            if set(value) != MODEL_FIELDS:
                bad("fields", "仅允许当前路径的模型、提示词、Token、思考模式与重试设置")
            text = value.get("prompt")
            if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                bad("prompt", "提示词需为 1 至 4000 字")
            if re.search(r"sk-[a-zA-Z0-9_-]{12,}|Bearer\s+[\w.-]{10,}", text):
                bad("prompt", "提示词含凭据格式")
            if prompts.placeholders(text) - prompts.VARIABLES[path[6:]]:
                bad("prompt", "包含此路径未允许的变量")
            llm.ModelSpec.model_validate(
                {**{k: v for k, v in value.items() if k != "prompt"}, "prompt_version": "draft"}
            )
            return dict(value)
        if path == "switches":
            if set(value) != set(rt.Switches().public_scope()):
                bad("switches", "需要四项布尔开关值")
            return rt.Switches.model_validate(value).public_scope()
        if path == "schedule":
            return rt.Schedule.model_validate(value).model_dump()
    except ValidationError as exc:
        bad(str(exc.errors()[0]["loc"][0]), "配置字段或范围无效")
    raise HTTPException(404)


def impact(path, value, clock):
    if path == "schedule":
        run = next_run(rt.Schedule.model_validate(value), clock)
        return {"next_run": run.isoformat(), "target_day": str(run.date() + timedelta(days=1))}
    if path == "switches":
        return {
            "open": {k: bool(value["enabled"] and value[k]) for k in ("zodiac", "tarot", "wish")},
            "retained": ["本人清理", "日终清除", "授权后台处置"]
            + (["心愿查看与按条删除"] if value["enabled"] and not value["wish"] else [])
            + (["已抽牌历史"] if value["enabled"] and not value["tarot"] else []),
        }
    if path.startswith("template-"):
        return {
            "preview": value.get("content") or {"text": value.get("text", "")},
            "purpose": "今日生活灵感" if path.endswith("fallback") else "投递后的固定祝福",
        }
    return {}


def authorization(role, path, verb, old, new):
    if path == "switches":
        sec.check_switch_changes(role, old, new)
        if new.get("enabled") != old.get("enabled"):
            return "switch.open" if new["enabled"] else "switch.close"
        if sec.allowed(role, "switch.sub"):
            return "switch.sub"
        if role == "tech_ops" and new == old:
            return "switch.close"
        raise HTTPException(403)
    if path == "schedule":
        action = "schedule.publish" if verb == "publish" else "schedule.edit"
    elif path.startswith("model-"):
        action = "model.publish" if verb == "publish" else "model.edit"
    elif path.startswith("template-"):
        action = "template.publish" if verb == "publish" else "template.edit"
    else:
        raise HTTPException(404)
    if not sec.allowed(role, action):
        raise HTTPException(403)
    return action


async def current(db, path, lock=False):
    if path not in KEYS:
        raise HTTPException(404)
    query = (
        select(AdminConfig)
        .where(
            AdminConfig.config_key == KEYS[path],
            AdminConfig.is_active.is_(True),
            AdminConfig.is_draft.is_(False),
        )
        .order_by(AdminConfig.version.desc())
        .limit(1)
    )
    row = await db.scalar(query.with_for_update() if lock else query)
    raw = await rt.active_setting(KEYS[path], db) or {}
    return row, project(path, raw) if raw else defaults(path)


async def read(db, path, clock):
    row, live = await current(db, path)
    history = list(
        await db.scalars(select(Version).where(Version.path == path).order_by(Version.version.desc()))
    )
    active = row.version if row else 0
    latest = history[0] if history else None
    revision = max(active, latest.version if latest else 0)
    draft = latest if latest and latest.state in {"draft", "reviewed"} else None
    value = draft.value["content"] if draft else live
    trials = (
        list(
            await db.scalars(
                select(StarTrial)
                .where(StarTrial.path == path, StarTrial.draft_version == draft.version)
                .order_by(StarTrial.created_at.desc())
                .limit(10)
            )
        )
        if draft and path.startswith("model-")
        else []
    )
    return {
        "path": path,
        "active_version": active,
        "revision": revision,
        "current": live,
        "draft": value if draft else None,
        "draft_version": draft.version if draft else None,
        "draft_state": draft.state if draft else None,
        "changed": {k: {"old": live.get(k), "new": v} for k, v in value.items() if live.get(k) != v},
        "updated_by": row.updated_by if row else None,
        "effective_at": row.updated_at if row else None,
        "impact": impact(path, value, clock),
        "fixed": FIXED,
        "suggested": CN_TEMPLATES.get(path) if path.startswith("template-") else None,
        "variables": sorted(prompts.VARIABLES.get(path[6:], ())) if path.startswith("model-") else [],
        "trials": [
            {
                "id": t.id,
                "passed": t.passed,
                "sample_type": t.sample_type,
                "error_code": t.error_code,
                "elapsed_ms": t.elapsed_ms,
                "input_tokens": t.input_tokens,
                "output_tokens": t.output_tokens,
            }
            for t in trials
        ],
        "history": [
            {
                "version": v.version,
                "state": v.state,
                "operator": v.updated_by,
                "effective_at": v.effective_at,
                "source": v.value.get("source"),
                "value": v.value["content"],
                "operation_id": v.operation_id,
            }
            for v in history
        ],
    }


async def release_extra(db, path, draft, body, cache):
    if path.startswith("template-") and draft.state != "reviewed":
        bad("review", "请先审核当前版本的模板")
    if path.startswith("model-"):
        sample = "public" if path == "model-public" else "fictional"
        trial = await db.scalar(
            select(StarTrial.id)
            .where(
                StarTrial.path == path,
                StarTrial.draft_version == draft.version,
                StarTrial.sample_type == sample,
                StarTrial.passed.is_(True),
            )
            .limit(1)
        )
        if not trial:
            bad("trial", "当前路径、草稿版本缺少通过的服务端试跑")
        if body.confirmation != "CONFIRM":
            bad("confirmation", "须精确输入 CONFIRM")
        return {
            "observation": {
                "path": path[6:],
                "prompt_version": f"{path}.v{draft.version}",
                "trial_id": trial,
                "url": f"/admin/pages/daily-star.html?section=runs&path={path[6:]}&prompt_version={path}.v{draft.version}",
            }
        }
    return {}


async def normalize(path, value, cache, db):
    if path.startswith("template-"):
        permitted = {"text"} if path.endswith("blessing") else {"text", "content"}
        if set(value) - permitted or not value:
            bad("fields", "模板用途或内容字段无效")
        text = value.get("text", "")
        if not isinstance(text, str) or len(text) > 480 or (not text.strip() and not value.get("content")):
            bad("text", "请输入非空固定文案")
        if value.get("content") is not None:
            from backend.services.daily_star_public import PublicCopy

            fields = value["content"]
            if not isinstance(fields, dict) or "date" in fields or "sign" in fields:
                bad("content", "备用模板不得绑定日期或星座")
            try:
                PublicCopy.model_validate({**fields, "date": "2000-01-01", "sign": "aries"})
            except ValidationError:
                bad("content", "请填写完整公共字段，或只保留短文案")
        verdict = await llm.safety_verdict(value, cache, db)
        if verdict != "passed":
            bad("safety", "未通过内容检测" if verdict == "blocked" else "内容检测暂不可用")
        return {**value, **({"text": text.strip()} if "text" in value else {})}
    return check(path, value)


async def change(db, actor, path, verb, body, clock, cache):
    if verb not in {"save", "publish", "restore", "review"} or path not in KEYS:
        raise HTTPException(404)
    before = await read(db, path, clock)
    if verb == "restore":
        source = body.value.get("source")
        found = next((x for x in before["history"] if x["version"] == source), None)
        if not found:
            work.invalid()
        submitted = found["value"]
    else:
        source = None
        submitted = body.value if verb == "save" else before["draft"] or before["current"]
    previous = await db.get(StarOperation, str(body.operation_id))
    action = (
        previous.action
        if previous and previous.target_id == path and previous.actor_id == actor.id
        else authorization(actor.role, path, verb, before["current"], submitted)
    )

    async def apply(session, oid):
        await rt.read_switches(session, lock=True)
        row, live = await current(session, path, True)
        state = await read(session, path, clock)
        work.matches(body.expected, state["revision"])
        active = state["active_version"]
        if verb in {"save", "restore"}:
            work.matches(body.target, state["revision"] + 1)
            value = await normalize(path, submitted, cache, session)
            authorization(actor.role, path, verb, live, value)
            if row and not await session.get(Version, (path, active)):
                session.add(
                    Version(
                        path=path,
                        version=active,
                        state="active",
                        value={"content": live},
                        effective_at=row.updated_at,
                    )
                )
            new = Version(
                path=path,
                version=state["revision"] + 1,
                state="draft",
                value={"base": active, "source": source, "content": value},
                updated_by=actor.id,
                operation_id=oid,
            )
            session.add(new)
            return {"state": "draft", "version": new.version, "impact": impact(path, value, clock)}
        if body.value:
            work.invalid()
        draft = await session.get(Version, (path, state["draft_version"])) if state["draft_version"] else None
        if not draft:
            bad("draft", "请先保存当前路径的草稿")
        work.matches(body.target, draft.version)
        work.matches(draft.value["base"], active)
        value = await normalize(path, draft.value["content"], cache, session)
        authorization(actor.role, path, verb, live, value)
        if verb == "review":
            if not path.startswith("template-"):
                work.invalid()
            work.confirm(body, draft.version)
            draft.state = "reviewed"
            return {"state": "reviewed", "version": draft.version}
        work.confirm(body, draft.version)
        extra = await release_extra(session, path, draft, body, cache)
        payload = runtime_value(path, value, draft.version)
        old = await session.get(Version, (path, active))
        if old:
            old.state = "retired"
        if row:
            row.is_active = False
        stamp = clock().astimezone(timezone.utc).replace(tzinfo=None)
        session.add(
            AdminConfig(
                config_key=KEYS[path],
                config_value=json.dumps(payload, ensure_ascii=False),
                version=draft.version,
                is_draft=False,
                is_active=True,
                updated_by=str(actor.id),
                updated_at=stamp,
            )
        )
        draft.state = "active"
        draft.updated_by = actor.id
        if path == "switches":
            from backend.services.analytics_star_facts import gate
            await gate(session, "switch", bool(payload.get("enabled") and payload.get("tarot")), stamp)
        draft.effective_at = stamp
        draft.operation_id = oid
        return {
            "state": "active",
            "version": draft.version,
            "previous_version": active,
            "effective_at": clock().isoformat(),
            "impact": impact(path, value, clock),
            **extra,
        }

    kind = "model" if path.startswith("model-") else "template" if path.startswith("template-") else path
    return await work.commit(db, actor, action, kind, path, body, apply, verb=verb)


def runtime_value(path, value, version):
    if path.startswith("template-"):
        return {**value, "kind": path[9:], "approved": True, "version": version}
    if path.startswith("model-"):
        return {**value, "prompt_version": f"{path}.v{version}"}
    return value
