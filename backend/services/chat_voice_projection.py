"""聊天读取端按消息归属投影。模型与记忆只读取内部正式正文。"""
from sqlalchemy import and_,select
from backend.models import ChatGroupAttempt,ChatVoiceMessage as Media
from backend.models.chat_lifecycle import ChatGeneration


async def listened_ids(db, uid, ids):
    """H5 增量同步旧气泡，只返回本人已听且仍有效的正式回复 ID。"""
    from backend.models.conversation_log import ConversationLog as Message
    query = (select(Message.id)
             .join(Media, Media.conversation_id == Message.id)
             .where(Message.user_id == uid, Message.id.in_(ids), Message.role == "assistant",
                    Message.message_type == "voice", Media.user_id == uid, Media.role == "assistant",
                    Media.heard_at.is_not(None), Media.availability == "available",
                    Media.cleanup_status == "none"))
    heard = set(await db.scalars(query))
    return [mid for mid in dict.fromkeys(ids) if mid in heard]


async def media_by_id(db,uid,rows):
    ids = [m.id for m in rows if m.message_type=="voice"]
    if not ids:
        return {}
    # 列白名单确保查询本身也不带出私有对象键。
    query = select(Media.conversation_id,Media.role,Media.audio_id,Media.duration_ms,
                   Media.heard_at,Media.availability,Media.cleanup_status).where(
                       Media.user_id==uid,Media.conversation_id.in_(ids))
    return {row.conversation_id:row for row in await db.execute(query)}


def project(row, fields, media, *, include_type=False):
    if include_type:
        fields.update(message_type=row.message_type,voice=None)
    if row.message_type=="text":
        return fields
    fields.pop("content",None)
    if "type" in fields:
        fields["type"]="voice"
    clip = media.get(row.id)
    if clip and clip.role!=row.role:
        clip = None
    active = bool(clip and clip.availability=="available" and clip.cleanup_status=="none")
    fields.update(message_type="voice",voice=dict(
        audio_id=clip.audio_id if active else None,duration_ms=clip.duration_ms if clip else None,
        playable=active,transcript_available=active and bool(row.content.strip()),
        is_listened=None if row.role=="user" else bool(clip and clip.heard_at)))
    from backend.services.chat_voice_alerts import signal
    if any(k in fields for k in ("transcript","text","content","script")):
        signal("disclosure",row.id)
        for key in ("transcript","text","content","script"):
            fields.pop(key,None)
    if not active and (fields["voice"]["playable"] or fields["voice"]["audio_id"]):
        signal("revoked",row.id)
        raise ValueError("revoked")
    return fields


async def source_items(db,uid,rows):
    media = await media_by_id(db,uid,rows)
    return [project(row,dict(source="user",id=row.id,sort_seq=str(row.sort_seq)),media) for row in rows]


async def annotations(db,uid,rows):
    """提示只跟随已交付结果的最后一个气泡。前翻和补拉返回同一去重依据。"""
    rounds = {m.round_id for m in rows if m.role=="assistant" and m.round_id}
    if not rounds:
        return set(),[]
    query = (select(ChatGeneration.round_id,ChatGroupAttempt.delivery["final"])
             .join(ChatGroupAttempt,and_(ChatGroupAttempt.generation_id==ChatGeneration.generation_id,
                                         ChatGroupAttempt.user_id==uid))
             .where(ChatGeneration.user_id==uid,ChatGeneration.state=="success",
                    ChatGeneration.round_id.in_(tuple(rounds))))
    visible = {(m.round_id,m.id) for m in rows if m.role=="assistant"}
    degraded,notices = set(),[]
    for rid,final in await db.execute(query):
        if not isinstance(final,dict) or not final.get("items"):
            continue
        for item in final["items"]:
            if item.get("fallback") and (rid,item["message_id"]) in visible:
                degraded.add(item["message_id"])
        anchor = final["items"][-1]["message_id"]
        if final.get("listening_unconfirmed") and (rid,anchor) in visible:
            notices.append(dict(round_id=rid,message_id=anchor,listening_notice="unconfirmed"))
    return degraded,notices


async def history_items(db,uid,rows,items):
    from backend.services.chat_lifecycle import project_chat_message_states
    media = await media_by_id(db,uid,rows)
    degraded,notices = await annotations(db,uid,rows)
    user_keys = [("user",r.id) for r in rows if r.role=="user"]
    states = await project_chat_message_states(uid,user_keys,db) if user_keys else {}
    for row,item in zip(rows,items,strict=True):
        project(row,item,media,include_type=True)
        if row.id in degraded:
            item["voice_fallback"]=True
        if row.role=="assistant":
            item["is_read"]=row.reply_is_read is not False
        else:
            failure = states.get(("user",row.id),{})
            if "failure_reason" in failure:
                item.update(failure)
    return {"listening_notices":notices} if notices else {}


def placeholder(duration_ms):
    return f"[语音] {(duration_ms+999)//1000}秒" if type(duration_ms) is int and duration_ms>0 else "[语音已失效]"


def open_round(result):
    """出口只按原 v1 回复字段重建，禁止转发 H5 语音元数据和提示。"""
    messages = []
    for msg in result["messages"]:
        if msg.get("type")=="voice" or msg.get("message_type")=="voice":
            body = placeholder((msg.get("voice") or {}).get("duration_ms"))
        else:
            body = msg["content"]
        messages.append(dict(id=msg["id"],sort_seq=str(msg["sort_seq"]),is_read=msg["is_read"],
                             type="text",content=body))
    return dict(messages=messages,round_id=result["round_id"],
                emotion={k:result["emotion"][k] for k in ("label","confidence")})
