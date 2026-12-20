"""只解析可从当前原文直接定位的朗读范围。这里不选择回复形式，也不执行收听动作。"""
import re

QUOTES = re.compile(r"""[「『“‘"]([^」』”’"]+)[」』”’"]""")
_REPORTED = re.compile(r"^(?:他|她|别人|朋友|同事|有人|对方|你)(?:说|让|叫|要|要求)|^(?:昨天|我昨天|以前|假如|如果)")
_VOICE = re.compile(r"语音|声音|想听")
_WRITTEN = re.compile(r"(?:用|以|发|写成|留作|保留为)(?:一条)?文字|文字(?:发|写|告诉|给)|打字(?:发|告诉|给)")
_SAY = re.compile(r"(?:语音|声音)(?:分别|分开|一起|跟我|对我|给我|再|来)*说(?:一声|一句|声|句)?"
                  r"|(?:另)?一条说|(?:^|[，,。])说(?:声|句)")
_BEFORE = re.compile(r"([^，,。！？；\n]{1,80}?)用(?:语音|声音)(?:说|读|念)")
_END = re.compile(r"[，,。！？；\n]")
_CLAUSE = re.compile(r"[^，,。！？；\n]+")
_JOIN = re.compile(r"[^和与及、]+")
GREETING = re.compile(r"早安|午安|晚安|早上好|晚上好")
_CANCEL = re.compile(r"(?:不|(?<!分)别|不用|不要)(?:再)?(?:说|读|念|复述|发语音|用语音|用声音)")


def declined(body):
    return bool(_CANCEL.search(QUOTES.sub("",body)))


def written_span(body, span):
    """保留引文长度，用原文坐标核对模型指定的范围是否落在要求打字的分句。"""
    outside = QUOTES.sub(lambda m:" " * len(m[0]),body)
    return any(clause.start()<span[1] and clause.end()>span[0] and _WRITTEN.search(clause[0])
               for clause in _CLAUSE.finditer(outside))


def spoken_quotes(body):
    """按引文外的分句找朗读对象，不能把另一分句要求打字的内容也圈进去。"""
    quotes = list(QUOTES.finditer(body))
    if not quotes or declined(body):
        return ()
    outside = QUOTES.sub(lambda m:" " * len(m[0]),body)
    if not _WRITTEN.search(outside):
        return tuple(q.span(1) for q in quotes)
    spans = []
    for clause in _CLAUSE.finditer(outside):
        if re.search("说|读|念",clause[0]) and not _WRITTEN.search(clause[0]):
            spans.extend(q.span(1) for q in quotes if clause.start()<=q.start()<clause.end())
    return tuple(spans)


def mixed_request(body):
    """不同内容分别要求声音和文字。引文内的要求不参与判断。"""
    outside = QUOTES.sub("",body)
    return bool(not _REPORTED.search(outside) and _VOICE.search(outside)
                and _WRITTEN.search(outside) and not _CANCEL.search(outside)
                and not re.search(r"只(?:收|发|用|要)语音|(?:算了|改成|改为|还是).{0,4}(?:打字|文字)",outside))


def mixed_inputs(inputs):
    """同一轮可以先指定要说的话，再补充要打字的内容。无关转述不提供依据。"""
    bodies = [m.body for m in inputs if not _REPORTED.search(m.body)]
    return mixed_request("，".join(bodies))


def requested_count(body):
    """只识别用户明确指定的合并或分条。没有指定时允许模型自由拆合。"""
    outside = QUOTES.sub("",body)
    if _REPORTED.search(outside) or declined(body):
        return None
    together = re.search(r"同一条语音|合(?:在|成|到)一条语音",outside)
    apart = re.search(r"(?:两|2)条语音|语音(?:分别|分开)发(?:两|2)条",outside)
    if bool(together)!=bool(apart):
        return 1 if together else 2
    return None


def requested_spans(body):
    """仅给可独立切分的指定内容标位置。一般听声请求没有指定目标。"""
    if not _VOICE.search(QUOTES.sub("",body)) or _REPORTED.search(body) or declined(body):
        return ()
    if QUOTES.search(body) and re.search(r"说|读|念",QUOTES.sub("",body)):
        return spoken_quotes(body)
    ranges = []
    for say in _SAY.finditer(body):
        end = _END.search(body,say.end())
        stop = end.start() if end else len(body)
        if say.end()<stop:
            ranges.append((say.end(),stop))
    before = _BEFORE.search(body)
    if before and not ranges and (len(_JOIN.findall(before[1]))>1 or GREETING.fullmatch(before[1])):
        ranges.append(before.span(1))
    spans = []
    for start,end in ranges:
        parts = list(_JOIN.finditer(body,start,end))
        if len(parts)>1:
            spans.extend(p.span() for p in parts)
        elif parts and parts[0][0] not in ("话","几句","说话","说","点什么","句话"):
            greeting = GREETING.match(body,start,end)
            spans.append(greeting.span() if greeting else parts[0].span())
    if not spans and re.search(r"合在|合成|分别|一条", body):
        spans = [m.span() for m in GREETING.finditer(body)]
    return tuple(sorted(set(spans)))
