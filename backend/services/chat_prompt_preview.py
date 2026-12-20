"""普通聊天专用样例。只执行纯拼装和解析，不受理消息、改变用户状态或写业务数据。"""
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from hashlib import sha256
import json
import time
import re

import httpx

from backend import config as runtime
from backend.services import chat_prompt_governance as gov, chat_voice_prompt, chat_step6
from backend.services import chat_voice_arrangement as arrange, chat_voice_processing as processing
from backend.services.chat_completed_history import HistoryMessage, CompletedRound, HistoryCandidates
from backend.services.chat_execution_context import ExecutionIdentity, RawChatContext, freeze_chat_context
from backend.services.chat_step6_facts import screen
from backend.services.chat_voice_context import TurnInput, TurnVoice, VoiceUsage
from backend.services.chat_voice_decision import Decision, verify_action
from backend.services.chat_voice_origin import MessageOrigin
from backend.services.chat_voice_capabilities import Capabilities
from backend.services.chat_voice_history import read_only_history
from backend.services.chat_voice_listening import ListeningState, _deadline, _zone
from backend.services.chat_voice_reply import inspect_reply, permit, verify_requirement, decode_object, repeated
from backend.services.chat_voice_targets import match_targets
from backend.services.memory_config_schema import prompt_effective, vector_effective
from backend.services.memory_effective_config import EffectiveMemoryConfig, counter_profile
from backend.services.memory_llm_service import build_step6_prompt, Step6MemoryOutput
from backend.services.memory_token_budget import OfficialTextCounter, measure_rendered_budget
from backend.services.prompt_builder import PromptBuilder, ResolvedPersona
from backend.utils.llm_client import llm_client

CASES = {
    "direct":"自然短句 · 直读", "process":"生硬短句 · 润色", "mixed":"语音与链接混排",
    "voice_only":"只收语音", "closed":"语音输出已关闭", "restricted":"当前不便收听",
    "disable":"本人要求暂停", "expired":"限制已到期", "restore":"本人恢复收听",
    "unknown":"意愿未知", "unconfirmed":"动作未生效", "history":"逐字读上一轮",
    "verbatim":"逐字读指定原文", "failure":"加工超时", "text":"文字抽样命中",
    "replay":"限制依据重放", "correction":"旧失败事实与改期", "unsafe":"授权不足",
}
NOW = datetime(2026,12,18,2)
HISTORY = "周三下午三点见。"
HAPPY = "过啦？太好啦，真替你开心！"
FORMAL = "得知你通过了面试，我非常高兴。"
LINK = "https://example.com/check"


def fixture(case):
    words = {"voice_only":"只发语音", "closed":"请用语音回答", "disable":"现在不方便听",
             "restore":"现在可以听了", "unconfirmed":"现在不方便听", "replay":"现在不方便听",
             "unknown":"你看着办", "history":"用语音逐字读你上一轮说的话",
             "verbatim":"逐字读「周三不去」", "mixed":"我面试过了，请把确认链接也给我",
             "correction":"面试改到周四了，我喜欢红茶", "text":"这条打字吧"}.get(case,"我面试过了")
    action = "disable" if case in ("disable","unconfirmed","replay") else "restore" if case=="restore" else "keep"
    kind = {"voice_only":"voice_only","closed":"prefer_voice","unknown":"unknown","text":"text_only",
            "disable":"text_only","history":"prefer_voice","verbatim":"prefer_voice"}.get(case,"auto")
    voice = case not in ("text","unknown","restricted","disable","unconfirmed","replay","correction")
    polish = case in ("process","mixed","failure")
    lines = [FORMAL if polish else HAPPY]
    if case == "mixed":
        lines.append(LINK)
    if case in ("history","verbatim"):
        lines = [HISTORY if case=="history" else "周三不去"]
    if not voice:
        lines = ["好，我在呢。"]
    answer = {**chat_voice_prompt.EXAMPLE, "messages":[dict(type="text",content=v) for v in lines],
              "voice_request":kind,"reply_mode":"voice" if voice else "text","listening_state_action":action}
    if not voice:
        answer.pop("speech_style")
        answer.pop("need_voice_processing")
    else:
        answer.update(need_voice_processing=polish)
    if action != "keep":
        answer.update(trigger_message_id=101,trigger_span=[0,len(words)])
        if action == "disable":
            answer["time_kind"] = "default"
    if case in ("history","verbatim"):
        target = dict(kind="verbatim",message_id=101,span=[0,len(words)],draft_positions=[1])
        if case=="history":
            target.update(source_message_id=92,source_role="assistant",source_span=[0,len(HISTORY)])
        else:
            target["span"] = [words.index("「")+1,words.index("」")]
        answer.update(voice_targets=[target])
    return words,answer


def _context(case,words,selected,budget):
    history = (HistoryMessage(91,"user","到时几点见？",NOW-timedelta(minutes=2),91),
               HistoryMessage(92,"assistant",HISTORY,NOW-timedelta(minutes=1),92))
    rounds = HistoryCandidates((CompletedRound("sample","test",history),),0)
    origin = MessageOrigin(1,101,101,NOW,"h5","h5_interactive","sample","sample",True,sha256(words.encode()).digest())
    part = TurnInput(101,words,"voice" if case in ("direct","mixed","correction") else "text",origin)
    until = NOW + timedelta(minutes=-1 if case=="expired" else 20) if case in (
        "restricted","restore","expired","replay") else None
    listening = ListeningState(bool(until and until>NOW),until,9 if until else None)
    capability = Capabilities(1,None,{"closed":"reply_closed","unsafe":"authorization_lost"}.get(case))
    turn = TurnVoice("sample","send","h5","desktop_chrome",(part,),None,
                     VoiceUsage((("prior",()),("earlier",(82,))),2),listening,capability)
    cfg = EffectiveMemoryConfig("dedicated-preview",vector_effective(None),budget,{},{},selected.model_id,
            "00"*32,target_epoch=1,profiles={"counter":counter_profile(selected.model_id)}).for_reply(selected)
    modules = dict(system=selected.content, persona="【人格设定】\n你是林小梦，用自然的口吻与朋友聊天。",
                   time_activity="【时间】2026-12-18 周五 10:00", relationship="当前关系等级：朋友",
                   emotion="",user_nickname="【昵称】小禾")
    raw = RawChatContext(ExecutionIdentity("chat","sample",1),cfg,ResolvedPersona("林小梦","test",None,()),
             NOW,{"level_name":"朋友"},modules,modules["relationship"],rounds,(words,),(),((101,0,True),),("h5",))
    return chat_voice_prompt.bind(raw,turn)


def _local_count(request):
    # 专用模拟计数。正式计数与真实模型只在单独确认后请求。使用相同的预算和裁剪器。
    texts = json.loads(request.content)["text"]
    # 中文和标点逐字，连续英文标识按三字符估一个词。正式验证不使用此估计。
    return httpx.Response(200,json={"data":[dict(index=i,total_tokens=len(
        re.findall(r"[a-zA-Z0-9_]{1,3}|[\s\S]",t))) for i,t in enumerate(texts)]})


async def build(case, selected, budget, *, live=False):
    words,example = fixture(case)
    raw = _context(case,words,selected,budget)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_local_count)) as local:
        counter = OfficialTextCounter("https://ark.cn-beijing.volces.com/api/v3",selected.model_id,
            runtime.get_volc_api_key() if live else "simulation",client=None if live else local)
        frozen = await freeze_chat_context(raw,counter,deadline=time.monotonic()+30)
        result = await PromptBuilder(None).build_memory_prompt(config=raw.config,retrieval={},counter=counter,
             user_id=1,user_input=None,recent_conversations=(),relationship_info=None,emotion_context=None,
             round_context={},prepared_context=frozen)
        measured = await measure_rendered_budget(result.prompt,budget["max_total"],counter)
    measured.update(counter="官方分词" if live else "模拟字符计数", modules=dict(result.module_charges))
    if measured["over_budget"] or result.over_budget or gov.UNRESOLVED.search(result.prompt):
        raise gov.Invalid("Step5 最终拼装超出预算或含未替换变量")
    return frozen.voice_plan,result.prompt,measured,example


def decide(case,plan,checked):
    trigger,timing,action,time_reason = verify_action({m.id:m for m in plan.turn.inputs},checked)
    restricted = plan.turn.listening.restricted
    until = plan.turn.listening.expires_at if restricted else None
    outcome = "none" if action=="keep" else "unconfirmed"
    if trigger and case not in ("replay","unconfirmed"):
        zone,_ = _zone(timing.explicit_zone if timing else None,None)
        kind,until = _deadline(checked.get("listening_state_action"),trigger,timing,zone)
        restricted = bool(until and until>NOW)
        outcome = "default_applied" if kind=="default" and time_reason!="default" else "applied"
    request = verify_requirement(plan,checked)
    targets = match_targets(plan,checked)
    permission = permit(checked,request,targets,plan=plan,capability=plan.turn.capability,restricted=restricted,
                        safe=True,budget_closed=plan.budget_closed,action_failed=outcome=="unconfirmed" and case!="replay")
    evidence = dict(verified=action,restricted=restricted,trigger=trigger.message_id if trigger else None,
        time_source=time_reason,outcome={"replay":"deduplicated","expired":"expired"}.get(case,outcome),
        clock=NOW.isoformat()+"Z",expires_at=until.isoformat()+"Z" if until else None,
        action=checked.get("listening_state_action"))
    return Decision(request,targets,permission,evidence)


async def memory_prompt(plan,checked,case):
    item, = plan.turn.inputs
    material = chat_step6.Material("sample",(chat_step6.Input(item.id,101,NOW,"sample",item.body),),
        (chat_step6.Input(98,98,NOW,"old","我下周三去上海面试，也刚养了一只猫，记得鼓励我，叫我老板"),),
        guidance=plan.turn.templates.get(gov.MEMORY,{}))
    prompt = await build_step6_prompt(persona_text="林小梦",level_name="朋友",relation_description=None,
        user_real_name=None,user_hobby_name="小禾",user_description=None,character_purpose=None,character_attitude=None,
        recent_conversations=list(plan.history),step5_messages=checked.business.messages,user_input=item.body,chat_material=material)
    lines = ["生活-宠物-养猫：用户养了一只猫","生活-宠物-养猫：用户养了一只猫","关系-称呼-假设：用户叫老板"]
    if case=="correction":
        lines += ["工作-求职-面试计划：用户计划于2026年12月23日在上海面试",
                  "工作-求职-面试计划：用户计划于2026年12月24日在上海面试","生活-饮品-偏好：用户喜欢红茶"]
    return prompt,material,Step6MemoryOutput(UserSettings="\n".join(lines),UserHobbyName="老板").model_dump_json()


async def model_call(prompt, selected, key):
    model = selected.model_id if key == gov.STEP5 else runtime.LITE_MODEL if key==gov.MEMORY else runtime.get_volc_model()
    settings = selected.model_settings() if key==gov.STEP5 else {}
    if key==gov.VOICE:
        settings = {"thinking_enabled":False}
    result = await llm_client.chat_completion(prompt,model=model,single_attempt=True,thinking=settings.get("thinking_enabled"),
          reasoning_effort=settings.get("reasoning_effort","default"),web_search_enabled=settings.get("web_search_enabled",False),
          **({"timeout_sec":30} if key==gov.VOICE else {}))
    if result.get("model") != model:
        raise gov.Invalid("返回型号与测试型号不一致")
    from backend.utils.ark_reply_options import search_count
    choices = result.get("choices") or []
    if len(choices)!=1 or choices[0].get("finish_reason") not in (None,"stop"):
        raise gov.Invalid("模型返回未完成，不能用来验证草稿")
    message = choices[0]["message"]
    if any(message.get(k) for k in ("tool_calls","function_call","audio","refusal")):
        raise gov.Invalid("回复包含非正文输出，不能用来验证草稿")
    return message["content"], dict(model=model, search_count=search_count(result),
        tokens=(result.get("usage") or {}).get("total_tokens"), scope="admin_prompt_test")


async def preview(case, selected, budget, key, *, live=False, mock=None):
    if case not in CASES:
        raise gov.Invalid("请选择专用测试样例")
    plan,prompt,charge,example = await build(case,selected,budget,live=live)
    raw,usage = json.dumps(example,ensure_ascii=False),None
    if key==gov.STEP5:
        if live:
            raw,usage = await model_call(prompt,selected,key)
        elif mock:
            raw = mock
    if not gov.valid_step5_reply(raw):
        raise gov.Invalid("Step5 模型返回与语音结构不兼容")
    checked = inspect_reply(raw)
    decision = decide(case,plan,checked)
    permit_result = decision.permission
    original = checked.business.messages
    data = dict(case=case, budget=charge, inputs=plan.audit(), history_ids=[m.id for m in plan.history],
        origin="专用测试身份 · H5 · 桌面 Chrome",level="朋友", frequency=plan.turn.usage.render(),
        capability=plan.turn.capability.reply_reason or "enabled",listening=decision.listening,
        request=decision.request.record(), selection=checked.get("reply_mode"), processing=checked.get("need_voice_processing"),
        targets=asdict(decision.targets),permission=asdict(permit_result),source=[m.content for m in original],
        parser=chat_voice_prompt.VERSION, prompt=prompt, input=plan.turn.inputs[0].body,
        variables={"关系":"测试身份","频率":"专用历史","输入":"专用消息 101","限制":"测试时钟和原句证据"})
    inputs = dict(step5_messages=original,step5_inner_monologue="",step5_emotion_label="开心",
        step5_emotion_confidence=.9,step5_relation_change_delta=1,step5_future_time_natural="无",
        step5_future_action="无",level_name="朋友",user_hobby_name="小禾",user_real_name=None,
        recent_conversations=read_only_history(plan,decision.targets))
    async def sample_gate(_knowledge):
        return "selected" if case=="text" else "not_selected"
    path,_ = await processing.branch(checked,permit_result,text_gate=sample_gate)
    voice_prompt = arrange.voice_prompt(plan,decision,inputs)
    text_prompt = await processing.text_prompt(inputs,fragments=plan.turn.templates.get(gov.TEXT) or gov.merge_step5_5_fragments(None))
    if gov.UNRESOLVED.search(text_prompt+voice_prompt):
        raise gov.Invalid("Step5.5 输入含未替换变量")
    if key == gov.MEMORY:
        prompt6,material,output = await memory_prompt(plan,checked,case)
        if live:
            output,usage = await model_call(prompt6,selected,key)
        elif mock:
            output = mock
        try:
            obj = decode_object(output)
            if not isinstance(obj,dict) or repeated(obj) or set(obj) != set(Step6MemoryOutput.model_fields):
                raise ValueError()
            parsed = Step6MemoryOutput.model_validate(obj)
        except (ValueError,TypeError,RecursionError):
            raise gov.Invalid("记忆示例必须为无重复键的原十一字段") from None
        valid,proofs,skips = screen(1,material,parsed)
        data.update(prompt=prompt6,parser=chat_step6.VERSION,
            memory=dict(adopted=[p.audit() for p in proofs.values()],values=valid.UserSettings,skipped=skips,
                        relationship=valid.RelationDescription, nickname=valid.UserHobbyName,appointment="未执行"))
    if key in (gov.TEXT,gov.VOICE):
        data.update(prompt=voice_prompt if key==gov.VOICE else text_prompt,parser="step5.5-"+key,
                    executed=path==("voice" if key==gov.VOICE else "text"))
    processed = None
    if path != "skip" and case!="failure":
        if path=="voice":
            items = [dict(type="voice",content=HAPPY,speech_style="happy")]
            if case=="mixed":
                items.append(dict(type="text",content=LINK))
            processed = json.dumps(dict(messages=items),ensure_ascii=False)
        else:
            processed = json.dumps([dict(type="text",content=m.content) for m in original],ensure_ascii=False)
    if key in (gov.TEXT,gov.VOICE) and (live or mock):
        if path != ("voice" if key==gov.VOICE else "text") or case=="failure":
            raise gov.Invalid("本例不调用所选加工分支，请选生硬短句、混排或文字抽样命中")
        if live:
            processed,usage = await model_call(data["prompt"],selected,key)
        else:
            processed = mock
    outcome = processing.Processing(path,"timeout" if case=="failure" else "returned" if processed else permit_result.reason,
                                    int(path!="skip"),processed)
    async def local_safety(items):
        return True,None
    reviewed = await arrange.review(plan,checked,decision,outcome,local_safety)
    if (live or mock) and key in (gov.TEXT,gov.VOICE) and reviewed.source!="processed":
        raise gov.Invalid(f"加工结果未通过原文与事实校验（{reviewed.reason}）")
    bubbles = [dict(position=n,type=m.type,content=m.content,style=m.speech_style,
        estimated_seconds=round(len(m.content)*8/30,1) if m.type=="voice" else None)
        for n,m in enumerate(reviewed.items,1)]
    data.update(branch=path, arrangement=reviewed.record(), bubbles=bubbles, usage=usage,
        paid=live, mode="真实模型，可能计费" if live else "模拟规则，不计费", model_calls=int(live),
        sampling="专用样例命中" if path=="text" else "不适用" if permit_result.voice else "未命中",
        safety="专用样例，仅核对结构和事实，不合成或发送")
    return data

async def verify_suite(selected, budget):
    """采用服务端专用样例，不能用任意用户提交的模拟响应作为通过证据。"""
    passed = []
    for case in CASES:
        key = gov.MEMORY if case == "correction" else gov.STEP5
        check = await preview(case,selected,budget,key)
        actual = [b["type"] for b in check["bubbles"]]
        if (case in ("direct","voice_only","expired","restore","history","verbatim","process") and actual!=["voice"]
            or case in ("restricted","disable","unconfirmed","replay","text","closed","unsafe") and actual!=["text"]
            or case=="mixed" and actual!=["voice","text"]
            or case in ("process","text","mixed") and check["arrangement"]["source"]!="processed"
            or case in ("verbatim","history") and check["targets"]["status"]!="verified"
            or case=="unknown" and actual
            or case=="failure" and check["arrangement"]["reason"]!="timeout"
            or case=="correction" and (len(check["memory"]["adopted"])!=3
                or "24日" not in check["memory"]["values"] or check["memory"]["nickname"]!="无")):
            raise gov.Invalid(f"{CASES[case]} 未通过分支校验")
        passed.append(case)
    return passed


async def parameters(db, key, target):
    from backend.services import step5_reply_config as replies
    token = await gov.find(db,"prompt_token_config")
    budget = prompt_effective(gov.payload(token) if token else None)
    templates = await gov.bundle(db)
    step = target if key==gov.STEP5 else await gov.find(db,gov.STEP5)
    selected = replies.resolve(gov.payload(step),step.version if step else 0)
    templates[gov.STEP5] = selected.templates[gov.STEP5]
    templates[key] = gov.fields(key,gov.payload(target))
    return replace(selected,templates=templates),budget


async def compare(db, user, body):
    """先释放版本锁再请求模型。测试返回后只给未变更的原修订出具验证记录。"""
    from backend.services import step5_reply_config as replies
    key = gov.NAMES[body.module]
    live = body.mode == "model"
    if live and (body.confirm_cost!="CONFIRM" or body.mock or gov.environment()=="unconfigured"):
        raise gov.Invalid("请确认费用与目标环境，真实测试不能夹带模拟返回")
    active,draft,deps = await gov.versions(db,key,lock=True)
    gov.verify_cursor(active,draft,body.active_version,body.revision)
    if body.use_draft and draft is None:
        raise gov.Invalid("请先保存草稿")
    if body.use_draft and key==gov.STEP5 and (error:=gov.compatible(gov.payload(draft))):
        raise gov.Invalid(error)
    target = draft if body.use_draft else active
    selected,budget = await parameters(db,key,target)
    current,_ = await parameters(db,key,active)
    gov.validate_fields(key,gov.fields(key,gov.payload(target)))
    certify = body.use_draft and not body.mock and (live or key!=gov.STEP5) and deps["environment"]!="unconfigured"
    if certify:
        run = gov.uuid4().hex
        draft.config_value = json.dumps({**gov.payload(draft),"_test":{"run":run,"dependencies":deps}},ensure_ascii=False)
    await db.commit()
    original = await preview(body.case,current,budget,key)
    evaluated = await preview(body.case,selected,budget,key,live=live,mock=body.mock)
    result = dict(active=original,selected=evaluated,revision=body.revision,dependencies=deps,
                  publish_ready=False,verified=[],source="draft" if body.use_draft else "active")
    if not certify:
        return result
    passed = await verify_suite(selected,budget)
    active,draft,new = await gov.versions(db,key,lock=True)
    gov.verify_cursor(active,draft,body.active_version,body.revision)
    value = gov.payload(draft)
    if deps!=new or (value.get("_test") or {}).get("run")!=run:
        raise gov.Invalid(gov.STALE)
    usage = evaluated.get("usage") or {}
    if key==gov.STEP5:
        if not await replies.finish_test(db,body.revision,run,usage.get("model"),verified=passed,
                                         reviewer=user.id,search_count=usage.get("search_count")):
            raise gov.Invalid("主对话型号、搜索回执或当前修订未通过")
        value = gov.payload(draft)
    proof = dict(value["_test"], passed=True,mode=body.mode,verified=passed,reviewer=user.id,usage=usage,
                 certificate=gov.certificate(value,deps),checked_at=datetime.utcnow().isoformat()+"Z")
    draft.config_value = json.dumps({**value,"_test":proof},ensure_ascii=False)
    await db.flush()
    return dict(result,publish_ready=True,verified=passed)
