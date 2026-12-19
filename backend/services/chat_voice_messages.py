"""仅供内部读取。无需、也不应将对象键或原稿随元数据返回。"""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ChatVoiceMessage, ConversationLog


@dataclass(frozen=True)
class MessageMedia:
    message_type: str
    audio_id: str | None
    duration_ms: int | None
    heard_at: datetime | None


async def read_message_media(db: AsyncSession, user_id: int, conversation_id: int) -> MessageMedia | None:
    voice = ChatVoiceMessage
    msg = ConversationLog
    row = (await db.execute(
        select(msg.message_type, voice.audio_id, voice.duration_ms, voice.heard_at)
        .outerjoin(voice, and_(voice.user_id == msg.user_id, voice.conversation_id == msg.id,
                               voice.availability == "available", msg.message_type == "voice"))
        .where(msg.user_id == user_id, msg.id == conversation_id)
    )).one_or_none()
    return MessageMedia(*row) if row else None
