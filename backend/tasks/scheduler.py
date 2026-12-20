from backend.services.memory_business_guard import fenced_scheduler
# -*- coding: utf-8 -*-
# APScheduler 定时任务调度：日记生成、Agent 主动消息扫描

import asyncio
import logging
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler()
_voice_retention_cursors={'contents':0,'replays':0}
_voice_daily_after=None


@fenced_scheduler
async def _run_daily_diary_task() -> None:
    """每日日记生成任务包装器（run_daily_diary_task 内部自行创建 session）"""
    from backend.database import async_session_maker
    from backend.services.diary_service import DiaryService

    logger.info("[定时任务] 触发每日日记生成")
    try:
        async with async_session_maker() as db:
            from backend.services.realtime_voice_metric_service import ApplicationVoiceMetrics
            svc = DiaryService(db, voice_metrics=ApplicationVoiceMetrics())
            await svc.run_daily_diary_task()
    except Exception as e:
        logger.error("[定时任务] 日记生成任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_agent_scan() -> None:
    """Agent 主动消息扫描任务包装器"""
    logger.info("[定时任务] 触发 Agent 主动消息扫描")
    try:
        from backend.services.agent_service import AgentService
        from backend.services.realtime_voice_metric_service import ApplicationVoiceMetrics
        await AgentService(voice_metrics=ApplicationVoiceMetrics()).run_agent_scan()
    except Exception as e:
        logger.error("[定时任务] Agent 扫描任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_future_slot_scan() -> None:
    """Future 槽消费轮询：扫描到期 Future 槽并触发主动消息子链路"""
    logger.info("[定时任务] 触发 Future 槽轮询")
    try:
        from backend.services.future_handler import future_handler
        consumed = await future_handler.scan_and_consume()
        # 顺带清理超出 30 分钟窗口的过期槽位
        cleaned = await future_handler.cleanup_expired_slots()
        if consumed or cleaned:
            logger.info(
                "[定时任务] Future 槽轮询完成: 消费=%d, 清理过期=%d",
                consumed, cleaned,
            )
    except Exception as e:
        logger.error("[定时任务] Future 槽轮询异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_weekly_outline() -> None:
    """LLM-01 周大纲首次生成（周日 23:00）"""
    try:
        from backend.tasks.life_feed_task import weekly_outline_task
        await weekly_outline_task()
    except Exception as e:
        logger.error("[定时任务] 周大纲生成任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_weekly_outline_retry() -> None:
    """LLM-01 周大纲重试（周日 23:30，仅当 23:00 未落库时实际生成）"""
    try:
        from backend.tasks.life_feed_task import weekly_outline_retry_task
        await weekly_outline_retry_task()
    except Exception as e:
        logger.error("[定时任务] 周大纲重试任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_daily_scenes() -> None:
    """LLM-02 日场景首次生成（每日 00:20，为当日生成）"""
    try:
        from backend.tasks.life_feed_task import daily_scenes_task
        await daily_scenes_task()
    except Exception as e:
        logger.error("[定时任务] 日场景生成任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_daily_scenes_retry() -> None:
    """LLM-02 日场景重试（每日 00:30，仅当 00:20 未 ready 时实际生成）"""
    try:
        from backend.tasks.life_feed_task import daily_scenes_retry_task
        await daily_scenes_retry_task()
    except Exception as e:
        logger.error("[定时任务] 日场景重试任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_daily_her_universe() -> None:
    """LLM-03 她的宇宙（每日 00:45，处理当日 ready 场景）"""
    try:
        from backend.tasks.life_feed_task import daily_her_universe_task
        await daily_her_universe_task()
    except Exception as e:
        logger.error("[定时任务] 她的宇宙任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_daily_feed_publish() -> None:
    """LIFE001 每日发布整合（每日 01:00，整合文案+图片落库 feed_post）"""
    try:
        from backend.tasks.life_feed_task import daily_feed_publish_task
        await daily_feed_publish_task()
    except Exception as e:
        logger.error("[定时任务] 每日发布整合任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _recover_feed_images() -> None:
    from backend.services.feed_image_pipeline import feed_image_pipeline
    from backend.services.feed_image_trials import recover_trials
    await feed_image_pipeline.recover()
    await recover_trials(feed_image_pipeline.sessions)


@fenced_scheduler
async def _run_comment_reply_poll() -> None:
    """LLM-05 评论回复延迟消费（每 30s，扫 due_at 到期 pending 评论）"""
    try:
        from backend.services.comment_reply_service import comment_reply_poll_task
        await comment_reply_poll_task()
    except Exception as e:
        logger.error("[定时任务] 评论回复轮询任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_agent_aware_poll() -> None:
    """LLM-06/07 点赞/已读感知 IM 延迟消费（每 60s，扫 agent_aware_queue 到期 pending）"""
    try:
        from backend.tasks.agent_aware_task import agent_aware_poll_task
        await agent_aware_poll_task()
    except Exception as e:
        logger.error("[定时任务] 感知 IM 轮询任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_feed_new_broadcast() -> None:
    """STEP-026 SSE 新帖广播调度（每 30s，扫 ready+visible+到点+未广播帖子）"""
    try:
        from backend.tasks.feed_new_broadcast_task import feed_new_broadcast_task
        await feed_new_broadcast_task()
    except Exception as e:
        logger.error("[定时任务] SSE 新帖广播任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_inactive_reset() -> None:
    """R-FUT-03④：30 天无活动自动清零 proactive_times + Future 槽"""
    logger.info("[定时任务] 触发 30 天无活动清零检查")
    try:
        from backend.services.agent_service import AgentService
        count = await AgentService().reset_inactive_proactive_times()
        logger.info("[定时任务] 30 天无活动清零完成，共 %d 人", count)
    except Exception as e:
        logger.error("[定时任务] 30 天无活动清零任务异常: %s", str(e), exc_info=True)


@fenced_scheduler
async def _run_analytics_coverage():
    from backend.services.analytics_runtime import check_release
    from backend.database import async_session_maker
    await check_release(async_session_maker)


@fenced_scheduler
async def _run_visitor_retention():
    from backend.database import async_session_maker
    from backend.services.visitor_events import utc_now
    from backend.services.visitor_reports import clean
    async with async_session_maker.begin() as db:
        await db.run_sync(clean, utc_now())


@fenced_scheduler
async def _run_daily_star_retention():
    from backend.database import async_session_maker
    from backend.services.daily_star_retention import expire
    async with async_session_maker.begin() as db:
        await expire(db)


@fenced_scheduler
async def _run_daily_star():
    from backend.database import async_session_maker
    from backend.services.daily_star_schedule import tick
    await tick(async_session_maker)


def start_scheduler(diary_hour: int = 0, diary_minute: int = 15) -> None:
    """注册并启动所有定时任务。日记 Cron 使用 Asia/Shanghai，时刻由 diary_rules 在启动时解析后传入。"""
    scheduler.add_job(
        _run_daily_diary_task,
        trigger=CronTrigger(
            hour=diary_hour,
            minute=diary_minute,
            timezone=ZoneInfo("Asia/Shanghai"),
        ),
        id="daily_diary_task",
        name="每日AI日记生成",
        replace_existing=True,
    )

    # 每 30 分钟执行 Agent 主动消息扫描（§2.2 变更 8.2：间隔 ≥30min）
    scheduler.add_job(
        _run_agent_scan,
        trigger=IntervalTrigger(minutes=30),
        id="agent_scan_task",
        name="Agent主动消息扫描",
        replace_existing=True,
    )

    # Future 槽消费轮询（每 60 秒扫描一次到期 Future 槽）
    scheduler.add_job(
        _run_future_slot_scan,
        trigger=IntervalTrigger(seconds=60),
        id="future_slot_scan_task",
        name="Future槽消费轮询",
        replace_existing=True,
    )

    # R-FUT-03④：每日凌晨 1:00 (UTC) 执行 30 天无活动清零
    scheduler.add_job(
        _run_inactive_reset,
        trigger=CronTrigger(hour=1, minute=0, timezone=ZoneInfo("UTC")),
        id="inactive_proactive_reset_task",
        name="30天无活动proactive_times清零",
        replace_existing=True,
    )

    # LLM-01 周大纲：周日 23:00 首次 + 23:30 重试（Asia/Shanghai）
    scheduler.add_job(
        _run_weekly_outline,
        trigger=CronTrigger(
            day_of_week="sun", hour=23, minute=0, timezone=ZoneInfo("Asia/Shanghai"),
        ),
        id="weekly_outline_task",
        name="LLM-01周大纲生成",
        replace_existing=True,
    )
    scheduler.add_job(
        _run_weekly_outline_retry,
        trigger=CronTrigger(
            day_of_week="sun", hour=23, minute=30, timezone=ZoneInfo("Asia/Shanghai"),
        ),
        id="weekly_outline_retry_task",
        name="LLM-01周大纲重试",
        replace_existing=True,
    )

    # LLM-02 日场景：每日 00:20 首次 + 00:30 重试（Asia/Shanghai），为当日生成
    scheduler.add_job(
        _run_daily_scenes,
        trigger=CronTrigger(hour=0, minute=20, timezone=ZoneInfo("Asia/Shanghai")),
        id="daily_scenes_task",
        name="LLM-02日场景生成",
        replace_existing=True,
    )
    scheduler.add_job(
        _run_daily_scenes_retry,
        trigger=CronTrigger(hour=0, minute=30, timezone=ZoneInfo("Asia/Shanghai")),
        id="daily_scenes_retry_task",
        name="LLM-02日场景重试",
        replace_existing=True,
    )

    # LLM-03 她的宇宙：每日 00:45（Asia/Shanghai），单条内 3 次立即重试，无独立重试 cron
    scheduler.add_job(
        _run_daily_her_universe,
        trigger=CronTrigger(hour=0, minute=45, timezone=ZoneInfo("Asia/Shanghai")),
        id="daily_her_universe_task",
        name="LLM-03她的宇宙生成",
        replace_existing=True,
    )

    # LIFE001 每日发布整合：每日 01:00（Asia/Shanghai），整合文案+图片落库 feed_post
    scheduler.add_job(
        _run_daily_feed_publish,
        trigger=CronTrigger(hour=1, minute=0, timezone=ZoneInfo("Asia/Shanghai")),
        id="daily_feed_publish_task",
        name="LIFE001每日发布整合",
        replace_existing=True,
    )

    # LLM-05 评论回复延迟消费：每 30 秒轮询（override 最小 30s 需 30s 精度）
    scheduler.add_job(
        _run_comment_reply_poll,
        trigger=IntervalTrigger(seconds=30),
        id="comment_reply_poll_task",
        name="LLM-05评论回复轮询",
        replace_existing=True,
    )

    # LLM-06/07 点赞/已读感知 IM 延迟消费：每 60 秒轮询（STEP-019）
    scheduler.add_job(
        _run_agent_aware_poll,
        trigger=IntervalTrigger(seconds=60),
        id="agent_aware_poll_task",
        name="感知IM(点赞/已读)轮询",
        replace_existing=True,
    )

    # 未收尾的配图与文本试跑由同批次恢复。
    scheduler.add_job(
        _recover_feed_images, IntervalTrigger(seconds=15), id="feed_image_recovery",
        replace_existing=True, coalesce=True, max_instances=1,
    )
    # SSE 新帖广播调度：每 30 秒扫描到点可见的新帖并广播（STEP-026）
    scheduler.add_job(
        _run_feed_new_broadcast,
        trigger=IntervalTrigger(seconds=30),
        id="feed_new_broadcast_task",
        name="SSE新帖广播调度",
        replace_existing=True,
    )

    scheduler.add_job(
        _run_voice_reconcile, trigger=IntervalTrigger(seconds=5),
        id="voice_reconcile_task", name="语音租约与结束清理", replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_crisis_expiry, trigger=IntervalTrigger(minutes=1),
        id='voice_crisis_expiry_task', name='语音危机原文到期清理', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_memory, trigger=IntervalTrigger(seconds=1),
        id='voice_memory_task', name='语音逐轮记忆任务', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_summary, trigger=IntervalTrigger(seconds=1),
        id='voice_summary_task', name='语音通后摘要任务', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_followup, trigger=IntervalTrigger(seconds=1),
        id='voice_followup_task', name='语音通后追加消息任务', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_retention, trigger=IntervalTrigger(minutes=1),
        id='voice_retention_task', name='语音保留期清理', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_voice_daily_metrics, trigger=IntervalTrigger(minutes=1),
        id='voice_daily_metrics_task', name='语音业务日指标聚合', replace_existing=True,
        max_instances=1, coalesce=True,
    )

    scheduler.add_job(_run_chat_voice_cleanup, trigger=IntervalTrigger(seconds=30),
        id="chat_voice_cleanup", name="聊天语音撤权后清理", replace_existing=True,max_instances=1,coalesce=True)
    scheduler.add_job(_run_chat_voice_monitor, trigger=IntervalTrigger(minutes=5),
        id="chat_voice_monitor", name="聊天语音异常巡检", replace_existing=True,max_instances=1,coalesce=True)

    scheduler.add_job(
        _run_pet_rule_scan, trigger=IntervalTrigger(minutes=10),
        id='pet_rule_scan_task', name='养宠规则结算扫描', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_pet_care_scan, trigger=IntervalTrigger(minutes=10),
        id='pet_care_scan_task', name='养宠有限照顾扫描', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_pet_daily_scan, trigger=IntervalTrigger(minutes=10),
        id='pet_daily_scan_task', name='养宠日概览整理', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(
        _run_pet_generation_candidates, trigger=IntervalTrigger(minutes=10),
        id='pet_generation_candidates_task', name='养宠叙事候选生产', replace_existing=True,
    )

    scheduler.add_job(
        _run_pet_generation_queue, trigger=IntervalTrigger(seconds=5),
        id='pet_generation_queue_task', name='养宠表达任务执行', replace_existing=True,
    )

    scheduler.add_job(
        _run_pet_generation_cleanup, trigger=IntervalTrigger(minutes=10),
        id='pet_generation_cleanup_task', name='养宠失效生成任务清理', replace_existing=True,
    )

    scheduler.add_job(
        _run_pet_birthday_scan, trigger=IntervalTrigger(minutes=10),
        id='pet_birthday_scan_task', name='养宠生日纪念扫描', replace_existing=True,
        max_instances=1, coalesce=True,
    )
    scheduler.add_job(_run_analytics_coverage, trigger=IntervalTrigger(seconds=45),
                      id="h5_analytics_coverage", name="核对已验收统计来源", replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(_run_visitor_retention, trigger=IntervalTrigger(minutes=10),
                      id="h5_visitor_retention", name="访客数据分期清理",
                      replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(_run_daily_star_retention, trigger=CronTrigger(second=0, timezone=ZoneInfo("Asia/Shanghai")),
                      id="daily_star_retention", name="每日星语跨日清理", replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=60)
    scheduler.add_job(_run_daily_star, trigger=CronTrigger(second=0, timezone=ZoneInfo("Asia/Shanghai")),
                      id="daily_star_tick", name="每日星语预生成与日切", replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=60)
    scheduler.start()
    jobs = scheduler.get_jobs()
    logger.info("[定时任务] 调度器已启动，已注册 %d 个任务", len(jobs))
    for j in jobs:
        if j.id == "daily_diary_task" and j.next_run_time:
            nrt = j.next_run_time
            if nrt.tzinfo is not None:
                nrt = nrt.astimezone(ZoneInfo("Asia/Shanghai"))
            logger.info(
                "[定时任务] 每日日记下次执行（Asia/Shanghai）: %s",
                nrt.strftime("%Y-%m-%d %H:%M:%S %Z"),
            )


def shutdown_scheduler() -> None:
    """优雅停止调度器"""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("[定时任务] 调度器已停止")


@fenced_scheduler
async def _run_voice_reconcile():
    from backend.redis_client import get_redis
    from backend.database import async_session_maker
    from backend.services.realtime_voice_ops_service import VoiceOpsService
    try:
        await VoiceOpsService(cache=await get_redis(), session_factory=async_session_maker).reconcile()
    except Exception:
        logger.warning('voice.ops_stop.reconcile_failed=1')


@fenced_scheduler
async def _run_voice_crisis_expiry():
    from backend.database import async_session_maker
    from backend.services.realtime_voice_crisis_service import clear_expired_crisis
    try:
        async with async_session_maker() as db:
            await clear_expired_crisis(db)
            await db.commit()
    except Exception:
        logger.error('voice.crisis.expiry_failed')


@fenced_scheduler
async def _run_voice_memory():
    from backend.services.realtime_voice_memory_service import build_voice_memory_service
    try:
        service = await build_voice_memory_service()
        await service.poll()
        await service.poll_compensation()
    except Exception:
        logger.warning('voice.memory.poll_unavailable')


@fenced_scheduler
async def _run_voice_summary():
    from backend.services.realtime_voice_summary_runtime import build_voice_summary_service
    try:
        service = await build_voice_summary_service()
        await service.purge_reasoning()
        await service.poll()
    except Exception:
        logger.warning('voice.summary.poll_unavailable')


@fenced_scheduler
async def _run_voice_followup():
    from backend.services.realtime_voice_followup_runtime import build_voice_followup_service
    try:
        service = await build_voice_followup_service()
        await service.poll()
    except Exception:
        logger.warning('voice.followup.poll_unavailable')


@fenced_scheduler
async def _run_voice_retention():
    from datetime import datetime
    from backend.services.realtime_voice_retention_service import build_voice_retention_service
    try:
        service=await build_voice_retention_service()
    except Exception:
        logger.warning('voice.retention.build_unavailable')
        return
    now=datetime.utcnow()
    for kind,operation in (('contents',service.purge_contents),('replays',service.purge_replays)):
        try:
            result=await operation(now=now,after_id=_voice_retention_cursors[kind],limit=100)
            _voice_retention_cursors[kind]=result['next_cursor'] or 0
        except Exception:
            # Failed pages retain their cursor. A process restart starts a safe
            # idempotent sweep from zero, with no persistent config changes.
            logger.warning('voice.retention.%s_unavailable',kind)


@fenced_scheduler
async def _run_chat_voice_cleanup():
    from backend.database import async_session_maker
    from backend.services.chat_voice_cleanup import sweep
    try:
        await sweep(async_session_maker)
    except Exception:
        logger.error("chat_voice_cleanup_deferred")


@fenced_scheduler
async def _run_chat_voice_monitor():
    from backend.database import async_session_maker
    from backend.services import chat_voice_alerts, chat_voice_access, chat_voice_admin
    if chat_voice_admin.environment()=="unconfigured":
        return
    try:
        async with async_session_maker.begin() as db:
            await chat_voice_alerts.scan(db)
    except Exception:
        logger.error("chat_voice_monitor_failed")
    async with async_session_maker() as db:
        await chat_voice_access.repair(db)


@fenced_scheduler
async def _run_voice_daily_metrics():
    global _voice_daily_after
    from backend.database import async_session_maker
    from backend.services.realtime_voice_daily_schedule_service import run_daily_batch
    try:
        # Development pricing is explicitly isolated in its own metric dimension.
        result=await run_daily_batch(async_session_maker,after_day=_voice_daily_after,include_simulated=True)
        _voice_daily_after=result['next_day']
    except Exception:
        logger.warning('voice.metrics.daily_unavailable')


_pet_rule_cursor=None
@fenced_scheduler
async def _run_pet_rule_scan():
    global _pet_rule_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_rule_jobs import scan_settlements
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_settlements(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_rule_cursor,clock=utcnow)
        _pet_rule_cursor=result['next_cursor']
        await record_health(async_session_maker,'pet_rule_scan_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_rule_scan_task',error=error)
        logger.warning('pet.rules.scan_unavailable',exc_info=True)

_pet_care_cursor=None
@fenced_scheduler
async def _run_pet_care_scan():
    global _pet_care_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_care import scan_care
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_care(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_care_cursor,clock=utcnow)
        _pet_care_cursor=result['next_cursor']
        await record_health(async_session_maker,'pet_care_scan_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_care_scan_task',error=error)
        logger.warning('pet.care.scan_unavailable',exc_info=True)

_pet_daily_cursor=None
@fenced_scheduler
async def _run_pet_daily_scan():
    global _pet_daily_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_records import scan_daily
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_daily(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_daily_cursor,clock=utcnow)
        _pet_daily_cursor=result['next_cursor']
        await record_health(async_session_maker,'pet_daily_scan_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_daily_scan_task',error=error)
        logger.warning('pet.daily.scan_unavailable',exc_info=True)

_pet_birthday_cursor=None
@fenced_scheduler
async def _run_pet_birthday_scan():
    global _pet_birthday_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_birthday import scan_birthdays
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_birthdays(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_birthday_cursor,clock=utcnow)
        _pet_birthday_cursor=result['next_cursor']
        await record_health(async_session_maker,'pet_birthday_scan_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_birthday_scan_task',error=error)
        logger.warning('pet.birthday.scan_unavailable',exc_info=True)


_pet_generation_cleanup_cursor=None
@fenced_scheduler
async def _run_pet_generation_cleanup():
    global _pet_generation_cleanup_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_generation import scan_cleanup
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_cleanup(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_generation_cleanup_cursor)
        _pet_generation_cleanup_cursor=result['next_cursor']
        from backend.services.pet_photos import cleanup_objects
        result['photos']=await cleanup_objects(async_session_maker)
        await record_health(async_session_maker,'pet_generation_cleanup_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_generation_cleanup_task',error=error)
        logger.exception('Pet generation cleanup failed')


@fenced_scheduler
async def _run_pet_generation_queue():
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.services.pet_expression import run_queued
    from backend.services.pet_job_health import record as record_health
    try:
        await run_queued(async_session_maker,owner=str(uuid4()))
        await record_health(async_session_maker,'pet_generation_queue_task')
    except Exception as error:
        await record_health(async_session_maker,'pet_generation_queue_task',error=error)
        logger.exception('Pet expression queue failed')


_pet_generation_candidates_cursor=None
@fenced_scheduler
async def _run_pet_generation_candidates():
    global _pet_generation_candidates_cursor
    from uuid import uuid4
    from backend.database import async_session_maker
    from backend.models.pet import utcnow
    from backend.services.pet_narrative import scan_candidates
    from backend.services.pet_settlement import aware
    from backend.services.pet_job_health import record as record_health
    try:
        result=await scan_candidates(async_session_maker,now=aware(utcnow()),owner=str(uuid4()),after=_pet_generation_candidates_cursor,clock=utcnow)
        _pet_generation_candidates_cursor=result['next_cursor']
        await record_health(async_session_maker,'pet_generation_candidates_task',summary=result)
    except Exception as error:
        await record_health(async_session_maker,'pet_generation_candidates_task',error=error)
        logger.exception('Pet narrative candidate scan failed')
