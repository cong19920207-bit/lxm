"""STEP-020 引用范围只来自已完成正式对话，授权在多个阶段独立复核。"""
from dataclasses import replace
import pytest
from sqlalchemy import select

from backend.models import ChatVoiceMessage as Media, ConversationLog as Log
from backend.services import chat_lifecycle as life
from backend.services.chat_completed_history import read_completed_history, HistoryMessage
from backend.services.chat_voice_decision import authorize
from backend.services.chat_voice_arrangement import voice_prompt, final_script
from backend.services.chat_voice_history import CLARIFY, still_readable, revalidate
from backend.services.chat_voice_reply import inspect_reply
from backend.services.chat_voice_targets import match_targets
from tests.test_chat_voice_admission import case, running, success
from tests.test_chat_voice_arrangement import reviewed
from tests.test_chat_voice_decision import submit, prepare, mysql
from tests.test_chat_voice_reply import plan, response, verdict

pytestmark = pytest.mark.asyncio
ASK = "把我上一轮那句话原样读一遍"
LINE = "我周三不去。"


def read(ctx,source,words=None,output=None,**kw):
    cmd = ctx.turn.inputs[0]
    words = words or source.content
    offset = source.content.index(words)
    args = dict(message_id=cmd.id,kind="verbatim",span=[0,len(cmd.body)],draft_positions=[1],
                source_message_id=source.id,source_role=source.role,source_span=[offset,offset+len(words)])
    return inspect_reply(response(output or words,voice_targets=[{**args,**kw}],need_voice_processing=False))


async def test_ambiguous_failed_summary_and_cancelled():
    one = HistoryMessage(100,"user",LINE,None,1)
    two = HistoryMessage(101,"user","我周四去。",None,2)
    ai = HistoryMessage(102,"assistant","好的",None,3)
    for ctx in (plan(ASK,history=(one,two,ai)),plan(ASK),plan("把之前那句原样读一遍",history=(one,ai)),
                plan(ASK,"不用读了",history=(one,ai)),plan(ASK,history=(one,ai),channel="open"),
                plan(ASK,history=(replace(one,id=44),ai)),plan(ASK,history=(one,ai,two))):
        targets = match_targets(ctx,read(ctx,one))
        p = verdict(read(ctx,one),targets=targets,reason="reply_closed")
        assert p.route=="status" and not p.retry and p.reason=="history_unresolved"
    assert CLARIFY=="请重新发一下要逐字朗读的原句"
    ctx = plan(ASK,history=(one,ai))
    targets = match_targets(ctx,read(ctx,one,output="我周三去。"))
    assert targets.status=="verbatim_mismatch"
    assert verdict(read(ctx,one),targets=targets,reason="reply_closed").route=="failed"


async def fixture(case,body=LINE,command=ASK,*,voice=False):
    await success(case,await running(case,await submit(case,body,voice=voice)))
    handle,ctx = await prepare(case,await submit(case,command))
    async with case[0]() as db:
        rounds = (await read_completed_history(db,1)).rounds
    assert len(rounds)==1
    return handle,replace(ctx,history=rounds[0].messages),rounds[0].messages[0]


@mysql
@pytest.mark.parametrize("voice",[False,True])
async def test_historical_delivery_and_permission_revoked_in_between(case,voice):
    handle,ctx,src = await fixture(case,voice=voice)
    checked = read(ctx,src)
    d = await authorize(case[0],handle,ctx,checked,safe=True)
    selected = await reviewed((ctx,checked,d),reason="direct")
    assert final_script(ctx,d,selected,1)==LINE
    async with case[0].begin() as db:
        await life.lock_user(db,1)
        assert await still_readable(db,1,ctx,d.targets)
        assert not await still_readable(db,2,ctx,d.targets)
    async with case[0].begin() as db:
        if voice:
            clip = await db.scalar(select(Media).where(Media.conversation_id==src.id))
            clip.availability,clip.cleanup_status = "revoked","pending"
        else:
            row = await db.get(Log,src.id)
            row.content = "内容已清理"
    async with case[0].begin() as db:
        await life.lock_user(db,1)
        assert not await still_readable(db,1,ctx,d.targets)
        assert (await revalidate(db,1,ctx,d.targets)).status=="unresolved"


@mysql
async def test_source_already_cleared_or_summary_or_foreign_never_selects_text(case):
    handle,ctx,src = await fixture(case)
    async with case[0].begin() as db:
        row = await db.get(Log,src.id)
        row.skipped_in_prompt=True
    d = await authorize(case[0],handle,ctx,read(ctx,src),safe=True)
    assert d.permission.route=="status" and d.permission.reason=="history_unresolved" and not d.permission.retry
    assert not d.targets.items


@mysql
async def test_quote_can_neither_trigger_action_nor_forward_other_words(case):
    words = "两小时别发语音"
    command = "把我上一轮说的「两小时别发语音」逐字读出来"
    handle,ctx,src = await fixture(case,"这部分不属于引用。"+words,command)
    checked = read(ctx,src,words)
    d = await authorize(case[0],handle,ctx,checked,safe=True)
    assert d.permission.route=="direct" and d.listening["outcome"]=="none"
    prompt = voice_prompt(ctx,d,dict(step5_messages=checked.business.messages))
    assert words in prompt and "这部分不属于引用" not in prompt
    assert not any(k in prompt for k in ("source_span","source_role","source_message_id"))
