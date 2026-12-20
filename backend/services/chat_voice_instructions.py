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


READ_REQUEST = re.compile(r"朗读|复述|逐字|照读|照着念|(?:原样|用语音)[读念]|(?:读|念).{0,12}(?:上一?轮|上一条|那句)|"
                   r"(?:上一?轮|上一条|那句|之前说的).{0,12}(?:读|念)")
_SEND_PLAN = re.compile(r"(?:日程|行程|提醒|时间表|安排).{0,12}(?:发我|发给我|列出来|打字|文字|照读)|"
                        r"(?:整理|复述|列出|告诉我|打字|用文字|写下|发我).{0,12}(?:日程|行程|时间表|安排)")
_ASK = re.compile(r"(?:提醒|叫醒|喊|联系|通知|找)我|叫我(?:起床|起来|出门)|(?:到时|到点|点|分钟后)叫我|"
                  r"(?:设置|设个|设一个|定个|帮我设|帮我定).{0,6}(?:预约|提醒|闹钟)|"
                  r"(?:预约|提醒|闹钟).{0,8}(?:改期|改到|改成)|(?:改期|改到|改成).{0,8}(?:预约|提醒|闹钟)")
_CANCEL_REMINDER = re.compile(r"(?:取消|清空|删除).{0,8}(?:预约|提醒|闹钟)|(?:预约|提醒|闹钟).{0,8}(?:取消|清空|删除)|"
                              r"(?:不需要|不必|不用|不要|别)(?:再|给我|帮我|到时|定时|设置)*(?:提醒|叫醒|喊|联系|通知|叫|找)我?")
_REPORT_ACTION = re.compile(r"(?:他|她|别人|同事|朋友|对方|有人|昨天我|之前我|你刚才)(?:刚才|刚|曾经)?(?:说|让|叫|要求|问|会提醒)|"
                            r"(?:如果|假如|举例|翻译|转述|模拟)|(?:我自己|我来|我会|我去)(?:定|设|提醒)|"
                            r"(?:帮我写|文案|例句|原文|这句话|这句|代写|帮我回|提醒我自己)")
_COPY_ONLY = re.compile(r"(?:别|不(?:要|用|许|能)?)(?:给我|替我|帮我|乱)?(?:编造?|捏造|找|瞎编)(?:任何)?(?:理由|借口|原因)")
_WRITING = re.compile(
    r"(?:然后|再|顺便)?(?:请|麻烦你|能不能|可以)?(?:帮我|帮忙|给我|替我)?"
    r"(?:写|拟|起草|列出?|整理)(?:一下|一份|个|份|一封)?"
    r"(?:(?:关于[^，。！？；\n]{1,24}的)?申诉(?:信|书|稿|理由|材料|清单)?|(?:材料|证据|准备|事项)?清单)(?:吧|吗|呀)?"
)
_APART = r"分(?:成)?(?:两|2)条"
_TOGETHER = r"合(?:在|成|到)一条"
COUNTED_READING = rf"(?:语音|声音)(?:{_APART}|{_TOGETHER})(?:逐字|原样)?(?:读|念)"
_READ_PARTS = re.compile(rf"(?:请|帮我)?(?P<only>只)?用{COUNTED_READING}(?:完|出)?[：:\s]*")


def written_task(body):
    """只标注明确要求起草的书面材料，排除他人转述、引文及已有文稿朗读。"""
    outside = QUOTES.sub(" ", body)
    return not _REPORTED.search(outside) and any(
        _WRITING.fullmatch(part[0].strip()) for part in _CLAUSE.finditer(outside)
    )


def reading_request(body):
    """只接受完整的本人分条或合读指令，引文中的「只」不构成交付限制。"""
    body = body.strip().rstrip("。！")
    match = _READ_PARTS.match(body)
    if match and QUOTES.fullmatch(body, match.end()):
        return "voice_only" if match["only"] else "prefer_voice"


def reminder_directive(inputs):
    """按当前组顺序只取最后一项联系指令。引文、转述和用户自己的动作不构成授权。"""
    result = (None, "")
    for item in inputs:
        outside = QUOTES.sub(" ", item.body)
        for clause in _CLAUSE.findall(outside):
            if _REPORT_ACTION.search(clause) or READ_REQUEST.search(clause):
                continue
            if _CANCEL_REMINDER.search(clause):
                result = ("cancel", clause)
            elif _ASK.search(clause):
                result = ("request", clause)
    return result


def delivery_request(inputs):
    """朗读、口头问候和代拟材料都在本轮交付。本人另行约定或取消由 reminder_directive 判定。"""
    if mixed_inputs(inputs):
        return True
    for item in inputs:
        outside = QUOTES.sub("", item.body)
        if READ_REQUEST.search(outside) or _SEND_PLAN.search(outside):
            return True
        if written_task(item.body) or reading_request(item.body):
            return True
        if not _REPORTED.search(outside) and _VOICE.search(outside) and _SAY.search(outside) and GREETING.search(outside):
            return True
    return False


def no_invented_reason(inputs):
    return any(_COPY_ONLY.search(QUOTES.sub("", m.body)) for m in inputs)


def reply_guidance(inputs):
    """本轮的受控提示不带用户正文。坐标、原文及履约核对仍独立执行。"""
    words = "，".join(QUOTES.sub("", m.body) for m in inputs)
    rules = ["主动接话也只用有依据的事实。别编附近店铺、查到的推荐或评价，也别假装和用户线下见过。"
             "没依据时可以关心对方的打算、给假设性建议或问个具体问题。"]
    if re.search(r"上次|那次|上回|之前|还记得|那家|那杯",words):
        rules.append("计划、猜测和问句不能证明发生过。遇到错误前提请温和澄清，不补猜具体名称或经历。")
    if any(written_task(m.body) for m in inputs):
        rules.append("本轮要起草的材料须给出能直接复制的完整文字，单独要材料就选 text。"
                     "缺少细节也先给可填写的稿件，未知项用【待填事项】一类占位，有依据的细节照实写。"
                     "申诉稿写清申请复核的事项、经过、依据和诉求，清单则逐项列出要准备的材料。"
                     "不虚构过错、证据或结果，不能只安慰或追问。另要声音时把口头回应和材料分开。")
        if "申诉" in words and re.search("记录|凭证|证据|附件|截图|录音|录像|截止|提交|扣分|处罚|处分",words):
            rules.append("有具体事实的申诉直接写成一段简短信件。先点明要复核的事项，再照录本人给出的经过，"
                         "最后请对方核对已有依据。保持提交时间与截止时间各自对应，材料名称沿用原词。"
                         "有记录只表示可核对记录，不推测记录来自哪个系统或平台。被批评只请求复核批评。"
                         "只有本人另有明说，才写具体载体、已附材料或受到的处理。照顾否定与更正，"
                         "以最后确认的事实为准。已知事实足够时省略模板、示例和未提到的字段。")
        elif re.search("记录|凭证|证据|附件|截图|录音|录像",words):
            rules.append("事实经过保留原有事项、时间与先后。材料名称逐字引用本人原话。"
                         "不添加任何载体、附件、文件名、未提到的处理结果或额外诉求。")
    if no_invented_reason(inputs) and re.search("拒绝|婉拒|推掉|别给我揽|不想帮|不想去|回绝",words):
        rules.append("对方明确不许编理由。代拟婉拒只用「礼貌表达＋这件事我不能代做」一句，"
                     "不假设忙、没空、工作多，不接别的活。只输出可复制的成句，不加前言、评价或称呼。")
    elif no_invented_reason(inputs):
        rules.append("代拟时只写本人明确给出的内容，不能擅加理由或接下新任务。")
    if reminder_directive(inputs)[0] == "request":
        rules.append("只按本人明确要求的时间和事项填写 future，相对时间用阿拉伯数字加分钟后、小时后或天后。"
                     "时间不清先问。不要声称已设置成功。")
    else:
        rules.append("复述行程、发送提醒文字和朗读引文都只在本轮交付。没有约定主动联系时 future 两项填无，"
                     "正文也不能承诺日后提醒、叫醒或已设置。")
    return "".join(rules)


def requested_count(body):
    """只识别用户明确指定的合并或分条。没有指定时允许模型自由拆合。"""
    outside = QUOTES.sub("",body)
    if _REPORTED.search(outside) or declined(body):
        return None
    together = re.search(rf"同一条语音|{_TOGETHER}语音|(?:语音|声音){_TOGETHER}(?:逐字|原样)?[读念说]",outside)
    apart = re.search(rf"(?:两|2)条语音|语音(?:分别|分开)发(?:两|2)条|(?:语音|声音){_APART}(?:逐字|原样)?[读念说]",outside)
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
