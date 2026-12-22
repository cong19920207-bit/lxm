"""普通聊天的事实归属。只接受有完整陈述或可验证改期依据的用户条目。"""
from dataclasses import dataclass, field
from datetime import date, timedelta
import re
import unicodedata

from sqlalchemy import select

from backend.models import ChatGroupAttempt as Attempt, ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration as Gen, ChatUserState
from backend.models.memory_control import MemoryOperation
from backend.services.chat_step6 import Input, local_date
from backend.services.chat_step6_window import digest, invalid, reference, sources, statements
from backend.services.chat_voice_instructions import READ_REQUEST, delivery_request, reminder_directive
from backend.services.memory_runtime_service import MemoryControlError
from backend.utils.character_knowledge_validate import build_doc_id, validate_key, validate_value


_DAY = re.compile(r"(\d{4})[-年](\d{1,2})[-月](\d{1,2})日?|([下本这]?)(?:周|星期)([一二三四五六日天])|今天|昨天|明天|后天")
_CHANGE = re.compile(r"^(?:我(?:的)?)?(.{0,25}?)(?:改到|改成|改为|变成|调整到|推迟到|提前到|是)(.+?)了?(?:[,，]不是(.+))?[。！!]?$")
_RETRACT = re.compile(r"不去|取消|改[为成到]|改期|作废|不要了|弄错|说错|不再|并非|不是|更正|调整到|推迟到|提前到")
_QUOTED = re.compile(r'[「」『』“”"‘’\x60]|原文[：:]|' + READ_REQUEST.pattern)
_AMBIGUOUS = re.compile(r"听不清|没听清|不确定|没听到|听错|可能|也许|好像|[？?]|如果|假如")


def explicit_cancel(material):
    return any(not _QUOTED.search(item.body) and re.search(r"取消|清空|别再提醒|不用提醒", item.body)
               for item in material.current)


def delivery_only(material):
    """引用与分项交付本身没有预约含义。引号内的话不能提供预约或取消依据。"""
    return delivery_request(material.current) and reminder_directive(material.current)[0] is None


def _clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。!，,")


def _date(match, base):
    if match[1]:
        return date(*(int(match[i]) for i in (1, 2, 3)))
    if match[5]:
        offset = "一二三四五六日天".index(match[5])
        return base + timedelta(days=min(6, offset) - base.weekday() + (7 if match[4] == "下" else 0))
    return base + timedelta(days={"今天":0, "明天":1, "后天":2, "昨天":-1}[match[0]])


def _atom(text, at):
    """保持主语、时态与否定。时间只能在所属消息的原受理日解析。"""
    text = re.sub(r"^(?:用户|本人|我)(?!们)", "", _clean(text))
    text = re.sub(r"^(?:也|还)?(?:刚刚|刚)?", "", text)
    if not text or _AMBIGUOUS.search(text) or _QUOTED.search(text):
        return None
    matches = list(_DAY.finditer(text))
    if len(matches) > 1:
        return None
    if not matches:
        return (None, text, False)
    m = matches[0]
    base = date.fromisoformat(local_date(at))
    try:
        day = _date(m, base)
    except (ValueError, OverflowError):
        return None
    before, after = text[:m.start()], text[m.end():]
    plan = before in ("计划", "计划于", "打算", "准备", "将", "将于") or (
        not before and (day > base or after.startswith(("去","要去","前往","打算"))))
    if before in ("计划", "计划于", "打算", "准备", "将", "将于", "于"):
        before = ""
    if plan:
        after = re.sub(r"^(?:要去|前往|去|在)", "", after)
    event = before + after
    if not event or (plan and re.search(r"已经|已完成|去了|过了|结束了", event)):
        return None
    return (day, event, plan)


def _short_sport(text):
    match = re.fullmatch(r"喜欢[打踢]([\u4e00-\u9fff]{1,5}球)", text)
    return "喜欢" + match[1] if match else None


def _restates(source, candidate):
    """仅识别有明确依据的等价表达或省略，成功时仍写原句的动作和数量。"""
    if source[0] is not None or candidate is None or candidate[0] is not None:
        return False
    pet = re.fullmatch(r"(家里|家中|家)?(?:饲养|养)了([一二三四五六七八九十两0-9]+只[\u4e00-\u9fff]{1,6})", source[1])
    if pet:
        return any(candidate[1] == (pet[1] or "") + verb + pet[2] for verb in ("养了", "饲养了", "有"))
    return candidate[1] == _short_sport(source[1])


def _correction(text, prior, at):
    """无主语的『改到周四』仅在能唯一确定原计划时使用。"""
    change = _CHANGE.fullmatch(_clean(text))
    if not change or not _DAY.fullmatch(change[2]):
        return None
    topic, when, denied = change.groups()
    matches = []
    for (day, event, plan), evidence in prior.items():
        if not plan or not day or (topic and not event.endswith(topic)):
            continue
        if denied and (not _DAY.fullmatch(denied) or _date(_DAY.fullmatch(denied),day) != day):
            continue
        matches.append((day, event, evidence))
    if len(matches) != 1:
        return None
    day, event, evidence = matches[0]
    match = _DAY.fullmatch(when)
    base = day if match[5] and not match[4] else date.fromisoformat(local_date(at))
    return (_date(match,base),event,True), evidence


def _preference(value):
    """只比较同一对象的显式肯定、否定。不从片段推断用户偏好。"""
    value = re.sub(r"^(?:用户|本人|我)(?!们)", "", _clean(value))
    matched = re.fullmatch(r"(不)?(喜欢|爱)(.+?)了?", value)
    if matched:
        return (matched[2],matched[3]), bool(matched[1])


def _opposite(previous, current):
    a,b = _preference(previous), _preference(current)
    if not a or not b or a[1] == b[1]:
        return False
    left, right = "".join(a[0]), "".join(b[0])
    return left == right or _short_sport(left) == right or _short_sport(right) == left


def _facts(material):
    claims, context = {}, {}
    for earlier in material.antecedents:
        for clause in statements(earlier.body):
            fact = _atom(clause, earlier.accepted_at)
            if fact and fact[0] and fact[2]:
                context[fact] = (earlier,)
    for item in sorted(material.previous + material.current, key=lambda x:x.order):
        if _QUOTED.search(item.body):
            continue
        try:
            change_clause = re.split(r"[,，](?!不是)|[。；;]", item.body, maxsplit=1)[0]
            changed = _correction(change_clause, claims, item.accepted_at)
            if not changed and item in material.current and not any(k[2] for k in claims):
                changed = _correction(change_clause, context, item.accepted_at)
        except (ValueError, OverflowError):
            changed = None
        if changed:
            atom, antecedent = changed
            claims = {k:v for k,v in claims.items() if k[1] != atom[1]}
            claims[atom] = (*antecedent,item)
        elif _RETRACT.search(item.body):
            # 不猜测省略的指代。取消或改期只能使原有计划失效，不能产生肯定事实。
            claims = {k:v for k,v in claims.items() if not k[2] and k[0] is None
                      and not any(word in item.body for word in _topics(k[1]))}
        for clause in statements(item.body):
            if _RETRACT.search(clause):
                continue
            atom = _atom(clause, item.accepted_at)
            if atom is None:
                continue
            if atom[0] and atom[2]:
                claims = {k:v for k,v in claims.items() if k == atom or k[1] != atom[1]}
            elif not atom[0] and _preference(atom[1]):
                claims = {k:v for k,v in claims.items() if k[0] or not _opposite(k[1],atom[1])}
            claims[atom] = tuple(dict.fromkeys((*claims.get(atom,()), item)))
    return claims


def _topics(value):
    # 片段只可否决冲突，不能成为采纳证据。
    return {value[i:i+2] for i in range(len(value)-1)}


def _fail(reason):
    raise MemoryControlError(20127, reason)


@dataclass(frozen=True)
class Proof:
    uid: int
    generation: str
    current: frozenset
    evidence: tuple[Input, ...] = field(repr=False)
    doc_id: str
    fingerprint: str
    value: str = field(repr=False)
    context: frozenset = frozenset()
    independent: bool = False

    @property
    def order(self):
        return max(item.order for item in self.evidence)

    @property
    def origin(self):
        kinds = {i.message_id in self.current for i in self.evidence}
        if self.context:
            return "current"
        return "both" if len(kinds) > 1 else "current" if True in kinds else "previous"

    @property
    def source_entry(self):
        ids = ",".join(str(i.message_id) for i in self.evidence)
        return f"text:{self.order:020d}:" + digest(f"{ids}/{self.doc_id}/{self.fingerprint}")[:38]

    def audit(self):
        return dict(doc_id=self.doc_id, fact=self.fingerprint, origin=self.origin,
                    sources=[i.message_id for i in self.evidence], order=self.order)

    async def verify(self, db, identity, actor, source_entry):
        """在稳定键写入意图的同一事务内复核。锁外才执行向量网络请求。"""
        if (identity.memory_type != "user" or identity.owner_user_id != self.uid or actor != self.uid
                or identity.doc_id != self.doc_id or source_entry != self.source_entry):
            _fail("chat_owner_mismatch")
        owner = await db.get(ChatUserState, self.uid, with_for_update=True)
        gen = await db.get(Gen, self.generation, with_for_update=True)
        attempt = await db.get(Attempt, self.generation, with_for_update=True)
        if not (owner and gen and gen.user_id == self.uid and gen.state == "success"
                and attempt and attempt.user_id == self.uid):
            _fail("chat_source_removed")
        frozen = (attempt.delivery or {}).get("memory", {})
        selected = {r["id"]:r for r in frozen.get("selected", [])}
        rows = await sources(db, self.uid, [item.message_id for item in self.evidence], lock=True)
        for item in self.evidence:
            entry = rows.get(item.message_id)
            history = item.message_id in self.context
            old = item.message_id not in self.current and not history
            if old and self.independent:
                # 已有可独立证明的当轮原话，撤回旧句不影响其效力。
                continue
            if invalid(entry, old=old):
                _fail("chat_source_removed")
            row, effective, _, group, _, accepted, _ = entry
            if (row.content != item.body or row.sort_seq != item.order or item.group_id != group.group_id
                    or accepted != item.accepted_at or (old and selected.get(row.id) != reference(entry))
                    or (history and effective.state_revision >= gen.state_revision)
                    or (not old and not history and effective.generation_id != self.generation)):
                _fail("chat_source_changed")
        if identity.current_operation_id:
            op = await db.get(MemoryOperation, identity.current_operation_id, with_for_update=True)
            previous = (op.receipt_summary or {}).get("source_entry", "") if op else ""
            token = re.fullmatch(r"text:(\d{20}):[a-f0-9]{38}", previous or "")
            if token and int(token[1]) >= self.order:
                _fail("chat_newer_value")
            if not token and (not op or op.created_at > gen.decision_at):
                _fail("chat_external_update")
        later = list(await db.scalars(select(Log.content).where(Log.user_id == self.uid, Log.role == "user",
            Log.delivery_status == "delivered", Log.skipped_in_prompt.is_(False), Log.sort_seq > self.order)
            .order_by(Log.sort_seq).limit(51).with_for_update()))
        if len(later) > 50:
            _fail("chat_order_unverified")
        for body in later:
            if _QUOTED.search(body):
                continue
            if any(_opposite(self.value,part) for part in statements(body)):
                _fail("chat_later_correction")
            if _RETRACT.search(body) and (_DAY.search(self.value) or any(t in body for t in _topics(self.value))):
                _fail("chat_later_correction")


def screen(uid, material, output):
    """核对完整值和全部来源；与模型的排序及键名无关。"""
    from backend.services.memory_llm_service import parse_kv_lines
    current = frozenset(m.message_id for m in material.current)
    claims = _facts(material)
    proofs, records, lines, seen = {}, [], {}, set()
    for key, value in parse_kv_lines(output.UserSettings):
        if validate_key(key) or validate_value(value):
            records.append(dict(origin="unknown", reason="invalid", sources=[]))
            continue
        doc = build_doc_id("user",key,uid)
        exact, alternatives = [], []
        for atom, items in claims.items():
            candidate = _atom(value, items[-1].accepted_at)
            if atom == candidate:
                exact.append((atom, items))
            elif _restates(atom, candidate):
                alternatives.append((atom, items))
        matches = exact or alternatives
        if len(matches) != 1:
            records.append(dict(doc_id=doc, fact=digest(_clean(value)), origin="unknown",
                                sources=[], reason="unproven"))
            continue
        atom, items = matches[0]
        if not exact:
            value = "用户" + atom[1]
        fingerprint = digest(_clean(value))
        context = frozenset(i.message_id for i in items if i in material.antecedents)
        independent = any(i.message_id in current and any(_atom(part, i.accepted_at) == atom
                          for part in statements(i.body)) for i in items)
        proof = Proof(uid,material.generation_id,current,items,doc,fingerprint,value,context,independent)
        if atom in seen:
            records.append(dict(proof.audit(), reason="duplicate"))
            continue
        seen.add(atom)
        prior = proofs.get(doc)
        if prior:
            if prior.order >= proof.order:
                records.append(dict(proof.audit(), reason="conflict"))
                if prior.order == proof.order:
                    records.append(dict(prior.audit(), reason="conflict"))
                    proofs.pop(doc)
                    lines.pop(doc)
                continue
            records.append(dict(prior.audit(), reason="superseded"))
        proofs[doc] = proof
        lines[doc] = key + "：" + value
    changes = {"UserSettings":"\n".join(lines.values()) or "无"}
    if material.previous or any(_QUOTED.search(i.body) for i in material.current):
        # 混合输入不为角色或关系签发旧来源。只接受本轮明确提供的本人称呼。
        for name in output.__class__.model_fields:
            if name not in ("InnerMonologue", "UserSettings"):
                changes[name] = "无"
        for item in material.current:
            if _QUOTED.search(item.body):
                continue
            for name, pattern in (("UserRealName",r"我(?:的名字是|叫)"),("UserHobbyName",r"(?:以后)?叫我")):
                value = getattr(output,name)
                if re.fullmatch(pattern+re.escape(value),_clean(item.body)):
                    changes[name] = value
    return output.model_copy(update=changes), proofs, records

class CheckedWriter:
    """保持四路业务写入，只对聊天用户事实绑定稳定的消息证据。"""
    def __init__(self, writer, proofs):
        self.writer, self.proofs = writer, proofs

    async def upsert(self, **kwargs):
        if kwargs["memory_type"] == "user":
            doc = build_doc_id("user", kwargs["key"], kwargs["user_id"])
            proof = self.proofs.get(doc)
            if not proof or proof.value != kwargs["value"] or kwargs["source"] != "text":
                _fail("chat_fact_unproven")
            kwargs.update(source_entry=proof.source_entry, chat_proof=proof)
        return await self.writer.upsert(**kwargs)


async def record(db, snapshot, proofs, skipped, result):
    """与标量写入同一事务。只保存事实摘要、授权消息引用与原写入回执标识。"""
    uid, material = snapshot.user_id, snapshot.chat_material
    state = await db.get(ChatUserState, uid, with_for_update=True)
    gen = await db.get(Gen, material.generation_id, with_for_update=True)
    attempt = await db.get(Attempt, material.generation_id, with_for_update=True)
    if not (state and gen and gen.user_id == uid and gen.state == "success" and gen.round_id == snapshot.round_id
            and attempt and attempt.user_id == uid):
        _fail("chat_source_removed")
    memory = (attempt.delivery or {}).get("memory", {})
    if memory.get("owner") != gen.generation_id:
        _fail("chat_source_removed")
    records = list(skipped)
    for item in result["items"]:
        if item["memory_type"] != "user":
            continue
        proof = proofs[item["doc_id"]]
        records.append(dict(proof.audit(), reason=item.get("reason"), result=item["source_result"],
                            receipt=item.get("internal_operation_id"), index=item.get("index_result")))
    data = {**memory, "facts":records}
    latest = await db.scalar(select(Gen.generation_id).where(Gen.user_id == uid, Gen.state == "success")
                             .order_by(Gen.state_revision.desc()).limit(1).with_for_update())
    current = await sources(db, uid, [m.message_id for m in material.current], lock=True)
    available = all(not invalid(current.get(m.message_id), old=False)
                    and current[m.message_id][0].content == m.body
                    and current[m.message_id][1].generation_id == material.generation_id for m in material.current)
    # Future 来自只含当轮的 Step5，不能用 Step6 的旧请求填充或覆盖后续预约。
    allow = available and latest == gen.generation_id and not memory.get("relationship_handled")
    data["relationship_handled"] = True
    data["relationship_skipped"] = not allow
    attempt.delivery = {**attempt.delivery, "memory":data}
    return allow
