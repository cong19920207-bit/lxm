"""历史原句只做已选对话的权限和原文复核，不按模型 ID 扩大查询范围。"""
from sqlalchemy import select

from backend.models import ChatVoiceMessage as Media, ConversationLog as Log
from backend.models.chat_lifecycle import ChatGeneration, ChatGenerationMessage as Member
from backend.services.chat_voice_reply import Targets
from backend.services.chat_voice_targets import target_text

CLARIFY = "请重新发一下要逐字朗读的原句"


def read_only_history(plan, targets):
    # 引用本身由核准的原句提供，不能再把同条消息里未获准的其余部分交给加工模型。
    quoted = {t.source_message_id for t in targets.items if t.source_message_id is not None}
    return tuple(m for m in plan.history[-10:] if m.id not in quoted)


async def still_readable(db, uid, plan, targets):
    """调用者在账号锁内复核。语音构造前与落库前分别验证，持锁到提交。"""
    if targets.status=="unresolved":
        return False
    approved = {m.id:m for m in plan.history}
    inputs = {m.id:m for m in plan.turn.inputs}
    for t in targets.items:
        if t.source_message_id is None:
            continue
        instruction, src = inputs.get(t.message_id), approved.get(t.source_message_id)
        if (not instruction or not instruction.origin or instruction.origin.reason!="verified"
                or instruction.origin.user_id!=uid or instruction.origin.group_id!=plan.turn.group_id
                or not src or src.role!=t.source_role or not t.source_span):
            return False
        q = (select(Log).where(Log.user_id==uid,Log.id.in_([src.id,instruction.id]))
             .order_by(Log.id).with_for_update().execution_options(populate_existing=True))
        found = {r.id:r for r in await db.scalars(q)}
        cmd, row = found.get(instruction.id), found.get(src.id)
        if (not cmd or cmd.role!="user" or cmd.content!=instruction.body or cmd.skipped_in_prompt
                or not row or row.role!=src.role or row.message_type!=src.message_type
                or row.round_id!=src.round_id or row.sort_seq!=src.sort_seq or row.skipped_in_prompt
                or row.delivery_status not in (None,"delivered") or row.content!=src.content
                or not row.content.strip() or row.content.strip() in ("[语音]","[语音消息]","语音已失效","[消息已删除]")
                or row.content[slice(*t.source_span)]!=target_text(plan,t)):
            return False
        if row.message_type=="voice":
            available = await db.scalar(select(Media.audio_id).where(Media.user_id==uid,
                Media.conversation_id==row.id,Media.role==src.role,Media.availability=="available").with_for_update())
            if not available:
                return False
        gen = None
        if row.round_id is not None:
            gen = await db.scalar(select(ChatGeneration).where(ChatGeneration.user_id==uid,
                ChatGeneration.round_id==row.round_id).with_for_update().execution_options(populate_existing=True))
            if gen and gen.state!="success":
                return False
            if gen and src.role=="user" and not await db.scalar(select(Member.in_prompt).where(
                    Member.user_id==uid,Member.generation_id==gen.generation_id,
                    Member.conversation_id==row.id).with_for_update()):
                return False
        if row.round_id is None or not gen:
            if await db.scalar(select(Member.conversation_id).where(
                    Member.user_id==uid,Member.conversation_id==row.id).with_for_update()):
                return False
    return True


async def revalidate(db,uid,plan,targets):
    if targets.status=="unresolved" or not await still_readable(db,uid,plan,targets):
        return Targets((),"unresolved")
    return targets
