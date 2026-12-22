"""STEP-016 使用受控模型原文，纯函数不得增加任何外部调用。"""
import json
from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.services.chat_memory_pipeline import call_main_model
from backend.services.chat_voice_origin import MessageOrigin
from backend.services.chat_voice_prompt import EXAMPLE
from backend.services.chat_voice_reply import (inspect_reply, permit, Requirement, Targets, verify_requirement)
from backend.services.chat_voice_context import VoicePlan, TurnInput, TurnVoice
from backend.services.chat_voice_targets import match_targets, target_text
from backend.services.chat_voice_capabilities import Capabilities
from backend.services.llm_service import parse_step5_output
from backend.services.chat_completed_history import HistoryMessage


def plan(*bodies, inherited=None, history=(), channel="h5", fact_check=False, voice_consistency=False):
    inputs = []
    for order,body in enumerate(bodies,1):
        mid = 200+order
        orig = MessageOrigin(1,mid,order,datetime(2026,12,19,2,order),channel,
            "h5_interactive" if channel=="h5" else "open_key_only",str(order),"g",True,sha256(body.encode()).digest())
        inputs.append(TurnInput(mid,body,"text",orig))
    return VoicePlan(TurnVoice("g","send",channel,"",tuple(inputs),inherited,None,None,
                               Capabilities(1,None,None),templates={"fact_check_enabled":fact_check,
                               "voice_consistency_enabled":voice_consistency}),tuple(history))


def response(*texts,remove=(),**values):
    raw = {**EXAMPLE, **values}
    if texts:
        raw["messages"] = [dict(type="text",content=t) for t in texts]
    for k in remove:
        raw.pop(k,None)
    return json.dumps(raw,ensure_ascii=False)


def verdict(checked,kind="auto",*,reason=None,restricted=False,safe=True,targets=Targets(),**kw):
    proof = kind if isinstance(kind,Requirement) else Requirement(kind)
    return permit(checked,proof,targets,capability=Capabilities(1,None,reason),
                  restricted=restricted,safe=safe,**kw)


def test_business_parser_preserved_and_nested_code_handled():
    raw = response("你好",knowledge_expand=" 是 ",future=None,relation_change=None)
    item = inspect_reply(raw)
    assert item.business==parse_step5_output(raw)
    assert item.business.relation_change.delta==0 and item.business.knowledge_expand=="是"
    body = '正文包含 {"a":{"b":3}}'
    assert inspect_reply(response(body)).business.messages[0].content==body
    assert inspect_reply(response(*["甲"]*6)).business.messages[5].content=="甲"
    assert verdict(inspect_reply(response(*["甲"]*6))).reason=="invalid_structure"


@pytest.mark.parametrize("raw",["", "[]", "null", "前缀"+response(), response("","后面正常"),
    response(messages=[dict(type="voice",content="好")]), response(messages=[None]),
    response(messages=[{"type":"text","content":24}]), response(messages=[]),
    response().replace('"type": "text"','"type":"voice","type":"text"')])
def test_invalid_business_never_delivers(raw):
    item = inspect_reply(raw)
    assert item.business is None and verdict(item,reason="reply_closed").route=="failed"


@pytest.mark.parametrize("raw",[
    response(voice_id="fake"), response(tool_calls=[]),response(audio_url="https://fake.invalid"),
    response(messages=[dict(type="text",content="你好",tool="new")]),
    response().replace('"reply_mode":','"reply_mode":"text","reply_mode":'),
    response(reply_mode="unknown")])
def test_unsafe_fields_do_not_authorize_voice(raw):
    checked = inspect_reply(raw)
    assert checked.business and checked.issues
    assert verdict(checked).route=="text"
    assert verdict(checked,"voice_only").route=="status"
    assert "fake" not in str(checked.audit()) and "你好" not in str(checked.audit())


@pytest.mark.parametrize("value",["missing",None,0,"false",[],{}])
def test_missing_null_and_wrong_type_processing(value):
    checked = inspect_reply(response(remove=("need_voice_processing",)) if value=="missing"
                             else response(need_voice_processing=value))
    kind = "missing" if value=="missing" else ("null" if value is None else "invalid")
    assert "need_voice_processing:"+kind in checked.issues
    assert verdict(checked).route=="text" and verdict(checked,"voice_only").retry
    assert verdict(checked,"voice_only").route=="status"


@pytest.mark.parametrize("kind",["auto","prefer_voice","voice_only"])
@pytest.mark.parametrize("mode",["missing",None,"only_style","text"])
def test_not_selected(kind,mode):
    args = {"reply_mode":mode} if mode in (None,"text") else {}
    remove = ["need_voice_processing"]
    if not args:
        remove.append("reply_mode")
    if mode!="only_style":
        remove.append("speech_style")
    item = inspect_reply(response(remove=remove,voice_request=kind,**args))
    allowed = verdict(item,kind)
    assert allowed.route==("status" if kind=="voice_only" else "text")
    assert allowed.retry==(kind=="voice_only")
    assert verdict(item,kind,reason="reply_closed").route==("text" if kind=="auto" else "d3")


def test_four_routes_and_vetoes():
    voice = inspect_reply(response())
    assert verdict(voice).route=="process" and verdict(voice).style=="happy"
    direct = inspect_reply(response(need_voice_processing=False,speech_style="bad"))
    assert verdict(direct).route=="direct" and verdict(direct).style=="natural"
    assert verdict(voice,restricted=True).route=="text"
    assert verdict(voice,"voice_only",restricted=True).reason=="conflict"
    assert verdict(voice,reason="reply_closed").route=="d3"
    assert verdict(voice,budget_closed=True).route=="d3"
    assert verdict(voice,"voice_only",safe=False,reason="reply_closed").reason=="content_blocked"
    assert not verdict(voice,"conflict",reason="reply_closed").retry
    for recoverable in (False,True):
        missing = verdict(voice,Requirement(recoverable=recoverable),reason="reply_closed")
        assert missing.route=="status" and missing.retry==recoverable
    assert verdict(voice,Requirement(text_allowed=True),reason="reply_closed").route=="text"
    link = inspect_reply(response("去 https://example.org", need_voice_processing=False))
    assert verdict(link).reason=="not_readable"
    assert verdict(link,"voice_only").retry
    assert not verdict(link,Requirement("voice_only",requires_text=True)).retry


@pytest.mark.parametrize("value",[None,0,"missing","bad_value"])
def test_independent_text_proof_does_not_invent_request_or_degradation(value):
    item = inspect_reply(response(remove=["voice_request"]) if value=="missing" else response(voice_request=value))
    proof = verify_requirement(plan("这条请打字"),item)
    assert proof.voice_request=="text_only" and proof.independent and proof.refs==((201,0,5),)
    assert verdict(item,proof,reason="reply_closed").route=="text"
    assert item.fields.get("voice_request","missing")==value
    if value=="bad_value":
        assert ["voice_request",value] in item.audit()["model"]
    assert verify_requirement(plan("今天好吗"),item).voice_request=="unknown"


def test_order_and_quotation():
    auto = inspect_reply(response(voice_request="auto"))
    a = verify_requirement(plan("只发语音","说声晚安"),auto)
    assert a.voice_request=="voice_only" and a.refs[0][0]==201
    b = verify_requirement(plan("只发语音","说声晚安","算了打字吧",inherited=a.record()),auto)
    assert b.voice_request=="text_only" and b.refs[0][0]==203
    assert verify_requirement(plan("这条请打字","只发语音"),auto).voice_request=="voice_only"
    assert verify_requirement(plan("只发语音且必须给可复制代码"),auto).voice_request=="conflict"
    for words in ("她让我发语音","开会不方便打字","用语音读『不要发语音』","她说，别发语音","语音也可以"):
        assert verify_requirement(plan(words),auto).voice_request=="auto"
    spoken = verify_requirement(plan("只发语音说声晚安",channel="open"),auto)
    assert verdict(auto,spoken,reason="unsupported_channel").route=="d3"


def test_linked_targets_prove_the_content_not_only_the_position():
    source = plan("用语音说早安和晚安")
    first = dict(message_id=201,span=[4,6],kind="requested",draft_positions=[1])
    second = dict(first,span=[7,9])
    def check(ts,*texts):
        return match_targets(source,inspect_reply(response(*texts,voice_targets=ts)))
    both = check([first,second],"早安，晚安")
    assert both.status=="verified" and [m.ref for m in both.items]==["t1","t2"]
    assert all(m.matched for m in both.items)
    assert check([first],"早安，晚安").status=="unverified"
    assert check([first,second],"早安，午安").status=="unverified"
    assert check([second,first],"早安，晚安").status=="unverified"
    for invalid in ([0],[False],[1,1],[3],[],["1"]):
        assert check([dict(first,draft_positions=invalid),second],"早安，晚安").status=="unverified"
    split = dict(first, draft_positions=[1,2])
    assert check([split,dict(second,draft_positions=[3])],"早","安","晚安").status=="verified"


def test_verbatim_sources_distinct_from_current_actions():
    source = plan("逐字读周三不去，再发链接")
    item = dict(message_id=201,span=[3,7],kind="verbatim",draft_positions=[1])
    check = lambda p,t,text: match_targets(p,inspect_reply(response(text,voice_targets=[t])))
    assert check(source,item,"周三不去").status=="verified"
    assert check(source,item,"周三去").status=="verbatim_mismatch"
    assert check(source,dict(item,span=[3,5]),"周三").status=="unresolved"
    quote = "用语音读『不要发语音』"
    assert check(plan(quote),dict(item,span=[5,10]),"不要发语音").status=="verified"
    prev = HistoryMessage(301,"user","我周三不去。",datetime.utcnow(),1)
    words = "把我上一轮那句话原样读一遍"
    request = plan(words,history=(prev,))
    hist = dict(item,span=[0,len(words)],source_message_id=301,source_role="user",source_span=[0,6])
    resolved = check(request,hist,prev.content)
    assert target_text(request,resolved.items[0])==prev.content
    for changes in (dict(source_role="assistant"),dict(source_message_id=302),dict(source_span=[0,3]),
                    dict(source_status="unresolved")):
        assert check(request,{**hist,**changes},prev.content).status=="unresolved"
    assert check(plan(words),hist,prev.content).status=="unresolved"


@pytest.mark.asyncio
async def test_controlled_http_reply_blocks_untrusted_tool_and_preserves_legacy_path():
    for normal in (False,True):
        message = dict(content=response(),tool_calls=[{"name":"fake"}])
        client = SimpleNamespace(send=AsyncMock(return_value={"choices":[{"message":message}]}))
        result = SimpleNamespace(voice_plan=plan("你好") if normal else None)
        out = await call_main_model((result,None,client,0),"owner")
        assert client.send.await_count==1
        if normal:
            assert not verdict(out).voice and "unauthorized" in out.issues
        else:
            assert out==parse_step5_output(message["content"])
