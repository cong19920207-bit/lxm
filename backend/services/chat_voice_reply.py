"""普通聊天专用的 Step5 原始检查及交付判定。这里没有任何模型或合成调用。"""
from dataclasses import asdict, dataclass, field
from collections import Counter
from hashlib import sha256
import json
import re

from backend.constants import MAX_MESSAGES_COUNT, MAX_SINGLE_MESSAGE_LENGTH
from backend.services.chat_voice_instructions import (
    mixed_inputs, mixed_request, reading_request, requested_spans, written_task,
)
from backend.services.llm_service import Step5Output, Step5ParseError, parse_step5_output


REQUESTS = ("auto", "prefer_voice", "voice_only", "text_only", "conflict", "unknown")
EXPLICIT = ("prefer_voice", "voice_only")
STYLES = ("natural", "gentle", "comforting", "happy", "playful", "cute", "shy", "sleepy")
BUSINESS = frozenset(Step5Output.model_fields)
ENUMS = {"voice_request":REQUESTS, "reply_mode":("text","voice"), "speech_style":STYLES,
         "listening_state_action":("keep","disable","restore"), "time_kind":("default","duration","until"),
         "conflict_voice_request":EXPLICIT}
EXTENSIONS = frozenset(ENUMS) | {"need_voice_processing","trigger_message_id","trigger_span",
                                "time_message_id","time_span","voice_targets"}
CHILDREN = {"relation_change":{"delta"}, "emotion":{"label","confidence"},
            "future":{"time_natural","action"}, "messages":{"type","content"}}
TARGET_KEYS = {"message_id","span","kind","draft_positions","source_message_id","source_role",
               "source_span","source_status"}
TECHNICAL = {"reply_closed","unsupported_channel","playback_unavailable","insufficient_time",
             "output_unverified","voice_unverified","tts_unverified","authorization_lost","budget_closed"}


class _Object(dict):
    def __init__(self, pairs):
        super().__init__(pairs)
        self.pairs = pairs
        self.duplicates = {key for key,n in Counter(k for k,_ in pairs).items() if n>1}


def _invalid_number(_):
    raise ValueError("non_json_number")


def decode_object(text):
    """保留重复键位置，拒绝截取代码块、前后缀和非 JSON 数值。"""
    return json.loads(text, object_pairs_hook=_Object, parse_constant=_invalid_number)


def repeated(value):
    if isinstance(value,_Object):
        return bool(value.duplicates) or any(repeated(child) for child in value.values())
    return isinstance(value,list) and any(map(repeated,value))


def _record_value(value):
    # 异常字段可能夹带正文、地址或凭据，不能把回复整包、工具参数或文稿写入运行记录。
    if value is None or type(value) is bool:
        return value
    if type(value) is int and -(2**63) <= value < 2**63:
        return value
    if isinstance(value,str) and re.fullmatch(r"[a-zA-Z_0-9-]{0,40}",value):
        return value
    if isinstance(value,list) and len(value)==2 and all(type(i) is int for i in value):
        return [_record_value(i) for i in value]
    return {"invalid_type":type(value).__name__}


@dataclass(frozen=True)
class Checked:
    business: Step5Output | None = field(repr=False)
    fields: dict = field(repr=False)
    issues: tuple[str,...] = ()
    duplicates: frozenset[str] = frozenset()

    def get(self,key):
        if key in self.duplicates:
            return None
        value = self.fields.get(key)
        if key in ENUMS and value not in ENUMS[key]:
            return None
        return value

    @property
    def unsafe_structure(self):
        return any(i in {"duplicate_key","unauthorized","message_limit"} for i in self.issues)

    def audit(self):
        pairs = getattr(self.fields,"pairs",self.fields.items())
        return {"model":[[key,_record_value(v)] for key,v in pairs if key in EXTENSIONS-{"voice_targets"}],
                "issues":list(self.issues)}


def inspect_reply(text):
    try:
        obj = decode_object(text)
    except (TypeError, ValueError, RecursionError):
        return Checked(None,{},("invalid_json",))
    if not isinstance(obj,_Object):
        return Checked(None,{},("not_object",))
    issues = []
    duplicates = frozenset(obj.duplicates)
    if repeated(obj):
        issues.append("duplicate_key")
    if obj.keys()-BUSINESS-EXTENSIONS:
        issues.append("unauthorized")
    bad_business = bool(duplicates & BUSINESS)
    for key, allowed in CHILDREN.items():
        value = obj.get(key)
        items = value if key=="messages" and isinstance(value,list) else [value]
        if repeated(value):
            bad_business = True
        for item in items:
            if isinstance(item,dict) and item.keys()-allowed:
                issues.append("unauthorized")
    messages = obj.get("messages")
    if not isinstance(messages,list) or not messages or any(
            not isinstance(item,dict) or item.get("type")!="text"
            or not isinstance(item.get("content"),str) or not item["content"].strip()
            or any(0xd800 <= ord(c) <= 0xdfff for c in item["content"]) for item in messages):
        bad_business = True
    elif len(messages)>MAX_MESSAGES_COUNT or any(len(m["content"])>MAX_SINGLE_MESSAGE_LENGTH for m in messages):
        issues.append("message_limit")
    if "voice_targets" in obj:
        targets = obj["voice_targets"]
        if not isinstance(targets,list) or not targets:
            issues.append("voice_targets:invalid")
        elif any(not isinstance(t,dict) or t.keys()-TARGET_KEYS for t in targets):
            issues.append("unauthorized")
    mode = obj.get("reply_mode")
    action = obj.get("listening_state_action")
    required = {"voice_request","reply_mode","listening_state_action"}
    if mode=="voice":
        required.add("need_voice_processing")
    elif mode=="text" and ("need_voice_processing" in obj or "speech_style" in obj):
        issues.append("reply_mode:conflict")
    if action=="disable":
        required.add("time_kind")
    elif obj.keys() & {"time_kind","time_message_id","time_span"}:
        issues.append("time_kind:conflict")
    if action in ("disable","restore"):
        required.update(("trigger_message_id","trigger_span"))
    elif obj.keys() & {"trigger_message_id","trigger_span"}:
        issues.append("trigger:conflict")
    if obj.get("time_kind") in ("duration","until"):
        required.update(("time_message_id","time_span"))
    if obj.get("voice_request")!="conflict" and "conflict_voice_request" in obj:
        issues.append("voice_request:conflict")
    for key in sorted(required | (obj.keys() & EXTENSIONS)):
        if key not in obj:
            issues.append(key+":missing")
        elif obj[key] is None:
            issues.append(key+":null")
        elif ((key in ENUMS and obj[key] not in ENUMS[key])
              or (key=="need_voice_processing" and type(obj[key]) is not bool)
              or (key.endswith("_id") and type(obj[key]) is not int)
              or (key.endswith("_span") and not valid_span(obj[key]))):
            issues.append(key+":invalid")
    # 旧解析器仍负责原业务字段的默认和归一化。扩展字段中有多层对象，绝不能先用旧正则截取。
    business = None
    if not bad_business:
        try:
            payload = json.dumps({k:v for k,v in obj.items() if k in BUSINESS},ensure_ascii=False)
            # JSON 代码示例中的花括号属于正文，不能被旧解析器当作嵌套协议。
            payload = re.sub(r'"(?:[^"\\]|\\.)*"',lambda m:m[0].replace("{",r"\u007b").replace("}",r"\u007d"),payload)
            business = parse_step5_output(payload)
        except (Step5ParseError, ValueError, TypeError, AttributeError, RecursionError):
            pass
    if business is None:
        issues.append("invalid_business")
    return Checked(business,obj,tuple(dict.fromkeys(issues)),duplicates)


def valid_span(span):
    return (isinstance(span,list) and len(span)==2 and all(type(i) is int for i in span)
            and 0 <= span[0] < span[1])


def reference_id(value):
    """只接受正整数及其无歧义的十进制写法。原始返回和类型异常仍按原值审计。"""
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        value = int(value)
    return value if type(value) is int and 0 < value < 2**63 else None


@dataclass(frozen=True)
class Requirement:
    voice_request: str = "unknown"
    # 引用按正式消息 ID、码点起止保存，不复制用户原文。
    refs: tuple[tuple[int,int,int],...] = ()
    text_allowed: bool = False
    recoverable: bool = True
    requires_text: bool = False
    conflict_voice_request: str | None = None
    independent: bool = False

    def record(self):
        result = asdict(self)
        result["refs"] = [list(item) for item in self.refs]
        return result


@dataclass(frozen=True)
class Target:
    ref: str
    message_id: int
    span: tuple[int,int]
    kind: str
    draft_positions: tuple[int,...]
    matched: bool
    source_message_id: int | None = None
    source_role: str | None = None
    source_span: tuple[int,int] | None = None


@dataclass(frozen=True)
class Targets:
    items: tuple[Target,...] = ()
    status: str = "none"


@dataclass(frozen=True)
class Permission:
    route: str
    reason: str
    retry: bool = False
    text_allowed: bool = False
    style: str = "natural"

    @property
    def voice(self):
        return self.route in ("direct","process")


# 链接、表格或代码使原稿不能直接朗读。此检查不能反过来发起一次加工。
NOT_SPOKEN = re.compile(r"(?i)https?://|www\.|[\w.-]+\.(?:com|cn|org|net)\b|\x60|(?:^|\n)\s*\|.*\||"
                        r"(?:^|\n)\s*(?:def\s+\w+\(|(?:import|from|class|function|const|let)\s+\w+|<\w+[^>]*>)")


def permit(checked, request, targets, *, capability, restricted, safe, budget_closed=False,
           action_failed=False, plan=None):
    """只有事务内已核实的证据能传入。业务解析成功本身不授予合成或文字许可。"""
    kind = request.voice_request
    if checked.business is None:
        return Permission("failed","invalid_business",True)
    if not safe:
        return Permission("failed","content_blocked")
    if kind=="conflict" or (kind=="voice_only" and (restricted or request.requires_text)):
        return Permission("status","conflict")
    if targets.status=="unresolved":
        return Permission("status","history_unresolved")
    if targets.status=="verbatim_mismatch":
        return Permission("failed","verbatim_mismatch",True)
    if plan is not None:
        from backend.services.chat_voice_claims import claim_issue
        from backend.services.chat_voice_targets import matches_positions
        mapping = {t.ref:t.draft_positions for t in targets.items if t.matched}
        if matches_positions(plan, targets, checked.business.messages, mapping):
            issue = claim_issue(plan, checked.business.messages, targets, mapping, checked.business.future)
            if issue:
                return Permission("failed",issue,True)
    if kind=="unknown" or not request.recoverable:
        if request.text_allowed:
            return Permission("text","verified_text_only",text_allowed=True)
        return (Permission("status","intent_unknown",True) if request.recoverable
                else Permission("status","source_missing"))
    if restricted or kind=="text_only" or action_failed:
        if kind=="voice_only":
            return Permission("status","action_unverified",True)
        return Permission("text","restricted" if restricted else "text_only",text_allowed=True)
    mode = checked.get("reply_mode")
    allow_text = kind!="voice_only"
    processing = checked.get("need_voice_processing")
    def fallback(reason):
        if allow_text:
            return Permission("text",reason,text_allowed=True)
        return Permission("status",reason,True)
    if checked.unsafe_structure or "voice_request:conflict" in checked.issues:
        return fallback("invalid_structure")
    if not request.independent and checked.get("voice_request") in (None,"unknown"):
        return fallback("intent_unknown")
    valid_voice = mode=="voice" and type(processing) is bool
    reason = "budget_closed" if budget_closed else capability.reply_reason
    if reason in TECHNICAL and (kind in EXPLICIT or valid_voice):
        return Permission("d3", reason, text_allowed=True)
    if mode!="voice":
        if mode=="text" and allow_text and "reply_mode:conflict" not in checked.issues:
            return Permission("text","model_text",text_allowed=True)
        return fallback("mode_invalid" if "reply_mode:invalid" in checked.issues else "not_selected")
    if not valid_voice:
        return fallback("processing_invalid")
    if not capability.can_reply:
        return fallback("unavailable")
    if targets.status=="unverified" and not any(t.matched for t in targets.items):
        return fallback("not_readable")
    if not processing and any(NOT_SPOKEN.search(m.content) for m in checked.business.messages):
        return fallback("not_readable")
    return Permission("process" if processing else "direct","selected",text_allowed=allow_text,
                      style=checked.get("speech_style") or "natural")


def save_permission(attempt, checked, request, targets, permission, *, listening, evidence):
    """调用方须持有本代执行权及账号锁。重试只继承原要求，不继承上一代的许可。"""
    attempt.requirement = request.record()
    attempt.delivery = {**checked.audit(), "permission":asdict(permission), "targets":asdict(targets),
                        "listening":evidence, "restricted":listening.restricted,
                        "listening_event_id":listening.event_id}


# 仅在完整的本人指令可独立核对时纠正或补充模型意愿。不能用某个词创建持续收听动作。
_SENTENCE = re.compile(r"[^，。！？、；,\n!?]+")
# 只接受完整的本人听声请求，不把“用语音说某句”扩大成整轮授权。
_VOICE_REPLY = re.compile(
    r"(?:所以|主要是|那就|还是|这次|这条|这轮|本轮|现在)?"
    r"(?:我想听你(?:说话|的声音)|"
    r"(?:我(?:想听|希望|想让))?(?:请|麻烦)?你?(?:再)?"
    r"(?:用语音(?:回(?:复)?|回答)我?(?:的?消息)?|(?:给我)?发(?:几条|几段)?语音(?:给我)?))"
    r"(?:吧|呗|呀|嘛|啊)?"
)
_TEXT_TOPIC = re.compile(r"(?:文字|打字)(?:吧|呢|嘛|啊)?")
_TEXT_COMMENT = re.compile(
    r"[，,、]\s*(?:它|感觉|其实|还是|总是?|就|也)?"
    r"(?:给不了|表达不出|传达不了|感受不到|没法表达|不够亲切|太生硬|没有.{0,10}感)"
)
_DIRECTIVES = (
    ("voice_only", re.compile(r"(?:这[次条轮]|本轮)?(?:我)?(?:请|就)?只(?:想|能)?(?:给我)?(?:发|用|要|收|听)(?:你[的发])?(?:一条)?语音(?:给我|回复|回答|吧|说声.+|且.+)?")),
    ("text_only", re.compile(r"(?:但是?|不过)?(?:(?:算了|还是|改成|改为|这[次条轮]|本轮|现在|你|请|就|只|用|给我|我想)+)?(?:打字|文字|发文字|回文字|发文本)(?:告诉我|回答|回复|回我|吧|就好|就行|了|说)?")),
    ("text_only", re.compile(r"(?:我)?不想听(?:你(?:用|发))?语音(?:回(?:复)?我?(?:消息)?)?")),
    ("text_only", re.compile(r"(?:这[次条轮]|本轮)?(?:请)?(?:不要|别|不用)(?:再)?(?:发|回|用)语音(?:了|吧)?")),
    ("prefer_voice", _VOICE_REPLY),
    ("prefer_voice", re.compile(r"(?:这[条次轮]|还是|现在|改成|我|请|给我|你|想|听听|听你|发|来|用|一|条|个|段)+(?:语音|你的声音)(?:吧|嘛|呀|回复|回答|说.+|鼓励.+|读.+)?")),
)
_MUST_TEXT = re.compile(r"(?:必须|要|给|发|提供|可复制|可点击|可点).{0,12}(?:链接|网址|代码|表格)")
_REPORT = re.compile(r"^(?:他|她|朋友|同事|对方|有人|你)(?:让|叫|要求|说)|^(?:如果|假如|昨天|我昨天)")


def requests_spoken_reply(plan, request):
    """只由本组最后核实的原话判断整轮意愿，模型偏好和语音输入本身都不足以推断。"""
    if not request.independent or request.voice_request not in EXPLICIT or len(request.refs)!=1:
        return False
    mid, start, end = request.refs[0]
    for m in plan.turn.inputs:
        if m.id==mid and m.origin and m.origin.evidence(m.body,start,end)[0] is not None:
            return bool(_VOICE_REPLY.fullmatch(m.body[start:end].strip()))
    return False


def verify_requirement(plan, checked):
    """以当前组完整原话核对改口。同一组重试只继承本组、仍可回查的决定。"""
    inputs = plan.turn.inputs
    if not inputs or not all(m.body and m.body.strip() for m in inputs):
        return Requirement(recoverable=False)
    previous = plan.turn.inherited or {}
    ids = {m.id:m for m in inputs}
    refs = previous.get("refs",[])
    established = previous.get("voice_request")
    if established not in REQUESTS or established in ("auto","unknown"):
        established = None
    if established and not (refs and all(
            isinstance(r,(list,tuple)) and len(r)==3 and r[0] in ids and valid_span(list(r[1:]))
            and r[2]<=len(ids[r[0]].body) for r in refs)):
        return Requirement(recoverable=False)
    request = checked.get("voice_request") or "unknown"
    proof = None
    required = mixed_inputs(inputs) and any(requested_spans(m.body) for m in inputs)
    for m in inputs:
        if not m.origin or m.origin.group_id != plan.turn.group_id:
            return Requirement(recoverable=False)
        if m.origin.reason!="verified" and m.origin.channel!="open":
            return Requirement(recoverable=False)
        if _REPORT.search(m.body):
            continue
        trusted = m.origin.reason=="verified" and m.origin.body_digest==sha256(m.body.encode()).digest()
        if trusted:
            required |= written_task(m.body)
            if len(inputs)==1 and (kind:=reading_request(m.body)):
                proof = kind,(m.id,0,len(m.body))
                continue
        if trusted and mixed_request(m.body) and requested_spans(m.body):
            proof = "prefer_voice",(m.id,0,len(m.body))
            required = True
            continue
        for part in _SENTENCE.finditer(m.body):
            text = part[0].strip()
            if any(c in text for c in '「」『』“”"‘’'):
                continue
            if m.origin.reason=="verified" and m.origin.evidence(m.body,*part.span())[0] is None:
                continue
            # 口语转写的逗号可能隔开话题和评价，例如“文字吧，表达不出语气”。
            if _TEXT_TOPIC.fullmatch(text) and _TEXT_COMMENT.match(m.body,part.end()):
                continue
            required |= bool(_MUST_TEXT.search(text))
            for kind, pattern in _DIRECTIVES:
                if pattern.fullmatch(text):
                    proof = kind,(m.id,*part.span())
                    break
    independent = False
    if proof:
        kind, ref = proof
        if request=="conflict" and kind=="voice_only":
            kind = "conflict"
        if request=="conflict" and kind=="text_only" and checked.get("conflict_voice_request")=="voice_only":
            kind = "conflict"
        request, refs, independent = kind,[ref],True
    elif established and request in ("unknown","auto",established):
        request, independent = established, True
    else:
        refs = [(m.id,0,len(m.body)) for m in inputs]
    if request=="voice_only" and required:
        request = "conflict"
    explicit = None
    if request=="conflict":
        if proof and proof[0] in EXPLICIT:
            explicit = proof[0]
        elif checked.get("conflict_voice_request") and any(
                not _REPORT.search(m.body) and re.search("语音|想听你",m.body) for m in inputs):
            explicit = checked.get("conflict_voice_request")
    return Requirement(request, tuple(tuple(r) for r in refs), request in ("text_only","prefer_voice","auto"),
                       True, required, explicit, independent)
