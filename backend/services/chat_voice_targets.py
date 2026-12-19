"""只从正式输入和本轮已获准的完整历史定位目标。不得按模型提供的 ID 任意查库。"""
import re
from hashlib import sha256

from backend.services.chat_voice_reply import Target, Targets, valid_span, TARGET_KEYS


_HISTORY = re.compile(r"(?:上(?:一)?轮|上(?:一)?条|刚才|之前|前面|那句|上次).*(?:读|念|复述)|(?:读|念).*(?:上轮|上一轮|上一条|那句|刚才|之前)")
_READ = re.compile(r"(?:逐字|原样|照着|一字不差|原封不动).{0,8}(?:读|念|说)|(?:朗读|读出|念出|用语音读)")
_REPORTED = re.compile(r"^(?:他|她|别人|朋友|同事|有人|对方|你)(?:说|让|叫|要|要求)|^(?:昨天|我昨天|以前|假如|如果)")
_QUOTES = re.compile(r"""[「『“‘"]([^」』”’"]+)[」』”’"]""")
_DIRECT = re.compile(r"(?:逐字读|逐字念|原样读|读出|用语音读)(?:出|一下)?[：:\s]*(.+?)(?=[，；,](?:再|同时|另|还)|$)", re.S)
_VOICE = re.compile(r"语音|声音|想听|读|念|说声|说句")


def _slice(body, span):
    if not valid_span(span) or span[1] > len(body):
        return None
    value = body[slice(*span)]
    return value if value.strip() else None


def _history(history, instruction, data):
    """对“上一轮”按角色和顺序消歧。无唯一指代时拒绝泄露候选。"""
    mid, role = data.get("source_message_id"), data.get("source_role")
    if (type(mid) is not int or role not in ("user","assistant") or not _HISTORY.search(instruction)
            or not re.search("念|读|复述",instruction)):
        return None
    candidates = [m for m in history if m.role==role]
    if not candidates:
        return None
    # 只允许有明确指代的上一轮或明确给出唯一引文的请求。
    previous = re.search("上一?轮|上一?条|刚才",instruction)
    if previous:
        last_role = "user" if re.search("我(?:在)?(?:上一?轮|上一?条|刚才)|我说|我发",instruction) else (
            "assistant" if re.search("你(?:在)?(?:上一?轮|上一?条|刚才)|你说|你发|你回",instruction) else None)
        if last_role is None or last_role!=role:
            return None
        last_turn = []
        for m in reversed(history):
            if last_turn and last_turn[-1].role=="user" and m.role=="assistant":
                break
            last_turn.append(m)
        candidates = [m for m in last_turn if m.role==role]
        if "上一条" in instruction:
            candidates = candidates[:1]
    quote = _QUOTES.search(instruction)
    if not previous:
        if not quote:
            return None
        candidates = [m for m in history if quote[1] in m.content]
    if quote:
        candidates = [m for m in candidates if m.content.count(quote[1])==1]
    if len(candidates)!=1 or candidates[0].id!=mid or candidates[0].role!=role:
        return None
    value = _slice(candidates[0].content,data.get("source_span"))
    if not quote and "那句" in instruction and len(re.findall(r"[^。！？\n\s]+(?:[。！？\n]|$)",candidates[0].content))>1:
        return None
    if value != (quote[1] if quote else candidates[0].content):
        return None
    return value


def _verbatim(body, span, value):
    # 不允许仅取“周三不去”中的“周三”或“去”作为被指定的原句。
    quote = [match for match in _QUOTES.finditer(body) if _VOICE.search(body[:match.start()])]
    if quote:
        return any(match.span(1)==tuple(span) for match in quote)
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
    by_id = {m.id:(n,m) for n,m in enumerate(messages)}
    texts = [m.content for m in checked.business.messages] if checked.business else []
    raw = checked.get("voice_targets")
    raw = raw if isinstance(raw,list) else []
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
        mid, kind = data.get("message_id"), data.get("kind")
        if type(mid) is not int or mid not in by_id or kind not in ("verbatim","requested"):
            if kind=="verbatim":
                return Targets(tuple(result),"unresolved")
            status = "unverified"
            continue
        n, m = by_id[mid]
        if n<=cancelled_before:
            return Targets((),"unresolved")
        value = _slice(m.body,data.get("span"))
        if (not value or not m.origin or m.origin.reason!="verified" or m.origin.group_id!=plan.turn.group_id
            or m.origin.body_digest!=sha256(m.body.encode()).digest() or _REPORTED.search(m.body)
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
                if (not value or data.get("source_status") or plan.budget_closed
                        or _history(plan.history,m.body,data)!=value
                        or re.search("别读|不要读|不用读|别念|不要念|不用念",m.body[:span[0]]+m.body[span[1]:])
                        or _QUOTES.match(m.body) or len(_QUOTES.findall(m.body))>1):
                    return Targets(tuple(result),"unresolved")
                src_id,src_role,src_span = data["source_message_id"],data["source_role"],tuple(data["source_span"])
            elif any(k.startswith("source_") for k in data) or not _verbatim(m.body,span,value):
                return Targets(tuple(result),"unresolved")
            missing.discard(mid)
        elif any(k.startswith("source_") for k in data):
            return Targets(tuple(result),"unresolved")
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
        quoted = list(_QUOTES.finditer(m.body))
        if _READ.search(m.body) and any((m.id,q.span(1)) not in links for q in quoted) and not _HISTORY.search(m.body):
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
    targets = Targets(tuple(result),status)
    if checked.business and result and not matches_positions(plan,targets,checked.business.messages,
                                        {t.ref:t.draft_positions for t in result}):
        if any(t.kind=="verbatim" for t in result):
            return Targets(targets.items,"verbatim_mismatch")
        return Targets(targets.items,"unverified")
    return targets
