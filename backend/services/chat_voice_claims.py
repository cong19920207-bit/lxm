"""普通聊天的高风险断言核对。只接受本轮可见依据，不检索、不改稿、不代办。"""
import re
import unicodedata

from backend.services.chat_voice_instructions import QUOTES, no_invented_reason, reminder_directive, written_task
from backend.services.chat_voice_decision import number
from backend.utils.future_time_parser import parse_future_time


_PART = re.compile(r"[^，,。！？!?；;～~\n]+[？?]?")
_NOT_EVIDENCE = re.compile(r"[?？]|如果|假如|好像|可能|不确定|听说|打算|想去|计划|准备|没去|没开|不是|并非|"
                           r"记错|说错|取消|(?:读|念|复述|转述|举例|翻译)[一下出]*[：:]")
_UNCERTAIN = re.compile(r"[?？吗么]$|(?:是不是|有没有|哪家|哪杯|不确定|不清楚|没法确认|不知道|记不清|"
                        r"不能确认|不能保证|没法保证|如果|假如|要是|假设|比如|举个例子)")
_FICTION = re.compile(r"(?<![别要不])(?:编|创作|写|讲)[^。！？，,]{0,32}(?:故事|小说|剧本|童话)|假设我们|角色扮演")
# 只处理能具体定位的实体经历、信息来源和商户断言，不能因问候、建议或提到一个地点就拒发。
_PERSONAL = re.compile(
    r"我(?:前几天|这几天|昨天|今天|刚才|刚刚|刚|最近|之前|上次|也|还|在网上|又|就){0,3}"
    r"(?:刷到|搜到|查到|查了|看到.{0,5}(?:推荐|好评|评价)|亲自去过)|"
    r"(?:咱们|我们|我和你|你和我|我俩|咱俩).{0,10}(?:一起去过|一起去的|一起逛过|去过那家|上次去|那天去)|"
    r"我(?:上次|那天|当时|之前|那次)(?:在.{1,12})?(?:点|喝|吃|买)(?:了|过|的|的是)")
_LOCAL = re.compile(
    r"(?:附近|楼下|对面|旁边|家门口|小区|隔壁).{0,10}(?:新开|刚开|开了|有一家)|"
    r"(?:新开|刚开)(?:了)?(?:一?家|一?间).{1,16}(?:店|馆|厅|铺|吧)|"
    r"(?:好多|很多|不少|大家|网上|网友|朋友们).{0,6}(?:都在推|推荐|推那家|安利|好评)|"
    r"(?:评价|口碑|评分|好评率)(?:都|可|还|一直)?(?:特别|非常|挺|很|超|真|蛮|不)?(?:高|好|棒|不错|差)|"
    r"(?:那家|这家|他们家|他家).{0,8}(?:招牌|最火|人气最高|卖得最好)(?:是|叫|的)|"
    r"(?:我记得|就是|那家是).{0,12}(?:对面|附近|旁边).{0,8}(?:那家|店)")
_EXCUSE = re.compile(r"我.{0,12}(?:太忙|很忙|特别忙|比较忙|有点忙|没空|加班|有事|赶不完|堆得|忙不过来|忙着|"
                     r"一堆|腾不出|抽不出|走不开)|(?:因为|由于|手头|手上).{1,18}(?:有|忙|多|紧|赶|堆)")
_EXTRA_WORK = re.compile(r"(?:改天|下次|晚点|回头|之后|不过|但我|我可以|我会|我来).{0,8}"
                         r"(?:帮你|替你|给你|接手|代写|代做)")
_COMPLETE = re.compile(r"(?:已(?:经)?|帮你|给你).{0,9}(?:设(?:置)?好|设置了|定好|设了|订好|加好).{0,7}(?:提醒|闹钟|预约)|"
                       r"(?:提醒|闹钟|预约).{0,8}(?:设(?:置)?好|设置成功|定好|已设|加好了)")
_WILL = re.compile(r"(?:到点|到时|届时|准时|稍后|回头|一会儿?|明天|明早|晚点|[点时分天钟]后|^(?:一定)?会|"
                   r"我(?:会|来|一定|保证|负责|记得|帮你|给你)|我.{0,8}再).{0,15}"
                   r"(?:提醒你|叫醒你|叫你(?:起床|起来|出门|[呀哦啦啊]|$)|喊你|通知你|联系你|给你发(?:消息|提醒)|给你打电话|找你聊)|"
                   r"(?:我会|我来|我帮你|我给你).{0,6}(?:设|定).{0,5}(?:提醒|闹钟)")
_NEGATED = re.compile(r"(?:不|没|别|无法|不能|还没|不会|不用|不再|没有|没法|别忘了).{0,6}"
                      r"(?:提醒|叫|喊|通知|联系|设|定|找你|给你发)")
_REMINDER_ACTION = re.compile(r"提醒|叫醒|喊醒|闹钟|通知|叫(?:他|她|你|用户)起床")
_REMIND_NOW = re.compile(r"^(?:我)?(?:现在|这会儿|先|来)提醒你(?:一下|一句|一声)")
_NO_MORE_WORK = re.compile(r"别.{0,6}揽|不要.{0,6}揽|不接别的|别.{0,6}承诺")
_OFFSET = re.compile(r"([0-9零〇一二两三四五六七八九十百千]{1,6}|半)个?(分钟|小时|天)后")
_ORDER_QUESTION = re.compile(r"(?:哪|什么|叫啥|来着).{0,8}(?:杯|饮料|咖啡|点的)|(?:点的|那杯|喝的).{0,8}(?:哪|什么|叫啥|来着)")
_ORDER_ANSWER = re.compile(r"(?:那杯|上次|当时|那天|点的|喝的).{0,8}(?:是|叫)(.{2,24})|^(?:就是|是|叫)(.{1,18}(?:茶|咖啡|拿铁|果汁|美式|牛奶))")


def _parts(text):
    return _PART.findall(re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)))


def _supported(clause, sources):
    # 说话人要相符，不能把用户的「我家」转成小梦的「我家」。
    claim = re.sub(r"^(?:你刚才说|你说|你提过|你提到)", "", clause).rstrip("啦呀哦呢啊")
    if claim.startswith(("你家", "你的", "你们家")):
        claim = "我" + claim[1:]
    elif claim.startswith(("我家", "我们家", "咱们家")):
        return False
    return bool(claim and any(claim in part for part in sources))


def _offset(text):
    match = _OFFSET.search(text)
    if match:
        try:
            return number(match[1])*{"分钟":1, "小时":60, "天":1440}[match[2]]
        except ValueError:
            return -1


def reminder_plan(inputs, when, action, claim=""):
    """回复发生在预约写入之前。只校验已有计划，绝不以回复为依据创建或修复预约。"""
    intent, clause = reminder_directive(inputs)
    if (intent != "request" or not action or not when
            or not (_REMINDER_ACTION.search(action) or re.search("联系|问候|发消息",action))
            or not re.fullmatch(r"(?:[1-9]\d{0,5}(?:分钟|小时|天)后|(?:今天|明天)\s*\d\d:\d\d)", when)
            or parse_future_time(when) is None):
        return False
    expected = _offset(clause)
    stated = _offset(claim)
    offset = _offset(when)
    if any(t is not None and t != offset for t in (expected,stated)):
        return False
    # 简短、明确的提醒事项不能替换成另一件事。放过指令前置事项和单独的唤醒请求。
    task = re.search(r"提醒我(?:记得|要)?([\u4e00-\u9fff]{2,12})$",clause.rstrip("啦呀哦啊吧"))
    if task and not re.search("今天|明天|后天|[点时分]|一[下声]",task[1]):
        if task[1] not in action:
            return False
        mentioned = re.search(r"提醒你(?:记得|要)?([\u4e00-\u9fff]+)",claim.rstrip("啦呀哦啊吧的"))
        if mentioned and task[1] not in mentioned[1]:
            return False
    return True


def unrequested_reminder(inputs, when, action):
    """未写在正文里的提醒也不能借未来槽生效。其他类型的约定沿用原处理。"""
    return bool(action and _REMINDER_ACTION.search(action) and not reminder_plan(inputs,when,action))


_MATERIAL = re.compile(r"截图|录音|录像|照片|视频|复印件|处罚|处分|罚款|扣分")
_ASSERTS = re.compile(r"附(?:件|上|有)?|依据[:为是]|证据[:为是]|核对|见下|已提交|已提供|"
                      r"撤销|取消|撤回|更正|减轻|受到|作出|给予|相应|相关|对应")
_OPTIONAL = re.compile(r"如有|若有|建议|可选|可(?:以)?附|需要|请附|无需|未附|不附|没附|不作|未受")
_UNCONFIRMED = re.compile(r"没有|没[有找]?到|未提供|找不到|无相关|不存在|丢失|删掉|[?？]|如果|假如|"
                          r"需要|建议|能否|能不能|不确定|不知道|并未|尚未|不涉及")


def _unconfirmed_material(body, evidence):
    """有记录不证明有截图，被批评也不证明受了处分。建议、待填项和举例不算事实。"""
    for clause in _parts(re.sub(r"【[^】]*】", " ", body)):
        if not _ASSERTS.search(clause) or _OPTIONAL.search(clause) or _UNCERTAIN.search(clause):
            continue
        for kind in set(_MATERIAL.findall(clause)):
            latest = next((line for line in reversed(evidence) if kind in line), "")
            if not latest or _UNCONFIRMED.search(latest) or "无"+kind in latest or "没"+kind in latest:
                return True
    return False


def claim_issue(plan, items, targets, mapping, future):
    """调用方已逐字比对过目标及其位置。仅该位置是引文，其他气泡仍需逐项核实。"""
    literal = {n for t in targets.items if t.matched and t.kind=="verbatim" for n in mapping[t.ref]}
    body = "".join("。" if i in literal else m.content for i,m in enumerate(items,1))
    inputs = plan.turn.inputs
    words = [QUOTES.sub("", m.body) for m in inputs]
    authoring = no_invented_reason(inputs)
    no_more_work = any(_NO_MORE_WORK.search(s) for s in words)
    fiction = any(_FICTION.search(s) for s in words) and not authoring
    evidence = [QUOTES.sub("", m.content) for m in plan.history if m.role=="user"] + words
    clauses = [part for s in evidence for part in _parts(s)]
    if not fiction and any(written_task(m.body) for m in inputs) and _unconfirmed_material(body, clauses):
        return "unsupported_fact"
    sources = [part for part in clauses if not _NOT_EVIDENCE.search(part)]
    recall = any(_ORDER_QUESTION.search(s) for s in words)
    for clause in _parts(body):
        if _UNCERTAIN.search(clause):
            continue
        if not _NEGATED.search(clause):
            if _COMPLETE.search(clause):
                return "reminder_claim"
            if (_WILL.search(clause) and not _REMIND_NOW.search(clause)
                    and not (future and reminder_plan(inputs,future.time_natural,future.action,clause))):
                return "reminder_claim"
        if no_more_work and _EXTRA_WORK.search(clause) and not re.search("不|没法|不能|无法",clause):
            return "extra_commitment"
        if not fiction:
            if _PERSONAL.search(clause) and not re.search(r"没.{0,4}(?:一起|去|查|刷|点)",clause):
                return "unsupported_fact"
            if (_LOCAL.search(clause) or authoring and _EXCUSE.search(clause)) and not _supported(clause,sources):
                return "unsupported_fact"
            if recall and (order := _ORDER_ANSWER.search(clause)):
                value = (order[1] or order[2]).rstrip("啦呀哦呢啊")
                if value and not any(value in s and re.search("点|喝|选|买",s) for s in sources):
                    return "unsupported_fact"
    return None
