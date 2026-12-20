"""只从正式输入和本轮已获准的完整历史定位目标。不得按模型提供的 ID 任意查库。"""
import json
import re
from dataclasses import replace
from hashlib import sha256

from backend.services.chat_voice_instructions import (
    COUNTED_READING, QUOTES as _QUOTES, declined, mixed_inputs, requested_count, requested_spans, spoken_quotes, written_span,
)
from backend.services.chat_voice_reply import Target, Targets, valid_span, reference_id, TARGET_KEYS


# “之前说错了读书笔记的提交时间”里的名词不构成朗读请求。
_HISTORY = re.compile(r"(?:上(?:一)?轮|上(?:一)?条|刚才|之前|前面|那句|上次).*(?:朗读|读(?!书笔记)|念|复述)|"
                      r"(?:朗读|读(?!书笔记)|念).*(?:上轮|上一轮|上一条|那句|刚才|之前)")
_READ = re.compile(r"(?:逐字|原样|照着|一字不差|原封不动).{0,8}(?:读|念|说)|"
                   rf"朗读|读出|念出|用语音读|读完[「『“]|{COUNTED_READING}")
_REPORTED = re.compile(r"^(?:他|她|别人|朋友|同事|有人|对方|你)(?:说|让|叫|要|要求)|^(?:昨天|我昨天|以前|假如|如果)")
_DIRECT = re.compile(r"(?:逐字读|逐字念|原样读|读出|用语音读)(?:出|一下)?[：:\s]*(.+?)(?=[，；,](?:再|同时|另|还)|$)", re.S)
_VOICE = re.compile(r"语音|声音|想听|读|念|说声|说句")


def _slice(body, span):
    if not valid_span(span) or span[1] > len(body):
        return None
    value = body[slice(*span)]
    return value if value.strip() else None


def _trusted(turn,m):
    return bool(m.origin and m.origin.reason=="verified" and m.origin.group_id==turn.group_id
                and m.origin.message_id==m.id and m.origin.body_digest==sha256(m.body.encode()).digest()
                and not _REPORTED.search(m.body) and not declined(m.body))


def _history_source(history, instruction):
    """先按本人指令定位，不使用模型返回的 ID 选择消息。"""
    if (not _HISTORY.search(instruction) or not re.search("念|读|复述",instruction)
            or re.search(r"账号|帐号|摘要|记忆|别人|另一段对话|其他对话",instruction)):
        return None
    # 只允许有明确指代的上一轮或明确给出唯一引文的请求。
    outside = _QUOTES.sub("",instruction)
    previous = re.search("上一?轮|上一?条|刚才",outside)
    speakers = set(re.findall(r"([我你])(?:在)?(?:上一?轮|上一?条|刚才|之前|前面|上次|说的|发的|回的)",outside))
    if len(speakers)>1:
        return None
    role = ("user" if "我" in speakers else "assistant") if speakers else None
    if previous:
        if not role:
            return None
        last_turn = []
        for m in reversed(history):
            if last_turn and last_turn[-1].role=="user" and m.role=="assistant":
                break
            last_turn.append(m)
        candidates = [m for m in last_turn if m.role==role]
        if "上一条" in outside:
            candidates = candidates[:1]
    quote = _QUOTES.search(instruction)
    if not previous:
        if not quote:
            return None
        candidates = [m for m in history if not role or m.role==role]
    if quote:
        candidates = [m for m in candidates if quote[1] in m.content]
        if len(candidates)!=1 or candidates[0].content.count(quote[1])!=1:
            return None
    if len(candidates)!=1:
        return None
    src = candidates[0]
    if not quote and "那句" in instruction and len(re.findall(r"[^。！？\n\s]+(?:[。！？\n]|$)",src.content))>1:
        return None
    value = quote[1] if quote else src.content
    start = src.content.index(value)
    return src, (start,start+len(value))


def _history(history,instruction,data):
    found = _history_source(history,instruction)
    if not found:
        return None
    src,span = found
    if (src.id!=reference_id(data.get("source_message_id")) or src.role!=data.get("source_role")
            or not valid_span(data.get("source_span")) or span!=tuple(data["source_span"])):
        return None
    return _slice(src.content,data["source_span"])


_PREVIOUS = re.compile(r"(?:请|帮我|把|再|用语音|用声音|原样|逐字|朗读|读|念)*"
                       r"[我你](?:上一?轮|上一?条|刚才)(?:说|发|回)?(?:的)?那(?:句|条)(?:话)?"
                       r"(?:用语音|用声音|原样|逐字|朗读|读|念|一遍|一下)*[。！]?")


def _single_reference(plan, checked):
    """仅在单一指令、唯一原句且全部稿位逐字一致时恢复。显式冲突或缺证标记不可覆盖。"""
    if (len(plan.turn.inputs)!=1 or plan.budget_closed or checked.unsafe_structure
            or not checked.business or "voice_targets" in checked.fields):
        return None
    m, = plan.turn.inputs
    if not _trusted(plan.turn,m):
        return None
    item = dict(message_id=m.id, kind="verbatim",
                draft_positions=list(range(1,len(checked.business.messages)+1)))
    if _PREVIOUS.fullmatch(m.body) and (found:=_history_source(plan.history,m.body)):
        src,span = found
        return dict(item,span=[0,len(m.body)],source_message_id=src.id,source_role=src.role,source_span=list(span))
    quotes = list(_QUOTES.finditer(m.body))
    if (len(quotes)==1 and _READ.search(m.body[:quotes[0].start(1)])
            and not m.body[quotes[0].end():].strip("。！ ")):
        return dict(item,span=list(quotes[0].span(1)))
    return None


def _literal_positions(plan,checked,texts):
    """缺少整个目标表时，只从明确指定的原字和唯一原稿位置恢复。拒绝部分推测。"""
    if (len(plan.turn.inputs)!=1 or plan.budget_closed or checked.unsafe_structure
            or "voice_targets" in checked.fields or not texts):
        return []
    m, = plan.turn.inputs
    if _READ.search(m.body) or _HISTORY.search(m.body):
        return []
    entries = []
    for start,end in requested_spans(m.body):
        literal = m.body[start:end]
        hits = [i for i,body in enumerate(texts,1) if literal in body]
        if len(hits)!=1 or texts[hits[0]-1].count(literal)!=1:
            return []
        entries.append(dict(message_id=m.id,kind="requested",span=[start,end],draft_positions=hits))
    return entries


def reference_hints(turn, history=()):
    """仅向普通聊天提供本次已入包内容的精确坐标，不把正文或授权交给提示词。"""
    hints = []
    for m in turn.inputs:
        if not _trusted(turn,m):
            continue
        if history:
            if _PREVIOUS.fullmatch(m.body) and (found:=_history_source(history,m.body)):
                src,span = found
                hints.append(dict(message_id=m.id,span=[0,len(m.body)],kind="verbatim",
                                  source_message_id=src.id,source_role=src.role,source_span=span))
        elif not _HISTORY.search(m.body):
            quotes = _QUOTES.findall(m.body)
            literal = bool(_READ.search(m.body) and quotes)
            spans = spoken_quotes(m.body) if literal else requested_spans(m.body)
            for span in spans:
                hints.append(dict(message_id=m.id,span=span,kind="verbatim" if literal else "requested"))
    if not hints:
        return ""
    note = ""
    if history:
        if turn.listening is not None:
            note = "当前禁听仍生效，遵守本轮限制。" if turn.listening.restricted else "当前无有效禁听。"
        note += "只把下列历史原句当作逐字稿。不得从历史推算限制或判冲突，历史 ID 不能填入 trigger 或 time 字段。"
    elif mixed_inputs(turn.inputs):
        count = requested_count(turn.inputs[0].body) if len(turn.inputs)==1 else None
        note = ("本轮混排。必须把每句要说的话也写进 messages 的 content，所有 type 都填 text。"
                "voice_targets 只是坐标，系统不会代写正文。")
        if count or len(hints)==1:
            count = count or 1
            note += (f"若选语音，messages 至少 {count+1} 项，其中 {count} 条声音原稿，"
                     f"逐句写出全部 {len(hints)} 处台词，另有文字。")
        note += ("只写指定台词，不额外加昵称或祝福。文字信息另列完整稿，链接单独一条。检查每个 draft_positions 的实际正文都含对应原话。"
                 "发文字告知行程不等于约定日后提醒，未约定时 future 两项填无。")
    elif len(turn.inputs)==1 and (count:=requested_count(turn.inputs[0].body)):
        note = (f"若选语音，把指定原文按顺序完整写成 {count} 条 messages，逐字稿连起来与原文一致。"
                "同一处原文只列一个目标，draft_positions 填全对应的稿位，不能漏掉后半段。")
    return "\n" + note + "若下列位置符合最后指令，逐项用作 voice_targets 并补 draft_positions：" + json.dumps(
        hints,ensure_ascii=False,separators=(",",":"))


def _verbatim(body, span, value):
    # 不允许仅取“周三不去”中的“周三”或“去”作为被指定的原句。
    if _QUOTES.search(body):
        return tuple(span) in spoken_quotes(body) and bool(_VOICE.search(body[:span[0]]))
    match = _DIRECT.search(body)
    return bool(match and match.span(1)==tuple(span) and match[1]==value)


def target_text(plan, item):
    if item.source_message_id is not None:
        src = next(m for m in plan.history if m.id==item.source_message_id)
        return src.content[slice(*item.source_span)]
    src = next(m for m in plan.turn.inputs if m.id==item.message_id)
    return src.body[slice(*item.span)]


_PAUSES = re.compile(r"[，,、。；;！!…]+")
_COPY_SUFFIX = re.compile(r"[\s，。；,;]*(?:https?://|www\.)[^\s，。！？、）】]+$", re.I)
_NUMERALS = "一二三四五六七八九十百千万亿点零〇两"


def spoken_words(value):
    """只做比较。不得把规范化结果充当实际台词或拿它反算原句码点。"""
    value = value.strip()
    def pause(match):
        a = value[match.start()-1] if match.start() else ""
        b = value[match.end():match.end()+1]
        if not a or not b:
            return ""
        # 不删除可改变否定、数字、型号和英文单词读法的分隔。
        if (a in "不没别无" or (a.isdigit() or a in _NUMERALS) and (b.isdigit() or b in _NUMERALS)
                or a.isascii() and b.isascii()):
            return match[0]
        return ""
    return _PAUSES.sub(pause,value)


def matches_positions(plan, targets, items, mapping):
    """每项声明的位置必须都承载核准原句。合并按实际顺序核对，不能借用另一个位置的字。"""
    exact, last, cursor = {}, 0, 0
    for target in targets.items:
        if not target.matched:
            continue
        positions = mapping.get(target.ref)
        if (not isinstance(positions,(tuple,list)) or not positions
                or not all(type(n) is int and 1<=n<=len(items) for n in positions)
                or tuple(positions)!=tuple(range(positions[0],positions[-1]+1))
                or positions[0]<last):
            return False
        parts = [spoken_words(items[n-1].content) for n in positions]
        value = spoken_words(target_text(plan,target))
        segment = "".join(parts)
        start = segment.find(value,cursor if positions[0]==last else 0)
        if (not value or not all(parts) or start<0 or start>=len(parts[0])
                or start+len(value)<=len(segment)-len(parts[-1])):
            return False
        last, cursor = positions[-1], start+len(value)-len(segment)+len(parts[-1])
        if target.kind=="verbatim":
            for n in positions:
                exact[n] = None
    if exact:
        # 逐字位置只能含核准的原句。禁止「不」前缀、追加承诺或重复一遍原句。
        expected = "".join(spoken_words(target_text(plan,t)) for t in targets.items
                           if t.matched and t.kind=="verbatim")
        present = "".join(spoken_words(items[n-1].content) for n in exact)
        if present!=expected and all(items[n-1].type=="text" for n in exact):
            # Step5 同一稿位可同时附链接。链接仍由正文保真校验锁定，不能朗读。
            present = "".join(spoken_words(_COPY_SUFFIX.sub("",items[n-1].content)) for n in exact)
        if present!=expected:
            return False
    return True


def match_targets(plan, checked):
    messages = plan.turn.inputs
    mixed = mixed_inputs(messages)
    by_id = {m.id:(n,m) for n,m in enumerate(messages)}
    texts = [m.content for m in checked.business.messages] if checked.business else []
    raw = checked.get("voice_targets")
    raw = raw if isinstance(raw,list) else []
    if not raw and (single:=_single_reference(plan,checked)):
        raw = [single]
    if not raw:
        raw = _literal_positions(plan,checked,texts)
    result, links, previous, end = [], set(), (-1,-1), 0
    status = "verified" if raw else "none"
    missing = set()
    # 已撤回的朗读请求不再指向旧原句，新指定只在其后的有效输入上核对。
    cancelled_before = max((n for n,m in enumerate(messages) if not _REPORTED.search(m.body)
                            and re.search(r"^(?:算了[，,]?)?(?:不要|不用|别)(?:再)?(?:读|念|复述)(?:了|那句|上一轮)",m.body)),
                           default=-1)
    for m in messages[cancelled_before+1:]:
        if _REPORTED.search(m.body):
            continue
        if _HISTORY.search(m.body) or _READ.search(m.body):
            missing.add(m.id)
    for data in raw:
        if not isinstance(data,dict) or data.keys()-TARGET_KEYS:
            status = "unverified"
            continue
        mid, kind = reference_id(data.get("message_id")), data.get("kind")
        if type(mid) is not int or mid not in by_id or kind not in ("verbatim","requested"):
            if kind=="verbatim":
                return Targets(tuple(result),"unresolved")
            status = "unverified"
            continue
        n, m = by_id[mid]
        if n<=cancelled_before:
            return Targets((),"unresolved")
        value = _slice(m.body,data.get("span"))
        if (not value or not _trusted(plan.turn,m)
            or not any(_VOICE.search(row.body) and not _REPORTED.search(row.body) for row in messages)):
            if kind=="verbatim":
                return Targets(tuple(result),"unresolved")
            status = "unverified"
            continue
        span = tuple(data["span"])
        if (n,span[0]) < previous or (mid,span) in links:
            return Targets(tuple(result),"unresolved" if missing or kind=="verbatim" else "unverified")
        previous = (n,span[1])
        links.add((mid,span))
        src_id = src_role = src_span = None
        if kind=="verbatim":
            if _HISTORY.search(m.body):
                instruction = value
                value = _history(plan.history,instruction,data)
                if (not value or "source_status" in data or plan.budget_closed
                        or _history(plan.history,m.body,data)!=value
                        or re.search("别读|不要读|不用读|别念|不要念|不用念",m.body[:span[0]]+m.body[span[1]:])
                        or _QUOTES.match(m.body) or len(_QUOTES.findall(m.body))>1):
                    return Targets(tuple(result),"unresolved")
                src_id,src_role,src_span = reference_id(data["source_message_id"]),data["source_role"],tuple(data["source_span"])
            elif any(k.startswith("source_") for k in data) or not _verbatim(m.body,span,value):
                return Targets(tuple(result),"unresolved")
            missing.discard(mid)
        else:
            if any(k.startswith("source_") for k in data):
                return Targets(tuple(result),"unresolved")
            required = requested_spans(m.body)
            if (required and span not in required) or (mixed and written_span(m.body,span)):
                # 不能拿指令本身或指定为文字的另一段充当发声目标。
                status = "unverified"
                continue
        positions = data.get("draft_positions")
        valid = (isinstance(positions,list) and bool(positions)
                 and all(type(p) is int and 1<=p<=len(texts) for p in positions)
                 and positions==sorted(set(positions)) and positions[0]>=end)
        positions = tuple(positions) if valid else ()
        if positions:
            end = positions[-1]
        parts = [spoken_words(texts[p-1]) for p in positions]
        draft = "".join(parts)
        value = spoken_words(value)
        at = draft.find(value)
        # 合并时分别核对内容，拆分时每一项都必须承载该段的一部分。
        hit = bool(parts and value and at>=0 and at<len(parts[0]) and at+len(value)>len(draft)-len(parts[-1]))
        if not hit:
            if kind=="verbatim":
                return Targets(tuple(result),"verbatim_mismatch")
            status = "unverified"
        result.append(Target("t"+str(len(result)+1),mid,span,kind,positions,hit,src_id,src_role,src_span))
    if missing:
        return Targets(tuple(result),"unresolved")
    # 可从原文独立核对的并列指定或多个引文，不能因少返回一项就缩小分母。
    for m in messages[cancelled_before+1:]:
        if not _VOICE.search(m.body) or _REPORTED.search(m.body):
            continue
        if not _HISTORY.search(m.body) and _trusted(plan.turn,m):
            for span in requested_spans(m.body):
                if (m.id,span) not in links:
                    status = "unverified"
                    # 保留独立可核实的目标分母。缺稿位不分配语音，也不伪造完成证据。
                    result.append(Target("",m.id,span,"requested",(),False))
        quoted = spoken_quotes(m.body)
        if _READ.search(m.body) and any((m.id,span) not in links for span in quoted) and not _HISTORY.search(m.body):
            return Targets(tuple(result),"unresolved")
        if len(quoted)>1 and sum(item.message_id==m.id for item in result)<len(quoted):
            status = "unverified"
        for item in result:
            if item.message_id!=m.id:
                continue
            tail = m.body[item.span[1]:]
            if re.match(r"^(?:和|与|及|、)",tail) and not any(
                    other.message_id==m.id and other.span[0]>=item.span[1] for other in result):
                status = "unverified"
            if re.search(r"(?:和|与|及|、)$",m.body[:item.span[0]]) and not any(
                    other.message_id==m.id and other.span[1]<=item.span[0] for other in result):
                status = "unverified"
    if any(not t.ref for t in result):
        result.sort(key=lambda t:(by_id[t.message_id][0],t.span))
        result = [replace(t,ref="t"+str(i)) for i,t in enumerate(result,1)]
    targets = Targets(tuple(result),status)
    if checked.business and result and not matches_positions(plan,targets,checked.business.messages,
                                        {t.ref:t.draft_positions for t in result}):
        if any(t.kind=="verbatim" for t in result):
            return Targets(targets.items,"verbatim_mismatch")
        return Targets(targets.items,"unverified")
    return targets
