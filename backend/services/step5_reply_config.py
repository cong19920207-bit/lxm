"""The Step 5 body, model and thinking mode form a single published version."""
from dataclasses import dataclass, field
from datetime import datetime
import json
from uuid import uuid4

from sqlalchemy import select

from backend import config
from backend.services import chat_prompt_governance as governance
from backend.models.admin_config import AdminConfig
from backend.models.memory_config import MemoryConfigHead
from backend.services.admin_config_service import admin_config_service
from backend.services.memory_config_publication import _insert_once

KEY = 'step5_system_prompt'
CHARACTER_MODEL = 'doubao-seed-character-260628'
TURBO_MODEL = 'doubao-seed-2-1-turbo-260628'
MODELS = (config.LITE_MODEL, CHARACTER_MODEL, TURBO_MODEL)
EFFORTS = ('default', 'low', 'medium', 'high')


class InvalidReplyConfig(ValueError):
    pass


@dataclass(frozen=True)
class ReplyConfig:
    content: str
    model_id: str
    thinking_enabled: bool
    version: int
    reasoning_effort: str = 'default'
    web_search_enabled: bool = False
    templates: dict = field(default_factory=dict, repr=False)

    def model_settings(self):
        return dict(model_id=self.model_id, thinking_enabled=self.thinking_enabled,
                    reasoning_effort=self.reasoning_effort, web_search_enabled=self.web_search_enabled)

    def fields(self):
        return {'content': self.content, **self.model_settings()}


def unpack(value):
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = None
        return decoded if isinstance(decoded, dict) else {'content': value}
    return value or {}


def resolve(value, version=0):
    from backend.services.prompt_builder import SYSTEM_PROMPT_TEXT
    raw = unpack(value)
    if not isinstance(raw, dict):
        raise InvalidReplyConfig('Step 5 配置格式无效')
    content = raw.get('content')
    if content is not None and not isinstance(content, str):
        raise InvalidReplyConfig('Step 5 正文格式无效')
    model = raw.get('model_id', config.get_volc_model())
    thinking = raw.get('thinking_enabled', False)
    effort = raw.get('reasoning_effort', 'default')
    search = raw.get('web_search_enabled', False)
    if model not in MODELS or type(thinking) is not bool or effort not in EFFORTS or type(search) is not bool:
        raise InvalidReplyConfig('Step 5 回复型号、思考档位或联网设置无效')
    return ReplyConfig(content if content and content.strip() else SYSTEM_PROMPT_TEXT, model, thinking, version,
                       effort if thinking else 'default', search,
                       {**raw.get("_chat_templates", {}), KEY:governance.fields(KEY,raw)})


async def lock_edits(db):
    # A unique, stable key serializes edits, including the first draft/publication.
    # The upsert is a write on SQLite and holds the row lock until commit on MySQL.
    await _insert_once(db, MemoryConfigHead, {'config_key': KEY}, ['config_key'])


async def row(db, *, draft=False, lock=False, version=None):
    query = select(AdminConfig).where(AdminConfig.config_key == KEY, AdminConfig.is_draft.is_(draft))
    if version is not None:
        query = query.where(AdminConfig.version == version)
    elif not draft:
        query = query.where(AdminConfig.is_active.is_(True))
    if lock:
        query = query.with_for_update()
    return (await db.scalars(query.execution_options(populate_existing=True))).one_or_none()


async def published_version(db):
    found = await row(db)
    return (found.config_value, found.version) if found is not None else (None, 0)


async def chat_version(db, generation):
    """A pre-dispatch lease retry must use the first worker's published version."""
    trace = generation.memory_router_trace or {}
    reference = trace.get('step5_at_claim')
    if reference is None:
        value, version = await published_version(db)
        templates = await governance.bundle(db)
        reference = {'version': version, 'environment_model': config.get_volc_model(),
                     'fact_check_enabled':templates['fact_check_enabled'],
                     'voice_consistency_enabled':templates['voice_consistency_enabled'],
                     'templates':templates['versions']}
        generation.memory_router_trace = {**trace, 'step5_at_claim': reference}
    else:
        version = reference['version']
        saved = await row(db, version=version) if version else None
        if version and saved is None:
            raise InvalidReplyConfig('已领取的 Step 5 历史版本已不可用')
        value = saved.config_value if saved is not None else None
        try:
            templates = await governance.bundle(db,reference.get("templates",{}))
            templates['fact_check_enabled'] = reference.get('fact_check_enabled') is True
            templates['voice_consistency_enabled'] = reference.get('voice_consistency_enabled') is True
        except governance.Invalid as exc:
            raise InvalidReplyConfig(str(exc)) from exc
    fields = unpack(value)
    if isinstance(fields, dict):
        fields = {'model_id': reference['environment_model'], **fields, '_chat_templates':templates}
    return fields, version


async def active(db, *, lock=False):
    found = await row(db, lock=lock)
    return resolve(found.config_value, found.version) if found is not None else resolve(None)


def draft_view(found):
    if found is None:
        return None
    raw = unpack(found.config_value)
    selected = resolve(raw)
    proof = raw.get('_test') or {}
    count = proof.get('search_count')
    search_verified = not selected.web_search_enabled or (type(count) is int and count > 0)
    return dict(id=found.id, config_key=KEY, config_value=selected.fields(), revision=raw.get('_revision'),
                tested=bool(proof.get('passed') and proof.get('model') == selected.model_id and search_verified
                            and not governance.compatible(raw)), compatibility=governance.compatible(raw),
                updated_by=found.updated_by, updated_at=found.updated_at.isoformat() if found.updated_at else None)


async def save(db, edits, username, *, restore=None):
    await lock_edits(db)
    draft = await row(db, draft=True, lock=True)
    current = await active(db, lock=True)
    prior = unpack(draft.config_value) if draft is not None else {}
    if (edits.pop("revision",None) != prior.get("_revision")
            or edits.pop("active_version",None) != current.version):
        raise InvalidReplyConfig(governance.CONFLICT)
    apply_rules = edits.pop("include_voice_rules", False)
    base = resolve(prior) if draft is not None else current
    guidance = governance.fields(KEY,restore) if restore is not None else edits.pop("guidance",base.templates[KEY])
    try:
        governance.validate_fields(KEY,guidance)
    except governance.Invalid as exc:
        raise InvalidReplyConfig(str(exc)) from exc
    fields = resolve({**base.fields(), **edits}).fields()
    linked = governance.schema() if apply_rules else prior.get("_ordinary")
    if restore is not None:
        linked = restore.get("_ordinary")
    if (restore is None and draft is not None and fields == base.fields() and prior.get("_revision")
            and linked == prior.get("_ordinary") and guidance == prior.get("_guidance")):
        return draft_view(draft)
    value = {**fields, '_revision': uuid4().hex, '_ordinary': linked, '_guidance': guidance}
    if draft is None:
        draft = AdminConfig(config_key=KEY, version=0, is_draft=True, is_active=False)
        db.add(draft)
    draft.config_value = json.dumps(value, ensure_ascii=False)
    draft.updated_by = username
    await db.flush()
    return draft_view(draft)


async def start_test(db):
    await lock_edits(db)
    draft = await row(db, draft=True, lock=True)
    if draft is None:
        return None
    raw = unpack(draft.config_value)
    selected = resolve(raw)
    revision = raw.get('_revision') or uuid4().hex
    run = uuid4().hex
    deps = await governance.dependencies(db, KEY)
    draft.config_value = json.dumps({**raw, **selected.fields(), '_revision': revision,
                                     '_test': {'run': run, 'dependencies': deps}}, ensure_ascii=False)
    await db.commit()  # Release before waiting for the provider.
    return selected, revision, run


async def finish_test(db, revision, run, provider_model, *, verified, reviewer, search_count=None):
    await lock_edits(db)
    draft = await row(db, draft=True, lock=True)
    if draft is None:
        return False
    raw = unpack(draft.config_value)
    if raw.get('_revision') != revision or raw.get('_test', {}).get('run') != run:
        return False
    selected = resolve(raw)
    if provider_model != selected.model_id or (selected.web_search_enabled and
                                               (type(search_count) is not int or search_count <= 0)):
        return False
    deps = await governance.dependencies(db, KEY, lock=True)
    if (governance.compatible(raw) or deps != raw["_test"].get("dependencies")
            or deps["environment"]=="unconfigured" or not verified or not reviewer):
        return False
    raw['_test'] = dict(run=run, passed=True, model=provider_model, search_count=search_count,
                        verified=verified, reviewer=reviewer, checked_at=datetime.utcnow().isoformat()+"Z", mode="model",
                        dependencies=deps, certificate=governance.certificate(raw,deps))
    draft.config_value = json.dumps(raw, ensure_ascii=False)
    await db.flush()
    return True


async def publish(db, selected, admin, request, *, rollback_version=None, verified=None):
    previous = await row(db, lock=True)
    return await admin_config_service.publish_config(
        db=db, config_key=KEY, locked_active=previous, config_value=json.dumps(verified or selected.fields(), ensure_ascii=False),
        admin_user=admin, before_value=previous.config_value if previous else None, request=request,
        target_description='发布 Step5 主对话' if rollback_version is None else f'回滚 Step5 主对话至 V{rollback_version}',
        audit_action='publish' if rollback_version is None else 'rollback')
