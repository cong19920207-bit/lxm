"""S15 内部阶段。维护清单固定语音对象范围，已确认删除前不得移除来源行。"""
from dataclasses import asdict
from hashlib import sha256
import json

from sqlalchemy import select

from backend.models.memory_backfill import MemoryResetItem
from backend.services import chat_voice_cleanup as cleanup
from backend.services.chat_voice_admin import environment
from backend.services.chat_voice_storage import VoiceStorage, StorageError, _ref
from backend.services.memory_runtime_service import MemoryControlError

TABLES={"chat_voice_message","chat_voice_draft","chat_group_attempt","chat_voice_cleanup"}


def invalid(reason):
    raise MemoryControlError(20126,"chat_voice_"+reason)


def fingerprint(value):
    return sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def target(store):
    return fingerprint([store.prefix,str(getattr(store.bucket,"endpoint","")),getattr(store.bucket,"bucket_name","")])


async def sources(db):
    for a in await db.scalars(select(cleanup.Audio).order_by(cleanup.Audio.audio_id)):
        if a.cleanup_status!="deleted":
            yield "message",a,a.conversation_id,0,_ref(a)
    for d in await db.scalars(select(cleanup.VoiceDraft).order_by(cleanup.VoiceDraft.draft_id)):
        if d.object_key:
            if d.state=="bound" or d.bound_message_id:
                invalid("draft_reference_uncertain")
            yield "draft",d,d.draft_id,0,cleanup.drafts.media(d)
    for a in await db.scalars(select(cleanup.Attempt).order_by(cleanup.Attempt.generation_id)):
        assets=(a.delivery or {}).get("synthesis",{}).get("assets",{})
        for key in sorted(assets):
            if not key.isdecimal():
                invalid("asset_invalid")
            yield "orphan",a,a.generation_id,int(key),cleanup.asset(assets[key])


async def inventory(db,schema):
    if not TABLES.intersection(schema):
        return None
    if not TABLES<=set(schema):
        invalid("incomplete_schema")
    env=environment()
    items=[]
    store=None
    seen=set()
    try:
        async for kind,row,subject,position,ref in sources(db):
            if env=="unconfigured" or (kind=="draft" and row.environment!=env) or ref.audio_id in seen:
                invalid("ambiguous_scope")
            store=store or VoiceStorage.configured(env)
            store._key(ref)
            seen.add(ref.audio_id)
            items.append(dict(kind=kind,owner=row.user_id,subject=str(subject),position=position,
                              audio=ref.audio_id,binding=fingerprint(asdict(ref))))
    except (StorageError,cleanup.Unconfirmed,ValueError,TypeError):
        invalid("invalid_reference")
    return dict(environment=env,target=target(store) if store else None,objects=items)


async def freeze(db,run,manifest):
    scope=manifest.get("chat_voice")
    if await inventory(db,manifest["schema"])!=scope:
        invalid("scope_changed")
    if not scope:
        return False
    jobs=[]
    try:
        for d in await db.scalars(select(cleanup.VoiceDraft).with_for_update()):
            if d.state in cleanup.drafts.ACTIVE:
                if d.environment!=scope["environment"]:
                    invalid("scope_changed")
                cleanup.drafts.revoke(d,"cancelled")
            d.ticket_hash=d.transcript=d.cues=d.pcm_hash=None
            if d.object_key:
                jobs.append(await cleanup.register_draft(db,d,run=run.run_id))
        for row in await db.scalars(select(cleanup.Audio).where(cleanup.Audio.cleanup_status!="deleted").with_for_update()):
            row.availability,row.cleanup_status="revoked","pending"
            jobs.append(await cleanup.register_message(db,row,run=run.run_id))
        for a in await db.scalars(select(cleanup.Attempt).with_for_update()):
            if (a.delivery or {}).get("synthesis",{}).get("assets"):
                jobs.extend(await cleanup.queue_assets(db,a,await db.get(cleanup.Gen,a.generation_id),run=run.run_id))
        await db.flush()
        pending=set(await db.scalars(select(cleanup.Job.id).where(cleanup.Job.status!="deleted")))
        if (pending!={j.id for j in jobs} or len(pending)!=len(scope["objects"])
                or {j.audio for j in jobs}!={r["audio"] for r in scope["objects"]}):
            invalid("scope_changed")
        for job in jobs:
            await cleanup.verify(db,job,scope["environment"],run.run_id)
    except cleanup.Unconfirmed as exc:
        invalid(str(exc))
    db.add(MemoryResetItem(run_id=run.run_id,kind="phase",resource_key="chat-voice",
        state="pending" if jobs else "confirmed",before_count=len(jobs),cursor={"done":[]},
        fixed_scope=dict(target=scope["target"],environment=scope["environment"],
                         jobs={j.id:j.authority.hex() for j in jobs})))
    await db.flush()
    return True


async def drain(runner,run_id):
    """每个对象一次确认。失败保留撤权与检查点，重入仅处理本次清单的剩余项。"""
    while True:
        async with runner.sessions() as db:
            run,fence=await runner._run(db,run_id)
            entry=await db.get(MemoryResetItem,(run_id,"phase","chat-voice"),with_for_update=True)
            if not entry or entry.state=="confirmed":
                return
            if not run.t0 or run.state!="running" or fence.mode!="maintenance":
                invalid("reset_not_sealed")
            scope=entry.fixed_scope
            env=environment()
            if env!=scope["environment"]:
                invalid("scope_changed")
            store=VoiceStorage.configured(env)
            if target(store)!=scope["target"]:
                invalid("target_changed")
            done=entry.cursor["done"]
            key=next(k for k in scope["jobs"] if k not in done)
            job=await db.get(cleanup.Job,key,with_for_update=True)
            if not job or job.authority.hex()!=scope["jobs"][key] or job.reset_id!=run_id:
                invalid("authority_changed")
            ok=await cleanup.perform(db,job,env,run=run_id,storage=store)
            if ok:
                done=[*done,key]
                entry.cursor={"done":done}
                entry.error_code=None
                if len(done)==entry.before_count:
                    entry.state="confirmed"
                    entry.after_count=0
            else:
                entry.error_code=job.failure
            entry.revision+=1
            await db.commit()
            if not ok:
                invalid("delete_unconfirmed")
