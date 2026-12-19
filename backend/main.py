# -*- coding: utf-8 -*-
# FastAPI 应用入口，定义路由挂载、中间件和启动配置

import logging
import os
from contextlib import asynccontextmanager
from logging.handlers import TimedRotatingFileHandler

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from backend.appshell import H5StaticFiles, h5_response

from backend.database import create_all_tables


def setup_logging():
    os.makedirs("logs", exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    if not any(isinstance(h, TimedRotatingFileHandler) and
               'system.log' in getattr(h, 'baseFilename', '')
               for h in root_logger.handlers):
        sys_handler = TimedRotatingFileHandler(
            "logs/system.log", when="midnight", backupCount=30, encoding="utf-8")
        sys_handler.setFormatter(formatter)
        sys_handler.setLevel(logging.INFO)
        root_logger.addHandler(sys_handler)

    if not any(isinstance(h, TimedRotatingFileHandler) and
               'error.log' in getattr(h, 'baseFilename', '')
               for h in root_logger.handlers):
        err_handler = TimedRotatingFileHandler(
            "logs/error.log", when="midnight", backupCount=90, encoding="utf-8")
        err_handler.setFormatter(formatter)
        err_handler.setLevel(logging.ERROR)
        root_logger.addHandler(err_handler)

    if not any(isinstance(h, logging.StreamHandler) and
               not isinstance(h, TimedRotatingFileHandler)
               for h in root_logger.handlers):
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.setLevel(logging.INFO)
        root_logger.addHandler(console_handler)


setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时建表、启动定时任务，关闭时优雅停止"""
    from backend.config import (
        validate_admin_jwt_secret,
        validate_open_api_pepper_on_startup,
        warn_deepseek_config_on_startup,
    )

    validate_admin_jwt_secret()
    validate_open_api_pepper_on_startup()
    warn_deepseek_config_on_startup()
    await create_all_tables()
    from backend.tasks.scheduler import start_scheduler, shutdown_scheduler
    from backend.services.diary_rules_loader import get_scheduled_diary_cron_times

    dh, dm = await get_scheduled_diary_cron_times(use_cache=True)
    start_scheduler(diary_hour=dh, diary_minute=dm)
    from backend.services import chat_lifecycle_runtime
    from backend.routers.chat import _execute_llm_bundle
    chat_lifecycle_runtime.start(_execute_llm_bundle)
    from backend.routers.admin.memory_diagnostics import get_service as diagnostic_service
    diagnostic_service().start()
    from backend.services import memory_index_runtime
    memory_index_runtime.start()
    from backend.services import bgm_runtime
    bgm_runtime.start()
    import asyncio
    from backend.database import async_session_maker
    from backend.services.feed_video_pipeline import process as process_feed_video
    from backend.services.feed_video_queue import run_loop as run_feed_video
    feed_worker = asyncio.create_task(run_feed_video(async_session_maker, process_feed_video))
    from backend.services.chat_voice_drafts import run_cleanup
    voice_draft_worker = asyncio.create_task(run_cleanup())
    try:
        yield
    finally:
        voice_draft_worker.cancel()
        await asyncio.gather(voice_draft_worker, return_exceptions=True)
        feed_worker.cancel()
        await asyncio.gather(feed_worker, return_exceptions=True)
        await bgm_runtime.stop()
        await memory_index_runtime.stop()
        await diagnostic_service().stop()
        await chat_lifecycle_runtime.stop()
        shutdown_scheduler()


app = FastAPI(title="林小梦 AI 虚拟人", lifespan=lifespan)


from backend.services.step5_reply_config import InvalidReplyConfig


@app.exception_handler(InvalidReplyConfig)
async def invalid_step5_config(request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=422, content={"detail": str(exc)})

from backend.services.memory_business_guard import BusinessMaintenanceMiddleware
app.add_middleware(BusinessMaintenanceMiddleware)
from backend.services.realtime_voice_metric_service import ApplicationVoiceMetrics
app.state.voice_metrics = ApplicationVoiceMetrics()

# CORS 中间件
_cors_origins = os.getenv("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from backend.services.proxy_discovery import ProxyDiscovery, DiscoveredProxyHeadersMiddleware
app.state.proxy_discovery = ProxyDiscovery()
app.add_middleware(DiscoveredProxyHeadersMiddleware, discovery=app.state.proxy_discovery)

from backend.routers.admin import voice_transport as admin_voice_transport
app.include_router(admin_voice_transport.router, prefix='/api/admin/voice', tags=['admin-voice'])
app.include_router(admin_voice_transport.socket_router, prefix='/api/voice', tags=['voice-diagnostics'])

# 挂载路由
from backend.routers.auth import router as auth_router  # noqa: E402
from backend.routers.chat import router as chat_router  # noqa: E402
from backend.routers.diary import router as diary_router  # noqa: E402
from backend.routers.memory import router as memory_router  # noqa: E402
from backend.routers.agent import router as agent_router  # noqa: E402
from backend.routers.relationship import router as relationship_router  # noqa: E402
from backend.routers.app import router as app_router  # noqa: E402
from backend.routers.feed import router as feed_router  # noqa: E402
from backend.routers.visitors import router as visitor_router

app.include_router(auth_router)
app.include_router(chat_router)
from backend.routers.chat_voice import router as chat_voice_drafts_router
app.include_router(chat_voice_drafts_router)
from backend.routers.chat_voice_media import router as chat_voice_media_router
app.include_router(chat_voice_media_router)
app.include_router(diary_router)
app.include_router(memory_router)
app.include_router(relationship_router)
app.include_router(agent_router)
app.include_router(app_router)
app.include_router(feed_router)
app.include_router(visitor_router)

from backend.routers.open.chat import router as open_chat_router  # noqa: E402
from backend.routers.open.agent import router as open_agent_router  # noqa: E402
from backend.routers.open.pet import router as open_pet_router  # noqa: E402
from backend.routers.open.diary import router as open_diary_router  # noqa: E402
from backend.routers.open.feed import router as open_feed_router  # noqa: E402
from backend.routers.open.bgm import router as open_bgm_router  # noqa: E402
from backend.routers.open.memory import router as open_memory_router  # noqa: E402
from backend.routers.open.daily_star import router as open_daily_star_router  # noqa: E402
from backend.routers.open.relationship import router as open_relationship_router  # noqa: E402
from backend.routers.open.voice import router as open_voice_router  # noqa: E402

app.include_router(open_chat_router)
app.include_router(open_agent_router)
app.include_router(open_pet_router)
app.include_router(open_diary_router)
app.include_router(open_feed_router)
app.include_router(open_bgm_router)
app.include_router(open_memory_router)
app.include_router(open_daily_star_router)
app.include_router(open_relationship_router)
app.include_router(open_voice_router)

# 管理后台路由
from backend.routers.admin import auth as admin_auth  # noqa: E402
from backend.routers.admin import accounts as admin_accounts  # noqa: E402
from backend.routers.admin import operation_logs as admin_operation_logs  # noqa: E402
from backend.routers.admin import users as admin_users  # noqa: E402
from backend.routers.admin import persona as admin_persona  # noqa: E402
from backend.routers.admin import emotion_config as admin_emotion  # noqa: E402
from backend.routers.admin import world_state_mgmt as admin_world  # noqa: E402
from backend.routers.admin import memory_router_config as admin_router_config  # noqa: E402
from backend.routers.admin import prompt_mgmt as admin_prompt  # noqa: E402
from backend.routers.admin import chat_prompt_view as admin_chat_prompt_view  # noqa: E402
from backend.routers.admin import safety_rules as admin_safety  # noqa: E402
from backend.routers.admin import test_cases as admin_test_cases  # noqa: E402
from backend.routers.admin import memory_write_operations as admin_memory_write_operations
from backend.routers.admin import memory_mgmt as admin_memory  # noqa: E402
from backend.routers.admin import agent_mgmt as admin_agent  # noqa: E402
from backend.routers.admin import relationship_mgmt as admin_relationship  # noqa: E402
from backend.routers.admin import stats as admin_stats  # noqa: E402
from backend.routers.admin import system_monitor as admin_system_monitor  # noqa: E402
from backend.routers.admin import vector_config as admin_vector_config  # noqa: E402
from backend.routers.admin import knowledge_mgmt as admin_knowledge  # noqa: E402
from backend.routers.admin import life_plan_mgmt as admin_life_plan  # noqa: E402
from backend.routers.admin import worldview_mgmt as admin_worldview  # noqa: E402
from backend.routers.admin import feed_video as admin_feed_video  # noqa: E402
from backend.routers.admin import feed_pins as admin_feed_pins  # noqa: E402
from backend.routers.admin import feed_mgmt as admin_feed_mgmt  # noqa: E402
from backend.routers.admin import feed_comment_mgmt as admin_feed_comment  # noqa: E402
from backend.routers.admin import agent_aware_mgmt as admin_agent_aware  # noqa: E402
from backend.routers.admin import life_config_mgmt as admin_life_config  # noqa: E402
from backend.routers.admin import voice_config as admin_voice_config  # noqa: E402
from backend.routers.admin import chat_voice as admin_chat_voice
from backend.routers.admin import bgm as admin_bgm
from backend.routers.admin import entry_copy as admin_entry_copy

app.include_router(admin_entry_copy.router, prefix="/api/admin/entry-copy", tags=["admin-entry-copy"])
app.include_router(admin_bgm.router, prefix='/api/admin/bgm', tags=['admin-bgm'])
from backend.routers.bgm import router as bgm_public_router
app.include_router(bgm_public_router)

app.include_router(admin_auth.router,
    prefix="/api/admin/auth", tags=["admin-auth"])
app.include_router(admin_accounts.router,
    prefix="/api/admin", tags=["admin-accounts"])
app.include_router(admin_operation_logs.router,
    prefix="/api/admin", tags=["admin-logs"])
app.include_router(admin_users.router,
    prefix="/api/admin", tags=["admin-users"])
app.include_router(admin_persona.router,
    prefix="/api/admin", tags=["admin-persona"])
app.include_router(admin_emotion.router,
    prefix="/api/admin", tags=["admin-emotion"])
app.include_router(admin_world.router,
    prefix="/api/admin", tags=["admin-world"])
app.include_router(admin_router_config.router, prefix="/api/admin", tags=["admin-memory-router"])
app.include_router(admin_prompt.router,
    prefix="/api/admin", tags=["admin-prompt"])
app.include_router(admin_chat_prompt_view.router,
    prefix="/api/admin", tags=["admin-chat-prompt-view"])
app.include_router(admin_safety.router,
    prefix="/api/admin", tags=["admin-safety"])
app.include_router(admin_test_cases.router,
    prefix="/api/admin", tags=["admin-test-cases"])
app.include_router(admin_memory_write_operations.router, prefix="/api/admin", tags=["admin-memory-write-operations"])
app.include_router(admin_memory.router,
    prefix="/api/admin", tags=["admin-memory"])
app.include_router(admin_agent.router,
    prefix="/api/admin", tags=["admin-agent"])
app.include_router(admin_relationship.router,
    prefix="/api/admin", tags=["admin-relationship"])
app.include_router(admin_stats.router,
    prefix="/api/admin", tags=["admin-stats"])
app.include_router(admin_system_monitor.router,
    prefix="/api/admin", tags=["admin-system"])
app.include_router(admin_vector_config.router,
    prefix="/api/admin/configs", tags=["admin-configs"])
app.include_router(admin_knowledge.router,
    prefix="/api/admin", tags=["admin-character-knowledge"])
app.include_router(admin_life_plan.router,
    prefix="/api/admin", tags=["admin-life-plan"])
app.include_router(admin_worldview.router,
    prefix="/api/admin", tags=["admin-worldview"])
app.include_router(admin_feed_video.router, prefix="/api/admin/feed/video", tags=["admin-feed-video"])
app.include_router(admin_feed_pins.router, prefix="/api/admin", tags=["管理后台-朋友圈"])
app.include_router(admin_feed_mgmt.router,
    prefix="/api/admin", tags=["admin-feed-mgmt"])
app.include_router(admin_feed_comment.router,
    prefix="/api/admin", tags=["admin-feed-comment"])
app.include_router(admin_agent_aware.router,
    prefix="/api/admin", tags=["admin-agent-aware"])
app.include_router(admin_life_config.router,
    prefix="/api/admin", tags=["admin-life-config"])
app.include_router(admin_chat_voice.router, prefix="/api/admin/chat-voice", tags=["管理后台-聊天语音消息"])
app.include_router(admin_voice_config.router,
    prefix="/api/admin/voice", tags=["admin-voice-config"])
from backend.routers.admin import voice_prompt_view
app.include_router(voice_prompt_view.router, prefix="/api/admin/voice", tags=["admin-voice-prompt-view"])
from backend.routers.admin import voice_master_switch
app.include_router(voice_master_switch.router, prefix="/api/admin/voice", tags=["管理后台-语音总开关"])
from backend.routers.admin import voice_ops as admin_voice_ops
from backend.routers.admin import voice_quota as admin_voice_quota
from backend.routers import realtime_voice
app.include_router(admin_voice_ops.router, prefix="/api/admin/voice", tags=["admin-voice-ops"])
app.include_router(admin_voice_quota.router, prefix="/api/admin/voice", tags=["admin-voice-quota"])
from backend.routers.admin import voice_crisis as admin_voice_crisis
app.include_router(admin_voice_crisis.router, prefix="/api/admin/voice", tags=["admin-voice-crisis"])
from backend.routers.admin import voice_playback as admin_voice_playback
app.include_router(admin_voice_playback.router, prefix="/api/admin/voice", tags=["admin-voice-playback"])
from backend.routers.admin import voice_records as admin_voice_records
app.include_router(admin_voice_records.router, prefix="/api/admin/voice", tags=["admin-voice-records"])
from backend.routers.admin import voice_metrics as admin_voice_metrics
app.include_router(admin_voice_metrics.router, prefix="/api/admin/voice", tags=["admin-voice-metrics"])
app.include_router(realtime_voice.router)

# ============ 静态资源 & 页面路由（必须放在所有API路由之后） ============

# 挂载静态资源目录
app.mount("/static",
          H5StaticFiles(directory="frontend/static"),
          name="h5_static")
app.mount("/admin/static",
          StaticFiles(directory="admin/static"),
          name="admin_static")


# 用户端H5页面路由
@app.get("/")
async def h5_index():
    return h5_response()


@app.get("/pages/{page_name}.html")
async def h5_page(page_name: str):
    return h5_response(page_name)


# 管理后台页面路由
@app.get("/admin")
async def admin_index():
    return FileResponse("admin/pages/login.html")


@app.get("/admin/pages/{page_name}.html")
async def admin_page(page_name: str):
    path = f"admin/pages/{page_name}.html"
    if not os.path.exists(path):
        return FileResponse("admin/pages/login.html")
    return FileResponse(path)


# 头像图片容错路由
@app.get("/static/images/avatar/{filename}")
async def avatar_image(filename: str):
    path = f"frontend/static/images/avatar/{filename}"
    default = "frontend/static/images/avatar/default.png"
    return FileResponse(path if os.path.exists(path) else default)

from backend.routers.admin import memory_diagnostics as admin_memory_diagnostics, memory_index_maintenance as admin_memory_index_maintenance
app.include_router(admin_memory_diagnostics.router, prefix="/api/admin", tags=["admin-memory-diagnostics"])
app.include_router(admin_memory_index_maintenance.router, prefix="/api/admin", tags=["admin-memory-index-maintenance"])
from backend.routers.admin import pet as admin_pet
app.include_router(admin_pet.router, prefix="/api/admin/pets", tags=["admin-pets"])
from backend.routers import daily_star, pet
from backend.routers.admin import daily_star as admin_daily_star
app.include_router(daily_star.router)
app.include_router(admin_daily_star.router)
app.include_router(pet.router, prefix="/api/pet", tags=["pet"])
