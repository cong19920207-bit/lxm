"""星语公共／个人生成与试跑共用的有界请求、校验和计量。"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.config import get_deepseek_api_key, get_deepseek_base_url
from backend.models.daily_star import StarTask, StarTaskAttempt
from backend.redis_client import get_redis
from backend.services import daily_star_pricing as pricing
from backend.services.content_safety_service import BANNED_KEYWORDS_KEY, match_keyword
from backend.services.daily_star_runtime import SHANGHAI, active_setting
from backend.services.pet_llm import resolve_thinking, usage_of


class ModelSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    model: Literal["deepseek-v4-pro", "deepseek-flash"]
    prompt_version: str = Field(min_length=1, max_length=64)
    max_tokens: int = Field(ge=1, le=8192)
    thinking: Literal["default", "on", "off"] = "default"
    timeout_seconds: int = Field(default=30, ge=1, le=120)
    extra_retries: int = Field(default=2, ge=0, le=2)


class ProviderUnavailable(Exception):
    pass


def provider_endpoint():
    endpoint = get_deepseek_base_url().rstrip("/")
    parsed = urlsplit(endpoint)
    if (
        endpoint not in ("https://api.deepseek.com", "https://api.deepseek.com/v1")
        or not get_deepseek_api_key()
    ):
        raise ProviderUnavailable()
    return parsed.geturl() + "/chat/completions"


async def request_once(spec, messages, attempt_id, *, transport=None):
    body = {
        "model": spec.model,
        "messages": messages,
        "max_tokens": spec.max_tokens,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    thinking = resolve_thinking(spec.thinking)["parameter"]
    if thinking is not None:
        body["thinking"] = thinking
    async with httpx.AsyncClient(
        timeout=spec.timeout_seconds, transport=transport, trust_env=False, follow_redirects=False
    ) as client:
        response = await client.post(
            provider_endpoint(),
            json=body,
            headers={"Authorization": "Bearer " + get_deepseek_api_key(), "X-Request-ID": attempt_id},
        )
        if response.status_code != 200:
            raise ProviderUnavailable()
        return response.json()


_FORBIDDEN = re.compile(
    r"(?:注定|必定|一定会|必然).{0,8}(?:分手|患病|怀孕|死亡|破财|盈利|中奖|灾祸)|"
    r"(?:投资必赚|稳赚不赔|下注必胜|付费改运|花钱消灾|再抽一次改运|百分百准确)"
)


async def safety_verdict(payload, cache, db):
    text = json.dumps(payload, ensure_ascii=False)
    try:
        try:
            entries = await cache.get(f"active_config:{BANNED_KEYWORDS_KEY}")
        except (RedisError, OSError, TimeoutError):
            entries = None
        if entries is None:
            # 与后台安全规则共用生效版本。缓存尚未预热时直接读取本次环境的数据库。
            published = await active_setting(BANNED_KEYWORDS_KEY, db)
            if published is not None:
                if not isinstance(published, list):
                    return "unchecked"
                entries = json.dumps(published, ensure_ascii=False)
            else:
                entries = await cache.get(BANNED_KEYWORDS_KEY)
        if not entries:
            return "unchecked"
        if match_keyword(text, entries) is not None or _FORBIDDEN.search(text):
            return "blocked"
    except Exception:
        return "unchecked"
    return "passed"


# 同一实际尝试即便在网络抖动后重送计量，也只更新一次旧看板的统计键。
METER_SCRIPT = """
if not redis.call('SET', KEYS[1], '1', 'NX', 'EX', 172800) then return 0 end
redis.call('LPUSH', KEYS[2], ARGV[1])
redis.call('LTRIM', KEYS[2], 0, 999)
redis.call('EXPIRE', KEYS[2], 172800)
redis.call('HINCRBY', KEYS[3], 'total', 1)
redis.call('HINCRBY', KEYS[3], ARGV[2], 1)
redis.call('EXPIRE', KEYS[3], 172800)
if ARGV[3] == '1' then
    redis.call('INCR', KEYS[4])
    redis.call('EXPIRE', KEYS[4], 172800)
end
return 1
"""


async def meter(cache, row):
    if row.finished_at is None or row.elapsed_ms is None or row.provider_ok is None:
        return
    if datetime.utcnow() - row.finished_at >= timedelta(days=2):
        return
    day = row.started_at.replace(tzinfo=timezone.utc).astimezone(SHANGHAI).strftime("%Y%m%d")
    try:
        await cache.eval(
            METER_SCRIPT,
            4,
            f"star:meter:{row.task_id}:{row.attempt}",
            "llm_response_times",
            "llm_stats:" + day,
            "content_block_count:" + day,
            row.elapsed_ms,
            "success" if row.provider_ok else "failed",
            int(row.error_code == "blocked"),
        )
    except (RedisError, OSError, TimeoutError):
        # 关系库已有回执，后续读取会用同一尝试标识补记。
        return


async def ensure_task(db, key, day, path, spec, *, trial=False, sign=None, references=None):
    if path not in ("public", "personal"):
        raise ValueError("未知的星语模型路径")
    query = select(StarTask).where(StarTask.task_key == key)
    existing = await db.scalar(query)
    if existing is not None:
        return existing
    versions = {
        "model": spec.model_dump() if spec is not None else None,
        "trial": trial,
        "references": references or {},
    }
    try:
        async with db.begin_nested():
            task = StarTask(
                task_key=key, kind=path, business_date=day, sign=sign, status="pending", versions=versions
            )
            db.add(task)
            await db.flush()
    except IntegrityError:
        task = await db.scalar(query.with_for_update())
        if task is None:
            raise
    return task


async def _claim(db, task_id):
    task = await db.get(StarTask, task_id, with_for_update=True)
    if task is None:
        raise ValueError("星语任务不存在")
    spec = ModelSpec.model_validate(task.versions["model"])
    if task.status in ("success", "failed", "stale"):
        return task.status, None, spec
    attempt = await db.scalar(
        select(StarTaskAttempt)
        .where(StarTaskAttempt.task_id == task_id)
        .order_by(StarTaskAttempt.attempt.desc())
        .limit(1)
        .with_for_update()
    )
    now = datetime.utcnow()
    if attempt is not None and attempt.status == "sending":
        if now < attempt.started_at + timedelta(seconds=spec.timeout_seconds + 10):
            return "running", None, spec
        # 发送进程中断后缺少可靠回执，保留已占预算并明确标记用量未知。
        attempt.status, attempt.error_code, attempt.finished_at = "unknown", "interrupted", now
    number = attempt.attempt + 1 if attempt is not None else 1
    if number > 1 + spec.extra_retries:
        task.status, task.finished_at = "failed", now
        return "failed", None, spec
    task.status, task.started_at, task.retry_count = "running", task.started_at or now, number - 1
    db.add(StarTaskAttempt(task_id=task_id, attempt=number, started_at=now, status="sending"))
    return "sending", number, spec


async def _attempt(spec, messages, attempt_id, send, validate, cache, sessions):
    start = monotonic()
    started_at = datetime.now(timezone.utc)
    raw, content, error, provider_ok = {}, None, None, False
    try:
        async with asyncio.timeout(spec.timeout_seconds):
            response = await send(spec, messages, attempt_id)
        if not isinstance(response, dict):
            raise ProviderUnavailable()
        raw, provider_ok = response, True
        candidate = json.loads(raw["choices"][0]["message"]["content"])
        content = validate(candidate)
        if not isinstance(content, dict) or not content:
            raise ValueError("校验结果为空")
        async with sessions() as db:
            verdict = await safety_verdict(content, cache, db)
        if verdict != "passed":
            error, content = verdict, None
    except (TimeoutError, httpx.TimeoutException):
        error = "timeout"
    except (ValueError, KeyError, IndexError, TypeError):
        error = "validation"
    except Exception:
        error = "provider"
    actual = raw.get("model")
    usage = usage_of(raw.get("usage"))
    return content, dict(
        status="failed" if error else "success",
        error_code=error,
        provider_ok=provider_ok,
        actual_model=actual if isinstance(actual, str) and actual.lower() in pricing.MODELS else None,
        price_receipt=pricing.estimate(actual, raw.get("usage"), started_at),
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        elapsed_ms=round((monotonic() - start) * 1000),
        finished_at=datetime.utcnow(),
    )


async def run_task(
    sessions, task_id, messages, validate, commit_result, *, send=request_once, cache=None, preflight=None
):
    """任务由调用方先持久化。验收正文由目标业务在同事务写入其专属表。"""
    cache = cache if cache is not None else await get_redis()
    if send is request_once:
        provider_endpoint()
    async with sessions() as db:
        completed = list(
            (
                await db.scalars(
                    select(StarTaskAttempt).where(
                        StarTaskAttempt.task_id == task_id, StarTaskAttempt.finished_at.is_not(None)
                    )
                )
            ).all()
        )
    for past in completed:
        await meter(cache, past)
    while True:
        async with sessions.begin() as db:
            if preflight is not None and not await preflight(db):
                task = await db.get(StarTask, task_id, with_for_update=True)
                if task.status not in {"success", "failed"}:
                    task.status, task.error_code = "stale", "stale"
                return task.status
            status, number, spec = await _claim(db, task_id)
        if number is None:
            return status
        content, receipt = await _attempt(spec, messages, f"{task_id}:{number}", send, validate, cache, sessions)
        async with sessions.begin() as db:
            task = await db.get(StarTask, task_id, with_for_update=True)
            row = await db.get(StarTaskAttempt, (task_id, number), with_for_update=True)
            current = row.status == "sending" and task.status == "running" and task.retry_count == number - 1
            for field, value in receipt.items():
                setattr(row, field, value)
            if current:
                task.error_code = row.error_code
                if content is not None:
                    accepted = await commit_result(db, task, content)
                    task.status = "success" if accepted else "stale"
                elif number >= 1 + spec.extra_retries:
                    task.status = "failed"
                else:
                    task.status = "pending"
                if task.status != "pending":
                    task.finished_at = row.finished_at
            status = task.status
            # 在事务中复制计量字段，兼容提交后 ORM 对象过期的会话。
            measure = StarTaskAttempt(task_id=task_id, attempt=number, started_at=row.started_at, **receipt)
        await meter(cache, measure)
        if status != "pending" or not current:
            return status
