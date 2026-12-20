"""M11 复核终端证据边界。仅在临时库使用合成的操作人和验收结果。"""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend.services import chat_voice_acceptance as acceptance
from backend.services.chat_voice_capabilities import Scope, decide, load_published
from tests.chat_voice_admin_support import AdminOperationLog, svc, provide_proofs, row
from tests.test_chat_voice_admin import studio, post, settings, credentials, CONTEXT

pytestmark = pytest.mark.asyncio
TERMINAL = "desktop_chrome"
ACTOR = SimpleNamespace(id=5, username="review", role="tech_ops", is_active=True, is_locked=False)


async def register(db, side, *, actor=ACTOR, target=None, scope=Scope(mode="all"), checks=None, styles=frozenset()):
    expected = target or await acceptance.target(db,TERMINAL,side)
    await acceptance.register(db,actor,expected,report_sha256=svc.digest(["fixture",side]),
                              checks=acceptance.REQUIRED[side] if checks is None else checks,
                              scope=scope,styles=styles)


async def test_service_keys_alone_are_not_terminal_evidence(studio):
    client, maker = studio
    await provide_proofs(maker, terminals=[])
    async with maker.begin() as db:
        pub = (await svc.state(db)).candidate
        keys = {side:svc.service_key(pub,side) for side in svc.SIDES}
        await svc.record(db, "chat_voice_terminal_test_"+TERMINAL, dict(keys, private_recording=True), "fixture")
    await post(client, "draft", config=settings())
    result = await post(client, "test", revision=1)
    assert not result["passed"] and len(result["missing"])==2
    await post(client, "publish", 20022, revision=1, confirm="CONFIRM")


async def test_new_prompt_does_not_reuse_prior_reply_review_or_close_recording(studio):
    client, maker = studio
    await provide_proofs(maker)
    await post(client, "draft", config=settings())
    assert (await post(client, "test", revision=1))["passed"]
    async with maker.begin() as db:
        db.add(row("step5_system_prompt", 3, {"content":"fixture"}))
    await post(client, "publish", 20022, revision=1, confirm="CONFIRM")
    result = await post(client,"test",revision=1)
    assert len(result["missing"])==1 and ".reply " in result["missing"][0]


@pytest.mark.parametrize("side,missing", [
    ("recording","gateway"), ("recording","private_recording"), ("recording","owner_playback"),
    ("reply","verbatim"), ("reply","model_review"), ("reply","standard"),
    ("reply","device"), ("reply","hard_rules"), ("reply","timing"), ("reply","rollback"),
])
async def test_one_missing_check_prevents_activation(studio,side,missing):
    client,maker = studio
    await provide_proofs(maker,terminals=[])
    async with maker.begin() as db:
        with pytest.raises(svc.Invalid):
            await register(db,side,checks=acceptance.REQUIRED[side]-{missing})
    await post(client,"draft",config=settings(side=="recording",side=="reply"))
    assert not (await post(client,"test",revision=1))["passed"]


@pytest.mark.parametrize("role", ["observer","ai_trainer","ops_admin"])
async def test_cannot_register_as_non_writer(studio,role):
    client, maker = studio
    await provide_proofs(maker,terminals=[])
    async with maker.begin() as db:
        actor=SimpleNamespace(id=2,username="test",role=role,is_active=True,is_locked=False)
        with pytest.raises(svc.Invalid):
            await register(db,"recording",actor=actor)
        assert not await db.scalar(select(AdminOperationLog))


async def test_only_reviewed_scope_can_publish_and_old_report_cannot_reverse_revocation(studio):
    client, maker = studio
    await provide_proofs(maker,terminals=[])
    async with maker.begin() as db:
        await register(db,"recording",scope=Scope(mode="accounts",accounts=(1,)))
        await register(db,"reply")
    await post(client,"draft",config=settings())
    assert (await post(client,"test",revision=1))["passed"]
    await post(client,"publish",revision=1,confirm="CONFIRM")
    wider = settings()
    wider["terminals"][TERMINAL]["recording"]={"mode":"all"}
    await post(client,"draft",version=1,config=wider)
    assert not (await post(client,"test",version=1,revision=1))["passed"]
    async with maker.begin() as db:
        old=await acceptance.target(db,TERMINAL,"recording")
        await register(db,"recording",scope=Scope(),checks=set())
        with pytest.raises(svc.Invalid):
            await register(db,"recording",target=old)
    pub=await load_published("test",maker)
    async with maker() as db:
        current=decide(pub,CONTEXT,await svc.verification(db,pub,TERMINAL))
        assert not current.can_record and current.can_reply and pub.version==1
        logs=(await db.scalars(select(AdminOperationLog).where(AdminOperationLog.action=="terminal_review"))).all()
        assert len(logs)==3 and all("test-credential" not in r.after_value and "chat_voice_proof" not in r.after_value for r in logs)


@pytest.mark.parametrize("style", ["gentle","comforting","happy","playful","cute","shy","sleepy"])
async def test_blind_service_success_alone_cannot_enable_a_style(studio,style):
    client, maker = studio
    await provide_proofs(maker,terminals=[])
    async with maker.begin() as db:
        pub=(await svc.state(db)).candidate
        await svc.record(db,svc.service_key(pub,"reply"),dict(standard=True,styles={style:True}),"fixture")
        await register(db,"reply")
    await post(client,"draft",config=settings(False,True)|{"enhancements":[style]})
    blocked=await post(client,"test",revision=1)
    assert not blocked["passed"] and any("enhancements."+style in e for e in blocked["missing"])
    async with maker.begin() as db:
        await register(db,"reply",styles={style})
    assert (await post(client,"test",revision=1))["passed"]
    await post(client,"publish",revision=1,confirm="CONFIRM")
    pub=await load_published("test",maker)
    async with maker.begin() as db:
        assert decide(pub,CONTEXT,await svc.verification(db,pub,TERMINAL)).styles=={style}
        await register(db,"reply")
        caps=decide(pub,CONTEXT,await svc.verification(db,pub,TERMINAL))
        assert caps.can_reply and not caps.styles
        other=replace(CONTEXT, terminal="wechat")
        assert not decide(pub,other,await svc.verification(db,pub,"wechat")).can_reply


async def test_retesting_one_style_preserves_standard_and_does_not_restore_revoked_coverage(studio):
    client, maker = studio
    await provide_proofs(maker,terminals=[TERMINAL])
    await post(client,"draft",config=settings()|{"enhancements":["gentle"]})
    assert (await post(client,"test",revision=1))["passed"]
    await post(client,"publish",revision=1,confirm="CONFIRM")
    pub=await load_published("test",maker)
    async with maker.begin() as db:
        async def compare(standard,gentle):
            await svc.record(db,svc.service_key(pub,"reply"),
                             dict(standard=standard,styles={"gentle":gentle}),"fixture")
            return decide(pub,CONTEXT,await svc.verification(db,pub,TERMINAL))
        assert (await compare(True,True)).styles=={"gentle"}
        for ok in (False,True):
            caps=await compare(True,ok)
            assert caps.can_record and caps.can_reply and not caps.styles
        for ok in (False,True):
            caps=await compare(ok,False)
            assert caps.can_record and not caps.can_reply


async def test_revoked_proof_for_one_terminal_cannot_be_reused_by_another(studio):
    client, maker = studio
    await provide_proofs(maker,terminals=[TERMINAL])
    async with maker.begin() as db:
        proof = await svc.read_proof(db,acceptance.device_key("test",TERMINAL))
        await svc.record(db,acceptance.device_key("test","wechat"),proof,"fixture")
    trial=settings()
    trial["terminals"]["wechat"]=trial["terminals"].pop(TERMINAL)
    await post(client,"draft",config=trial)
    result=await post(client,"test",revision=1)
    assert not result["passed"] and len(result["missing"])==2
