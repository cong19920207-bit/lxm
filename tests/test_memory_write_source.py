"""Last-writer metadata follows content without changing embedding or IDs."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.services.vector_memory_write_service import upsert_user_memory
from backend.services import admin_memory_write_service, user_vector_memory_service as admin
from backend.services.memory_write_source import collect_source_observations
from backend.utils.character_knowledge_validate import build_doc_id
from tests.chat_voice_memory_support import memory_store

KEY = "旅行-计划-日本"
VALUE = "下月去日本"


async def write(store, source="voice", user=7):
    return await upsert_user_memory(memory_type="user", user_id=user, key=KEY, value=VALUE,
                                    writer=store.writer, last_write_source=source)


@pytest.mark.asyncio
async def test_shared_writer_source_is_metadata_only(memory_store):
    first = await write(memory_store)
    second = await write(memory_store, "text")
    assert first == second == build_doc_id("user", KEY, 7)
    assert memory_store.embedded == [VALUE, VALUE]
    a, b = memory_store.remote.calls
    assert a["fields"].pop("last_write_source") == "voice"
    assert b["fields"].pop("last_write_source") == "text"
    for row in (a, b):
        row["fields"] = {k: v for k, v in row["fields"].items() if not k.startswith("mr_")}
    assert a == b
    assert second.receipt["generation"] == first.receipt["generation"] + 1


@pytest.mark.asyncio
async def test_admin_edits_replace_source_with_admin(memory_store, monkeypatch):
    doc = await write(memory_store)
    monkeypatch.setattr(admin_memory_write_service, "frozen_writer", AsyncMock(return_value=memory_store.writer))
    result = await admin.user_vector_memory_service.update_entry("user", 7, str(doc), "明年去日本", actor_id=8)
    assert "data" in result
    assert [d["fields"]["last_write_source"] for d in memory_store.remote.calls] == ["voice", "admin"]


@pytest.mark.asyncio
async def test_text_two_user_routes_and_global_routes_unchanged(memory_store):
    from backend.services import memory_llm_service as text
    from tests.test_step6_vector_upsert import TestUpsertStep6Vectors
    output = TestUpsertStep6Vectors._make_output(**{name: KEY + "：" + VALUE for name in (
        "UserSettings", "CharacterPrivateSettings", "CharacterPublicSettings", "CharacterKnowledges")})
    report = await text.upsert_step6_vectors(output, 7, writer=memory_store.writer)
    assert sum(report["counts"].values()) == len(memory_store.remote.calls) == 4
    for row in memory_store.remote.calls:
        fields = row["fields"]
        assert fields["last_write_source"] == "text"
        assert fields["user_id"] == (7 if fields["type"] in {"user", "character_private"} else 0)


def previous(source):
    return SimpleNamespace(status="found", document={"fields": {"last_write_source": source}})


@pytest.mark.asyncio
@pytest.mark.parametrize("old", ["voice", "text", "admin", None, "invalid", []])
async def test_prewrite_observation_and_legacy_unknown(old, memory_store):
    memory_store.remote.fetch = AsyncMock(return_value=previous(old))
    with collect_source_observations() as observations:
        await write(memory_store)
    assert observations == [old if isinstance(old, str) and old in {"voice", "text", "admin"} else "unknown"]


@pytest.mark.asyncio
async def test_read_failure_does_not_fail_write_and_failed_write_has_no_observation(memory_store):
    memory_store.remote.fetch = AsyncMock(side_effect=RuntimeError("offline"))
    with collect_source_observations() as observations:
        await write(memory_store)
    assert observations == ["unknown"]
    memory_store.remote.status = "rejected"
    with collect_source_observations() as observations:
        with pytest.raises(RuntimeError, match="memory_vector_write_failed"):
            await write(memory_store)
    assert observations == []


@pytest.mark.asyncio
async def test_stalled_source_read_is_bounded_and_cancellation_propagates(memory_store):
    async def stalled(*args):
        await asyncio.Event().wait()
    memory_store.remote.fetch = AsyncMock(side_effect=stalled)
    with collect_source_observations() as observations:
        await asyncio.wait_for(write(memory_store), .8)
    assert observations == ["unknown"]
    memory_store.remote.fetch.side_effect = asyncio.CancelledError
    with collect_source_observations():
        with pytest.raises(asyncio.CancelledError):
            await write(memory_store)
    assert len(memory_store.remote.calls) == 1


@pytest.mark.asyncio
async def test_concurrent_observations_are_task_local(memory_store):
    async def fetch(partition, doc):
        await asyncio.sleep(0)
        return previous("text" if doc == build_doc_id("user", KEY, 7) else "admin")
    memory_store.remote.fetch = fetch
    async def observe(user):
        with collect_source_observations() as observations:
            await write(memory_store, user=user)
        return observations
    assert await asyncio.gather(observe(7), observe(8)) == [["text"], ["admin"]]


def test_recall_rank_ignores_last_writer_metadata():
    from tests.test_realtime_voice_step030_recall import api
    rows=[dict(id='a',content='a',score=.8,fields={'quality':.9,'last_write_source':'voice'}),
          dict(id='b',content='b',score=.8,fields={'quality':.9,'last_write_source':'text'})]
    before=api().rank_results(rows,limit=3,threshold=.7)
    rows[0]['fields']['last_write_source']='text'
    rows[1]['fields']['last_write_source']='voice'
    assert api().rank_results(rows,limit=3,threshold=.7)==before


@pytest.mark.asyncio
async def test_source_roundtrip_on_actual_vector_client_transport(memory_store):
    import json
    import httpx
    from backend.services.memory_effective_config import TARGET_COLLECTION, provider_from_record
    from backend.utils.memory_vector_client import MemoryVectorClient
    doc = build_doc_id("user", KEY, 7)
    docs = {doc: {"id": doc, "fields": {"content": KEY + "：原内容", "last_write_source": "text"}}}

    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"code": 0, "output": docs})
        assert request.url.path == f"/v1/collections/{TARGET_COLLECTION}/docs/upsert"
        for row in json.loads(request.content)["docs"]:
            docs[row["id"]] = row
        return httpx.Response(200, json={"code": 0, "message": "success"})

    env = {"dashvector": {"endpoint": "https://vector.example.test", "api_key": "test-only",
                          "collection_name": TARGET_COLLECTION}}
    cfg = provider_from_record("dashvector", {"raw": None, "version": 0, "revision": 0, "source": "never_published"}, env)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        client = MemoryVectorClient(cfg, client=http)
        memory_store.writer.mutations.remote = client
        with collect_source_observations() as observations:
            await write(memory_store)
        fetched = await client.fetch("default", doc)
        assert observations == ["text"]
        assert fetched.document["fields"]["last_write_source"] == "voice"
        assert fetched.document["fields"]["content"] == KEY + "：" + VALUE
        assert len(docs) == 1
