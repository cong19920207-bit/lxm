"""M3 effective provider configuration and read-only probe contracts."""
import importlib
import importlib.util
import json
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import os


# The local Docker deployment uses the test collection. All requests here use a fake endpoint.
EXPECTED_COLLECTION = {
    "local-docker:lxmfor": "test_memory_long_collection",
}.get(os.getenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "").strip(), "new_lxm_memory_long_collection")

ENV = {
    "dashvector": {"endpoint": "https://cluster.example.test", "collection_name": EXPECTED_COLLECTION, "api_key": "vector-secret-marker"},
    "embedding": {"endpoint": "https://dashscope.example.test/embedding", "model": "text-embedding-v4", "dimension": 1024, "api_key": "embedding-secret-marker"},
    "rerank": {"endpoint": "https://dashscope.example.test/rerank", "model": "gte-rerank-v2", "api_key": "rerank-secret-marker"},
    "reply": {"model": "doubao-seed-2-1-lite-260915"},
}


def module(name):
    return importlib.import_module("backend.services." + name)


def record(raw=None, version=0):
    return {"raw": raw, "version": version, "revision": version, "source": "database" if version else "never_published"}


class ProviderConfigTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.find_spec("backend.services.memory_effective_config")
        self.assertIsNotNone(spec, "M3 effective resolver must exist")
        self.m = module("memory_effective_config")

    def test_alias_reads_the_canonical_record_and_immutable_secret_safe_projection(self):
        raw = {"endpoint": "https://cluster.example.test", "collection_name": EXPECTED_COLLECTION, "api_key": "published-secret-marker", "dimension": 1024, "dtype": "FLOAT", "metric": "dotproduct"}
        cfg = self.m.provider_from_record("dashvector", record(raw, 7), ENV)
        raw["endpoint"] = "https://later.example.test"
        self.assertEqual(cfg.endpoint, "https://cluster.example.test")
        self.assertEqual(cfg.version, 7)
        self.assertEqual(self.m.canonical_provider_key("dashvector"), "vector_db_config")
        self.assertEqual(self.m.canonical_provider_key("third_party:dashvector"), "vector_db_config")
        self.assertNotIn("published-secret-marker", repr(cfg))
        self.assertNotIn("published-secret-marker", json.dumps(cfg.public()))
        with self.assertRaises((AttributeError, TypeError)):
            cfg.endpoint = "https://changed.example.test"

    def test_never_published_uses_explicit_env_but_wrong_target_or_model_is_rejected(self):
        cfg = self.m.provider_from_record("embedding", record(), ENV)
        self.assertEqual(cfg.source, "env")
        self.assertEqual(cfg.version, 0)
        for service, patch in [("dashvector", {"collection_name": "old_cosine"}), ("embedding", {"model": "text-embedding-v3"})]:
            env = {key: dict(value) for key, value in ENV.items()}
            env[service].update(patch)
            with self.assertRaises(self.m.EffectiveConfigError):
                self.m.provider_from_record(service, record(), env)

    def test_blank_key_preserves_previous_and_masks_or_unknown_fields_are_rejected(self):
        current = {"endpoint": "https://cluster.example.test", "collection_name": EXPECTED_COLLECTION, "api_key": "saved-key"}
        result = self.m.merge_provider_config("dashvector", current, {"api_key": "", "endpoint": "https://cluster.example.test/"}, ENV)
        self.assertEqual(result["api_key"], "saved-key")
        self.assertEqual(result["collection_name"], EXPECTED_COLLECTION)
        for patch in [{"api_key": "abc****xyz"}, {"api_key": "[REDACTED]"}, {"top_k": 10}, {"endpoint": "https://user:secret@example.test"}, {"dimension": 1536}]:
            with self.assertRaises(self.m.EffectiveConfigError):
                self.m.merge_provider_config("dashvector", current, patch, ENV)

    def test_collection_alias_conflict_and_invalid_published_value_do_not_fallback(self):
        with self.assertRaises(self.m.EffectiveConfigError):
            self.m.merge_provider_config("dashvector", {}, {"collection": "old", "collection_name": EXPECTED_COLLECTION}, ENV)
        with self.assertRaises(self.m.EffectiveConfigError):
            self.m.provider_from_record("dashvector", record({"endpoint": None}, 5), ENV)

    def test_published_partial_and_wrong_cluster_fail_before_any_credential_dispatch(self):
        with self.assertRaises(self.m.EffectiveConfigError):
            self.m.provider_from_record("embedding", record({"model": "text-embedding-v4"}, 3), ENV)
        with self.assertRaises(self.m.EffectiveConfigError):
            self.m.merge_provider_config("dashvector", None, {"endpoint": "https://different-cluster.example.test"}, ENV)


class FakeResponse:
    def __init__(self, body, status=200):
        self.status_code = status
        self.body = body

    def json(self):
        return self.body


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    async def get(self, url, **kwargs):
        self.requests.append(("GET", url, kwargs))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value

    async def post(self, url, **kwargs):
        self.requests.append(("POST", url, kwargs))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


class ProviderProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("backend.services.memory_provider_service"), "M3 shared provider service must exist")
        self.m = module("memory_effective_config")
        self.p = module("memory_provider_service")

    async def test_http_200_business_failure_is_not_connected_and_never_echoes_body(self):
        cfg = self.m.provider_from_record("dashvector", record(), ENV)
        client = FakeClient([FakeResponse({"code": -2019, "message": "vector-secret-marker"})])
        result = await self.p.probe_provider(cfg, client=client)
        self.assertFalse(result["connected"])
        self.assertNotIn("vector-secret-marker", json.dumps(result))
        self.assertEqual(client.requests[0][0], "GET")

    async def test_collection_profile_is_checked_without_writing_or_querying_documents(self):
        cfg = self.m.provider_from_record("dashvector", record(), ENV)
        good = {"code": 0, "output": {"name": EXPECTED_COLLECTION, "dimension": 1024, "dtype": "FLOAT", "metric": "dotproduct", "status": "SERVING"}}
        client = FakeClient([FakeResponse(good)])
        result = await self.p.probe_provider(cfg, client=client)
        self.assertTrue(result["connected"])
        self.assertEqual([row[0] for row in client.requests], ["GET"])
        bad = {**good, "output": {**good["output"], "metric": "cosine"}}
        result = await self.p.probe_provider(cfg, client=FakeClient([FakeResponse(bad)]))
        self.assertFalse(result["connected"])

    async def test_embedding_uses_runtime_dimensions_and_normalizes_nonzero_finite_output(self):
        cfg = self.m.provider_from_record("embedding", record(), ENV)
        client = FakeClient([FakeResponse({"output": {"embeddings": [{"text_index": 0, "embedding": [3, 4] + [0] * 1022}]}})])
        vector = await self.p.embed_query(cfg, "合成测试", client=client)
        self.assertEqual(vector[:2], (0.6, 0.8))
        body = client.requests[0][2]["json"]
        self.assertEqual(body["parameters"], {"dimension": 1024, "text_type": "query"})
        for values in [[0] * 1024, [1] * 1536, [float("nan")] + [0] * 1023]:
            with self.assertRaises(self.p.ProviderError):
                await self.p.embed_query(cfg, "合成测试", client=FakeClient([FakeResponse({"output": {"embeddings": [{"text_index": 0, "embedding": values}]}})]))

    async def test_rerank_requires_every_index_once_and_suppresses_exception_text(self):
        cfg = self.m.provider_from_record("rerank", record(), ENV)
        good = {"output": {"results": [{"index": 1, "relevance_score": 0.4}, {"index": 0, "relevance_score": 0.8}]}}
        values = await self.p.rerank(cfg, "茶", ["红茶", "咖啡"], client=FakeClient([FakeResponse(good)]))
        self.assertEqual(values, ((1, 0.4), (0, 0.8)))
        for results in [[{"index": 0, "relevance_score": 0.3}] * 2, [{"index": 0, "relevance_score": 0.3}]]:
            with self.assertRaises(self.p.ProviderError):
                await self.p.rerank(cfg, "茶", ["红茶", "咖啡"], client=FakeClient([FakeResponse({"output": {"results": results}})]))
        result = await self.p.probe_provider(cfg, client=FakeClient([RuntimeError("rerank-secret-marker")]))
        self.assertFalse(result["connected"])
        self.assertNotIn("rerank-secret-marker", json.dumps(result))

    async def test_document_embedding_batch_returns_input_order_and_does_not_send_oversized_batch(self):
        self.assertTrue(hasattr(self.p, "embedding"), "Shared document/query runtime embedding entry is required")
        cfg = self.m.provider_from_record("embedding", record(), ENV)
        client = FakeClient([FakeResponse({"output": {"embeddings": [
            {"text_index": 1, "embedding": [0, 2] + [0] * 1022},
            {"text_index": 0, "embedding": [2, 0] + [0] * 1022}]}})])
        values = await self.p.embedding(cfg, ["第一条", "第二条"], text_type="document", client=client)
        self.assertEqual([value[:2] for value in values], [(1.0, 0.0), (0.0, 1.0)])
        self.assertEqual(client.requests[0][2]["json"]["parameters"]["text_type"], "document")
        never = FakeClient([])
        with self.assertRaises(self.p.ProviderError):
            await self.p.embedding(cfg, ["value"] * 11, client=never)
        self.assertEqual(never.requests, [])


class FrozenConfigTests(unittest.IsolatedAsyncioTestCase):
    async def test_published_change_only_affects_later_request_and_public_snapshot_is_safe(self):
        m = module("memory_effective_config")
        records = {key: record() for key in m.CONFIG_KEYS}

        async def read_many(db, keys):
            return {key: records[key] for key in keys}

        first = await m.resolve_effective_memory_config(None, env=ENV, reader=read_many)
        records["prompt_token_config"] = record({"max_total": 7373, "system": 720, "persona": 1080,
            "character_knowledge": 600, "relationship": 360, "memory": 700, "emotion": 270,
            "time_activity": 80, "recent_chat": 1800, "user_nickname": 50, "user_input": 900}, 9)
        second = await m.resolve_effective_memory_config(None, env=ENV, reader=read_many)
        self.assertEqual(first.prompt["memory"], 4096)
        self.assertEqual(second.prompt["memory"], 700)
        self.assertEqual(first.versions["prompt_token_config"]["source"], "default")
        self.assertEqual(first.target_fingerprint, hashlib.sha256(f"https://cluster.example.test/v1/collections/{EXPECTED_COLLECTION}".encode()).hexdigest())
        self.assertEqual(second.versions["prompt_token_config"]["version"], 9)
        with self.assertRaises(TypeError):
            first.retrieval["routes"]["cg"]["dense_top_k"] = 1
        rendered = json.dumps(second.public()) + repr(second)
        for secret in ("vector-secret-marker", "embedding-secret-marker", "rerank-secret-marker"):
            self.assertNotIn(secret, rendered)

    async def test_database_failure_is_unavailable_instead_of_env_success_or_raw_error(self):
        m = module("memory_effective_config")

        async def unavailable(*args):
            raise RuntimeError("database-secret-marker")

        for operation in [lambda: m.resolve_effective_memory_config(None, env=ENV, reader=unavailable), lambda: m.resolve_provider(None, "dashvector", env=ENV, reader=unavailable)]:
            with self.assertRaises(Exception) as caught:
                await operation()
            self.assertIsInstance(caught.exception, m.EffectiveConfigError)
            self.assertEqual(caught.exception.code, 20129)
            self.assertNotIn("database-secret-marker", str(caught.exception))

    async def test_published_legacy_routes_are_not_silently_defaulted(self):
        m = module("memory_effective_config")

        async def legacy(db, keys):
            values = {key: record() for key in keys}
            values["vector_retrieval_config"] = record({"top_k": 3, "threshold": 0.7}, 6)
            return values

        with self.assertRaises(m.EffectiveConfigError):
            await m.resolve_effective_memory_config(None, env=ENV, reader=legacy)


class ProviderRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_vector_get_reports_published_version_without_credential_fragments(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from backend.routers.admin import memory_mgmt
        from backend.database import get_db
        from backend.utils.admin_auth import get_current_admin

        app = FastAPI()
        app.include_router(memory_mgmt.router, prefix="/api/admin")
        app.dependency_overrides[get_current_admin] = lambda: SimpleNamespace(id=1, role="super_admin")
        app.dependency_overrides[get_db] = lambda: None
        raw = {**ENV["dashvector"], "dimension": 1024, "dtype": "FLOAT", "metric": "dotproduct", "top_k": 17}
        with patch.object(memory_mgmt, "provider_record", AsyncMock(return_value=record(raw, 7)), create=True), patch.object(memory_mgmt, "load_environment", return_value=ENV, create=True), patch.object(memory_mgmt.admin_config_service, "get_active_config", AsyncMock(return_value=raw)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/admin/vector-db-config")
                body = response.json()
        self.assertEqual(body["code"], 0)
        self.assertEqual(body["data"].get("version"), 7)
        self.assertEqual(body["data"]["legacy"], {"top_k": 17})
        self.assertEqual(body["data"]["api_key_masked"], "[REDACTED]")
        self.assertNotIn("vector-secret-marker", response.text)

    async def test_third_party_short_secret_and_error_never_echo_credentials(self):
        from backend.routers.admin import system_monitor
        self.assertEqual(system_monitor._mask_sensitive({"api_key": "abc"}), {"api_key": "[REDACTED]"})
        with patch.object(system_monitor, "_test_doubao", AsyncMock(side_effect=RuntimeError("provider-secret-marker"))):
            with self.assertLogs(system_monitor.logger, level="WARNING") as logs:
                result = await system_monitor._do_test_connection("doubao", {})
        self.assertFalse(result["connected"])
        self.assertNotIn("provider-secret-marker", json.dumps(result) + " ".join(logs.output))


class ProviderApiIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
        from backend.database import Base, get_db
        from backend.models.admin_config import AdminConfig
        from backend.models.admin_operation_log import AdminOperationLog
        from backend.models.memory_config import MemoryConfigHead, MemoryConfigPublish
        from backend.routers.admin import memory_mgmt, system_monitor
        from backend.utils.admin_auth import get_current_admin

        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[AdminConfig.__table__, AdminOperationLog.__table__, MemoryConfigHead.__table__, MemoryConfigPublish.__table__]))
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async def db_dependency():
            async with self.sessions() as db:
                yield db

        self.actor = SimpleNamespace(id=1, role="super_admin")
        app = FastAPI()
        app.include_router(memory_mgmt.router, prefix="/api/admin")
        app.include_router(system_monitor.router, prefix="/api/admin")
        app.dependency_overrides[get_current_admin] = lambda: self.actor
        app.dependency_overrides[get_db] = db_dependency
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.env = {key: dict(value) for key, value in ENV.items()}
        self.calls = []

        async def probe(config):
            self.calls.append((config.service, config.endpoint, config.credential.reveal()))
            return {"connected": True, "latency_ms": 1, "error": "", "reason": None}

        cache = AsyncMock()
        cache.get.return_value = json.dumps({"services": [{"name": "DashVector（向量检索）"}, {"name": "Embedding（阿里云）"}]})
        self.patches = [
            patch.dict(os.environ, {"ADMIN_JWT_SECRET": "isolated-publication-test-key-only-123456"}),
            patch("backend.services.memory_effective_config.load_environment", lambda: self.env),
            patch.object(memory_mgmt, "load_environment", lambda: self.env),
            patch.object(system_monitor, "load_environment", lambda: self.env),
            patch("backend.services.memory_provider_service.probe_provider", probe),
            patch.object(memory_mgmt, "probe_provider", probe),
            patch.object(system_monitor, "probe_provider", probe),
            patch("backend.redis_client.get_redis", AsyncMock(return_value=cache)),
            patch.object(system_monitor, "get_redis", AsyncMock(return_value=cache)),
        ]
        for patcher in self.patches:
            patcher.start()

    async def asyncTearDown(self):
        await self.client.aclose()
        for patcher in reversed(self.patches):
            patcher.stop()
        await self.engine.dispose()

    async def test_all_five_roles_preserve_distinct_entry_permissions(self):
        for role, vector_read, third_read, vector_write, third_write in [
            ("super_admin", True, True, True, True), ("ai_trainer", True, False, True, False),
            ("tech_ops", False, True, False, True), ("ops_admin", False, False, False, False),
            ("observer", True, True, False, False),
        ]:
            self.actor.role = role
            for path, allowed in [("/vector-db-config", vector_read), ("/third-party/status", third_read)]:
                response = await self.client.get("/api/admin" + path)
                self.assertEqual(response.status_code, 200 if allowed else 403, (role, path))
                if allowed:
                    self.assertEqual(response.json()["code"], 0)
                    self.assertNotIn("secret-marker", response.text)
                    if role == "observer" and path == "/vector-db-config":
                        self.assertNotIn("api_key_masked", response.json()["data"])
            for path, allowed in [("/vector-db-config/test-connection", vector_write), ("/third-party/embedding/test-connection", third_write)]:
                response = await self.client.post("/api/admin" + path, json={})
                self.assertEqual(response.status_code, 200 if allowed else 403, (role, path))

    async def test_two_entries_publish_one_head_and_blank_key_retains_current_credential(self):
        from backend.services.memory_config_publication import get_or_create_publish_id, read
        first = await self.client.put("/api/admin/vector-db-config", headers={"Idempotency-Key": get_or_create_publish_id()}, json={"collection_name": EXPECTED_COLLECTION, "api_key": "new-secret-marker"})
        self.assertEqual(first.json()["data"]["commit_state"], "committed", first.text)
        self.assertEqual(first.json()["data"]["committed_version"], 1)
        second = await self.client.put("/api/admin/third-party/dashvector/config", headers={"Idempotency-Key": get_or_create_publish_id()}, json={"collection": EXPECTED_COLLECTION, "api_key": ""})
        self.assertEqual(second.json()["data"]["committed_version"], 2, second.text)
        vector = (await self.client.get("/api/admin/vector-db-config")).json()["data"]
        third = (await self.client.get("/api/admin/third-party/status")).json()["data"]
        target = next(item for item in third["services"] if item["service_key"] == "dashvector")
        self.assertEqual(vector["version"], target["version"])
        self.assertEqual(vector["version"], 2)
        self.assertEqual(vector["collection_name"], EXPECTED_COLLECTION)
        async with self.sessions() as db:
            self.assertEqual((await read(db, "vector_db_config"))["raw"]["api_key"], "new-secret-marker")
        self.assertEqual([call[2] for call in self.calls], ["new-secret-marker", "new-secret-marker"])
        self.assertNotIn("new-secret-marker", first.text + second.text + json.dumps(vector) + json.dumps(third))

    async def test_missing_key_invalid_header_and_cross_cluster_cannot_publish(self):
        from sqlalchemy import func, select
        from backend.models.admin_config import AdminConfig
        from backend.services.memory_config_publication import get_or_create_publish_id
        for path in ["/vector-db-config", "/third-party/dashvector/config"]:
            invalid = await self.client.put("/api/admin" + path, headers={"Idempotency-Key": "not-a-valid-id"}, json={"api_key": ""})
            self.assertEqual(invalid.status_code, 422)
        self.env["dashvector"]["api_key"] = ""
        missing = await self.client.put("/api/admin/vector-db-config", headers={"Idempotency-Key": get_or_create_publish_id()}, json={"collection_name": EXPECTED_COLLECTION})
        self.assertEqual(missing.json()["data"]["commit_state"], "rejected", missing.text)
        self.env["dashvector"]["api_key"] = "vector-secret-marker"
        wrong = await self.client.put("/api/admin/third-party/dashvector/config", headers={"Idempotency-Key": get_or_create_publish_id()}, json={"endpoint": "https://unapproved.example.test"})
        self.assertEqual(wrong.json()["data"]["commit_state"], "rejected", wrong.text)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count()).select_from(AdminConfig)), 0)
        self.assertEqual(self.calls, [])

    async def test_malformed_secret_field_does_not_echo_validation_input(self):
        for endpoint in ["/vector-db-config", "/vector-db-config/test-connection"]:
            method = self.client.put if endpoint == "/vector-db-config" else self.client.post
            response = await method("/api/admin" + endpoint, json={"api_key": ["malformed-secret-marker"]})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("malformed-secret-marker", response.text)


if __name__ == "__main__":
    unittest.main()
