"""普通聊天模板校验和依赖快照。共享 System 正文不包含普通聊天指令。"""
import json
import re

from sqlalchemy import select

from backend.models.admin_config import AdminConfig
from backend.services import chat_voice_prompt as protocol
from backend.services.chat_voice_admin import digest, environment, CONFIG_KEY
from backend.services.chat_voice_reply import inspect_reply
from backend.services.step5_5_prompt_fragments import validate_step5_system_content

STEP5 = "step5_system_prompt"
TEXT = "step5_5_prompt_fragments"
VOICE = "chat_step55_voice"
MEMORY = "chat_step6_supplement"
MODULES = (STEP5, TEXT, VOICE, MEMORY)
DEPENDENCIES = (*MODULES, "step5_5_enabled", CONFIG_KEY, "prompt_budget_config", "vector_db_config")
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
    return check_shared(value.get("content"))


async def dependencies(db, module, *, lock=False):
    from backend.services.chat_voice_arrangement import VOICE_RULES
    from backend.services.chat_step6 import defaults
    q = select(AdminConfig).where(AdminConfig.config_key.in_(DEPENDENCIES),
            AdminConfig.is_active.is_(True),AdminConfig.is_draft.is_(False)).order_by(AdminConfig.config_key)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    rows = list(await db.scalars(q))
    versions = {k:0 for k in DEPENDENCIES if k != module}
    versions.update({r.config_key:r.version for r in rows if r.config_key != module})
    return dict(environment=environment(), versions=versions, step5=schema(),
                parser=digest([protocol.VERSION, VOICE_RULES, defaults()]))


def certificate(value, deps):
    return digest([{k:v for k,v in value.items() if k != "_test"}, deps])


def rejection(value, deps):
    error = compatible(value)
    if error:
        return error
    proof = value.get("_test") or {}
    if (not value.get("_revision") or proof.get("passed") is not True
            or proof.get("model") != value.get("model_id") or proof.get("certificate") != certificate(value,deps)
            or value.get("web_search_enabled") and not (type(proof.get("search_count")) is int and proof["search_count"]>0)):
        return STALE


def valid_step5_reply(raw):
    reply = inspect_reply(raw)
    return bool(reply.business and not reply.issues and reply.get("voice_request") is not None
                and reply.get("listening_state_action") is not None and reply.get("reply_mode") is not None)
