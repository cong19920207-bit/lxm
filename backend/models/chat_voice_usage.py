"""逐调用存根，不保存录音、文稿、对象路径和认证信息。"""
from datetime import datetime
from sqlalchemy import Index, String, BigInteger
from sqlalchemy.orm import Mapped, mapped_column
from backend.database import Base
from backend.models.memory_control import INSTANT, ascii_string


class VoiceUsage(Base):
    __tablename__ = "chat_voice_usage"
    __table_args__ = (Index("ix_chat_usage_at","environment","at"),)
    environment: Mapped[str] = mapped_column(ascii_string(40), primary_key=True)
    kind: Mapped[str] = mapped_column(ascii_string(20), primary_key=True)
    call_id: Mapped[str] = mapped_column(ascii_string(96), primary_key=True)
    testing: Mapped[bool] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(INSTANT)
    model: Mapped[str] = mapped_column(String(96))
    subject: Mapped[str] = mapped_column(String(96))
    outcome: Mapped[str] = mapped_column(String(48))
    quantity: Mapped[int | None] = mapped_column(BigInteger)
    valid: Mapped[bool | None]
    elapsed_ms: Mapped[int | None]
    region: Mapped[str] = mapped_column(String(64))
    tier: Mapped[str] = mapped_column(String(48))
