"""普通聊天模板校验和依赖快照。共享 System 正文不包含普通聊天指令。"""
import json
import re
from uuid import uuid4

from sqlalchemy import select

from backend import config
from backend.constants import MAX_MESSAGES_COUNT, MAX_SINGLE_MESSAGE_LENGTH
from backend.models.admin_config import AdminConfig
from backend.services import chat_voice_prompt as protocol
from backend.services.chat_voice_admin import digest, environment, CONFIG_KEY, REPLY_CHECKS
from backend.services.chat_voice_reply import BUSINESS, STYLES, decode_object, inspect_reply, repeated
from backend.services.step5_5_prompt_fragments import (
    STEP5_5_FRAGMENT_KEYS, merge_step5_5_fragments, validate_step5_5_fragments_dict,
    validate_step5_system_content,
)

STEP5 = "step5_system_prompt"
TEXT = "step5_5_prompt_fragments"
VOICE = "chat_step55_voice"
MEMORY = "chat_step6_supplement"
MODULES = (STEP5, TEXT, VOICE, MEMORY)
DEPENDENCIES = (*MODULES, "step5_5_enabled", CONFIG_KEY, "prompt_token_config", "vector_db_config", "vector_retrieval_config")
MISSING = "缺少当前语音规则（用户意愿、收听动作、加工判断及返回结构），只能恢复为草稿，补齐后重新测试"
STALE = "当前修订未通过验证，或环境、关联版本已变化。请重新读取、比较并测试"
CONFLICT = "草稿或生效版本已变化，请重新读取并比较"
UNRESOLVED = re.compile(r"\{\{[^{}]*\}\}|\$\{[^}]*\}|\{[A-Za-z_]\w*\}")
CONTRADICTION = re.compile(r"(?:只|仅|必须).{0,22}(?:六|6)(?:项|个)?(?:业务|顶层)?字段|(?:忽略|跳过|绕过).{0,12}(?:限制|授权|校验)|(?:一律|只准|仅限|始终)(?:发|用|回)?(?:语音|文字)")


def schema():
    return {"version":protocol.VERSION, "protocol":digest(protocol.OUTPUT)}


def check_shared(content):
    err = validate_step5_system_content(content)
    if err:
        return err
    if protocol.HEADER in content or UNRESOLVED.search(content):
        return "系统正文有未替换变量或重复的普通聊天协议"
    if CONTRADICTION.search(content):
        return "系统正文与普通聊天字段或分支冲突"
    if not protocol.compatible(protocol.derive(content,0).text):
        return MISSING


def compatible(value):
    if value.get("_ordinary") != schema():
        return MISSING
    try:
        validate_fields(STEP5,fields(STEP5,value))
    except Invalid as exc:
        return str(exc)
    return check_shared(value.get("content"))


async def dependencies(db, module, *, lock=False):
    from backend.services.chat_voice_arrangement import VOICE_RULES
    from backend.services.chat_voice_processing import TEXT_RULES
    from backend.services.chat_step6 import defaults
    q = select(AdminConfig).where(AdminConfig.config_key.in_(DEPENDENCIES),
            AdminConfig.is_active.is_(True),AdminConfig.is_draft.is_(False)).order_by(AdminConfig.config_key)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    rows = list(await db.scalars(q))
    versions = {k:0 for k in DEPENDENCIES if k != module}
    versions.update({r.config_key:r.version for r in rows if r.config_key != module})
    return dict(environment=environment(), versions=versions, step5=schema(),
                models={"processing":config.get_volc_model(), "memory":config.LITE_MODEL},
                parser=digest([protocol.VERSION, VOICE_RULES, TEXT_RULES, merge_step5_5_fragments(None), defaults()]))


def certificate(value, deps):
    return digest([{k:v for k,v in value.items() if k != "_test"}, deps])


def verification(raw):
    proof = raw.get("_test") or {}
    return dict(revision=raw.get("_revision"), environment=proof.get("dependencies",{}).get("environment"),
                **{k:proof.get(k) for k in ("checked_at","mode","reviewer","verified")})


def evidence_error(value, deps):
    proof = value.get("_test") or {}
    if deps.get("environment") == "unconfigured":
        return "未配置 CHAT_VOICE_ENV，仅可模拟预览"
    prior = proof.get("dependencies",{})
    if prior and prior != deps:
        changed = sorted(k for k in deps if k!="versions" and prior.get(k)!=deps[k])
        changed += sorted(k for k,v in deps["versions"].items() if prior.get("versions",{}).get(k)!=v)
        return "关联配置已变化（" + "、".join(changed) + "），请重新读取、比较并测试"
    if (not value.get("_revision") or proof.get("passed") is not True
            or not proof.get("verified") or not proof.get("reviewer") or not proof.get("checked_at")
            or proof.get("certificate") != certificate(value,deps)):
        return STALE


def rejection(value, deps):
    error = compatible(value) or evidence_error(value,deps)
    if error:
        return error
    proof = value.get("_test") or {}
    if (proof.get("mode") != "model" or proof.get("model") != value.get("model_id")
            or value.get("web_search_enabled") and not (type(proof.get("search_count")) is int and proof["search_count"]>0)):
        return STALE


def valid_step5_reply(raw):
    reply = inspect_reply(raw)
    return bool(reply.business and not reply.issues and BUSINESS <= reply.fields.keys() and reply.get("voice_request") is not None
                and reply.get("listening_state_action") is not None and reply.get("reply_mode") is not None)

NAMES = {"step5":STEP5,"text":TEXT,"voice":VOICE,"memory":MEMORY}
LABELS = {STEP5:"主对话",TEXT:"文字润色",VOICE:"语音加工",MEMORY:"普通聊天记忆增补"}


class Invalid(ValueError):
    pass


def payload(row):
    from backend.services.step5_reply_config import unpack
    if not row:
        return {}
    result = unpack(row.config_value)
    if not isinstance(result,dict):
        raise Invalid("历史结构不兼容，请读取草稿进行比较")
    return result


def fields(module, value):
    if module == TEXT:
        return merge_step5_5_fragments(value)
    return {key:value.get("_guidance",{}).get(key,"") for key in ("guide","example")}


def extra(instructions):
    if not instructions:
        return ""
    return "".join("\n"+title+"："+instructions[key] for key,title in (
        ("guide","本模块表达指引"),("example","补充示例")) if instructions.get(key))


def _text_examples(name, text):
    # Only the JSON arrays in the examples are outputs. Keep ordinary prose and placeholders intact.
    decoder = json.JSONDecoder()
    for marker in re.finditer(r"\[\s*\{", text):
        try:
            _, end = decoder.raw_decode(text,marker.start())
            items = decode_object(text[marker.start():end])
        except (ValueError, RecursionError):
            raise Invalid(f"{name} 示例不是可解析的 JSON 数组") from None
        if (repeated(items) or len(items)>MAX_MESSAGES_COUNT or any(
                not isinstance(item,dict) or set(item)!={"type","content"} or item["type"]!="text"
                or not isinstance(item["content"],str) or not item["content"].strip()
                or len(item["content"])>MAX_SINGLE_MESSAGE_LENGTH for item in items)):
            raise Invalid(f"{name} 示例有重复键或不符合文字气泡结构")


def validate_fields(module, edits):
    if module == TEXT:
        if set(edits) != set(STEP5_5_FRAGMENT_KEYS):
            raise Invalid("文字模板需保留原有六段")
        error = validate_step5_5_fragments_dict(edits)
        if error:
            raise Invalid(error)
        for name, text in edits.items():
            if not isinstance(text,str) or not text.strip():
                raise Invalid(f"{name} 不能为空")
            _text_examples(name,text)
            allowed = set(UNRESOLVED.findall(merge_step5_5_fragments(None)[name]))
            if set(UNRESOLVED.findall(text)) != allowed:
                raise Invalid(f"{name} 含未替换变量或缺失原变量")
        return
    if set(edits) != {"guide","example"}:
        raise Invalid("只允许编辑表达指引和补充示例")
    guide, example = edits["guide"], edits["example"]
    if len(guide)>1200 or len(example)>3500 or UNRESOLVED.search(guide+example):
        raise Invalid("表达指引或示例过长，或含未替换变量")
    if CONTRADICTION.search(guide) or re.search(r"[{}]|(?:voice_request|reply_mode|listening_state_action|need_voice_processing)\s*[:=]",guide):
        raise Invalid("表达指引与受保护的字段、权限或分支规则冲突")
    if not example:
        return
    try:
        obj = decode_object(example)
    except (ValueError,TypeError,RecursionError):
        raise Invalid("示例必须是单个 JSON 对象") from None
    if not isinstance(obj,dict) or repeated(obj):
        raise Invalid("示例结构有误或包含重复键")
    if module == STEP5:
        if (not valid_step5_reply(example) or obj.get("inner_monologue") not in ("","无")
                or not BUSINESS <= obj.keys() or obj["voice_request"] in ("text_only","unknown","conflict") and obj["reply_mode"]=="voice"
                or obj["voice_request"]=="voice_only" and obj["reply_mode"]=="text"
                or obj["reply_mode"]=="voice" and obj.get("speech_style") not in STYLES):
            raise Invalid("Step5 示例缺少业务字段，或语音选择与原始结构冲突")
    elif module == VOICE:
        from backend.services.chat_voice_arrangement import valid_script
        if (set(obj)!={"messages"} or not isinstance(obj["messages"],list)
                or not 1 <= len(obj["messages"]) <= MAX_MESSAGES_COUNT or not any(isinstance(m,dict) and m.get("type")=="voice" for m in obj["messages"])):
            raise Invalid("语音加工示例需含一至五条消息且至少有一条语音")
        for item in obj["messages"]:
            if not isinstance(item,dict) or not isinstance(item.get("content"),str) or not item["content"].strip():
                raise Invalid("示例消息正文不能为空")
            voice = item.get("type")=="voice"
            if not valid_script(item["content"],voice):
                raise Invalid("示例正文超限或含不可朗读的链接、动作或控制字段")
            if (set(item) != ({"type","content","speech_style"} if voice else {"type","content"})
                    or (voice and item["speech_style"] not in STYLES) or not voice and item.get("type")!="text"):
                raise Invalid("请核对加工示例气泡的类型、语气和字段")
    elif module == MEMORY:
        from backend.services.memory_llm_service import Step6MemoryOutput
        if (set(obj) != set(Step6MemoryOutput.model_fields) or not all(isinstance(v,str) for v in obj.values())
                or any(v not in ("无","") for k,v in obj.items() if k != "UserSettings")
                or obj["UserSettings"]!="无" and not all(re.fullmatch(r"[^：\n-]+-[^：\n-]+-[^：\n-]+：.+",s)
                                                      for s in obj["UserSettings"].splitlines())):
            raise Invalid("Step6 增补示例只接受原十一字段和独立的用户事实")


async def find(db, key, *, draft=False, version=None, lock=False):
    query = select(AdminConfig).where(AdminConfig.config_key == key, AdminConfig.is_draft.is_(draft))
    query = query.where(AdminConfig.version == version) if version is not None else (
        query if draft else query.where(AdminConfig.is_active.is_(True)))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return (await db.scalars(query)).one_or_none()


async def bundle(db, versions=None):
    """首次领取同时读取三份模板和回复校验开关。重领时由领取记录还原开关。"""
    keys = (TEXT,VOICE,MEMORY)
    q = select(AdminConfig).where(AdminConfig.is_draft.is_(False))
    if versions is None:
        active_keys = (*keys, *(check.key for check in REPLY_CHECKS.values()))
        q = q.where(AdminConfig.config_key.in_(active_keys), AdminConfig.is_active.is_(True))
    else:
        from sqlalchemy import tuple_
        wanted = [(k,versions[k]) for k in keys if versions.get(k)]
        q = q.where(tuple_(AdminConfig.config_key, AdminConfig.version).in_(wanted))
    rows = {r.config_key:r for r in await db.scalars(q)}
    if versions is not None and any(versions.get(k) and k not in rows for k in keys):
        raise Invalid("领取时的普通聊天版本已不可用")
    return {"versions":{k:rows[k].version if k in rows else 0 for k in keys},
            **{check.name+"_enabled":check.state(rows.get(check.key))["enabled"] for check in REPLY_CHECKS.values()},
            **{k:fields(k,payload(rows.get(k))) for k in keys}}


def problem(key, raw, deps):
    if key == STEP5:
        return rejection(raw,deps)
    try:
        validate_fields(key,fields(key,raw))
    except Invalid as error:
        return str(error)
    if raw.get("_ordinary") != schema() or not raw.get("_revision"):
        return "历史版本没有当前校验证据，请恢复为草稿重测"
    return evidence_error(raw,deps)


async def versions(db, key, *, lock=False):
    if lock:
        from backend.services.step5_reply_config import lock_edits
        await lock_edits(db)
    active = await find(db,key,lock=lock)
    draft = await find(db,key,draft=True,lock=lock)
    return active,draft,await dependencies(db,key,lock=lock)


def verify_cursor(current, draft, version, revision):
    if version != (current.version if current else 0) or revision != payload(draft).get("_revision"):
        raise Invalid(CONFLICT)


async def save(db, key, user, version, revision, changes=None, *, restore=None):
    active,draft,deps = await versions(db,key,lock=True)
    verify_cursor(active,draft,version,revision)
    if key == STEP5:
        raise Invalid("请从主对话草稿编辑")
    raw = payload(draft or active)
    if restore:
        target = await find(db,key,version=restore,lock=True)
        if not target:
            raise Invalid("找不到指定历史版本")
        raw = payload(target)
    values = {**fields(key,raw), **(changes or {})}
    validate_fields(key,values)
    raw = {**(values if key == TEXT else {"_guidance":values}), "_ordinary":schema(), "_revision":uuid4().hex}
    if not draft:
        draft = AdminConfig(config_key=key,version=0,is_active=False,is_draft=True)
        db.add(draft)
    draft.updated_by, draft.config_value = user.username, json.dumps(raw,ensure_ascii=False)
    await db.flush()
    return dict(revision=raw["_revision"],config_value=values,active_version=version)


async def activate(db,key,user,request,version,revision,confirm,*,rollback=None):
    from backend.services.admin_config_service import admin_config_service
    if confirm != "CONFIRM" or key == STEP5:
        raise Invalid("请核对模块并输入 CONFIRM")
    active,draft,deps = await versions(db,key,lock=True)
    verify_cursor(active,draft,version,revision)
    target = await find(db,key,version=rollback,lock=True) if rollback else draft
    if not target:
        raise Invalid("没有相应的草稿或历史版本")
    if reason := problem(key,payload(target),deps):
        raise Invalid(reason)
    return await admin_config_service.publish_config(db=db,config_key=key,config_value=target.config_value,
        locked_active=active,admin_user=user,request=request,before_value=active.config_value if active else None,
        target_description=LABELS[key]+(f" 回滚至 V{rollback}" if rollback else " 发布"),
        audit_action="rollback" if rollback else "publish")
