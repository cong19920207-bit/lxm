"""STEP-003，使用真实的配置读写、发布与种子，网络依赖以接收端替身隔离。"""
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.constants import ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID, ADMIN_ERR_LIFE_PARAM_INVALID
from backend.constants.feed_image_prompts import DEFAULT_REQUEST_PROMPT, MODEL_KEYS, NODE_KEYS, PROMPT_KEYS, PURPOSES, REQUEST_PROMPT_KEY
from backend.database import get_db
from backend.models.admin_config import AdminConfig
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.admin_user import AdminUser
from backend.routers.admin import life_config_mgmt
from backend.scripts.seed_life_feed_prompts import seed
from backend.services import admin_config_service as configs
from backend.services.deepseek_llm_service import deepseek_llm_service, deepseek_client
from backend.services.feed_image_config import text_snapshot
from backend.utils import admin_auth
from tests.test_feed_image_trace import store


@pytest.mark.asyncio
async def test_independent_draft_publish_read_and_nodes(store, monkeypatch):
    engine = store.kw["bind"]
    async with engine.begin() as conn:
        for table in (AdminUser.__table__, AdminOperationLog.__table__):
            await conn.run_sync(table.create)
    # 幂等种子脚本使用同步引擎，此处复用其事务操作。
    async with engine.connect() as conn:
        await conn.run_sync(lambda c: seed(c.engine))
        assert (await conn.run_sync(lambda c: seed(c.engine)))["inserted"] == 0
    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    monkeypatch.setattr(configs, "get_redis", AsyncMock(return_value=fake_redis))
    monkeypatch.setattr(configs, "async_session_maker", store)
    monkeypatch.setattr(deepseek_client, "chat_sync", AsyncMock(return_value="已接收"))
    monkeypatch.setattr(deepseek_llm_service, "_record_stats", AsyncMock())
    monkeypatch.setattr(admin_auth, "get_admin_jwt_secret", lambda: "local-image-config-testing-secret-0001")
    async with store.begin() as db:
        actor = AdminUser(id=1, username="trainer", role="ai_trainer", password_hash="test")
        db.add(actor)
        db.add(AdminConfig(config_key="deepseek_model_llm_04", config_value="正文模型", version=4))
    async def session():
        async with store.begin() as db:
            yield db
    app = FastAPI()
    app.include_router(life_config_mgmt.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = session
    headers = {"Authorization": "Bearer " + admin_auth.create_admin_token(1, "ai_trainer", 0)}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://local", headers=headers) as client:
        root = "/api/admin/life-config"
        async def save(method, key, value, confirm="CONFIRM"):
            path = "/draft" if method == "put" else "/publish"
            return (await client.request(method.upper(), root + path, json={
                "config_key": key, "config_value": value, "confirm_text": confirm})).json()
        assert (await save("put", "unknown_image_key", "x"))["code"] == ADMIN_ERR_LIFE_PARAM_INVALID
        assert (await save("post", PROMPT_KEYS["route"], "x", "OTHER"))["code"] == ADMIN_ERR_CONFIG_CONFIRM_TEXT_INVALID
        for purpose in PURPOSES:
            for key, value in [(PROMPT_KEYS[purpose], "P-" + purpose), (MODEL_KEYS[purpose], "M-" + purpose)]:
                assert (await save("put", key, value))["code"] == 0
            async with store() as db:
                snap = await text_snapshot(db, purpose, "draft", {"text": "最终正文"})
                assert (snap["prompt"], snap["model"]) == ("P-" + purpose, "M-" + purpose)
                assert snap["prompt_version"].endswith(".1")
            for key, value in [(PROMPT_KEYS[purpose], "P-" + purpose), (MODEL_KEYS[purpose], "M-" + purpose)]:
                assert (await save("post", key, value))["data"]["version"] == 2
            async with store() as db:
                snap = await text_snapshot(db, purpose, "active", {})
                assert (snap["prompt"], snap["model"], snap["model_version"]) == ("P-" + purpose, "M-" + purpose, 2)
            await deepseek_llm_service.call_llm(NODE_KEYS[purpose], [])
            assert deepseek_client.chat_sync.await_args.kwargs["model"] == "M-" + purpose
        assert (await save("post", PROMPT_KEYS["route"], "只改路由"))["code"] == 0
        group = PROMPT_KEYS["person_group"]
        assert (await save("put", group, "组图草稿一"))["code"] == 0
        assert (await save("put", group, "组图草稿二"))["code"] == 0
        read = (await client.get(root, params={"keys": ",".join((group, PROMPT_KEYS["route"], "deepseek_model_llm_04"))})).json()["data"]
        assert read[group]["draft"] == "组图草稿二" and read[group]["draft_version"].endswith(".2")
        assert read[group]["active"] == "P-person_group"
        assert read[PROMPT_KEYS["route"]]["active"] == "只改路由"
        assert read["deepseek_model_llm_04"]["active"] == "正文模型"
        assert (await client.delete(root + "/draft/" + group)).json()["data"]["discarded"]

        async def read_request():
            return (await client.get(root, params={"keys": REQUEST_PROMPT_KEY})).json()["data"][REQUEST_PROMPT_KEY]
        assert (await read_request())["active"] == DEFAULT_REQUEST_PROMPT
        assert (await save("put", REQUEST_PROMPT_KEY, "{{unknown}}"))["code"] == ADMIN_ERR_LIFE_PARAM_INVALID
        revised = "生活照 {{summary_zh}}"
        assert (await save("put", REQUEST_PROMPT_KEY, revised))["code"] == 0
        draft = await read_request()
        assert draft["active_version"] == 1 and draft["draft"] == revised and draft["draft_version"].endswith(".1")
        assert (await save("post", REQUEST_PROMPT_KEY, revised))["data"]["version"] == 2
        active = await read_request()
        assert active["active"] == revised and active["active_version"] == 2 and not active["has_draft"]
    async with store() as db:
        assert len(list(await db.scalars(select(AdminOperationLog)))) == 26
    async with engine.begin() as conn:
        for table in (AdminOperationLog.__table__, AdminUser.__table__):
            await conn.run_sync(table.drop)
