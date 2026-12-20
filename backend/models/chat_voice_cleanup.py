"""授权范围固定为一个对象，原文件定位在来源行，重试不接收路径。"""
from datetime import datetime
from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column
from backend.database import Base
from backend.models.memory_control import UUID, INSTANT, DIGEST, ascii_string


class VoiceCleanup(Base):
    __tablename__="chat_voice_cleanup"
    __table_args__=(Index("ix_chat_cleanup_due","environment","status","due"),)
    id: Mapped[str] = mapped_column(UUID,primary_key=True)
    environment: Mapped[str] = mapped_column(ascii_string(40))
    owner: Mapped[int]
    kind: Mapped[str] = mapped_column(ascii_string(16))
    subject: Mapped[str] = mapped_column(ascii_string(48))
    position: Mapped[int]
    audio: Mapped[str] = mapped_column(UUID,unique=True)
    trigger: Mapped[str] = mapped_column(ascii_string(24))
    authority: Mapped[bytes] = mapped_column(DIGEST)
    invalidated: Mapped[bool] = mapped_column(default=False)
    reset_id: Mapped[str | None] = mapped_column(UUID)
    state_at: Mapped[datetime] = mapped_column(INSTANT)
    due: Mapped[datetime] = mapped_column(INSTANT)
    status: Mapped[str] = mapped_column(ascii_string(16),default="pending")
    failure: Mapped[str | None] = mapped_column(ascii_string(36))
    attempts: Mapped[int] = mapped_column(default=0)
    checked: Mapped[bool] = mapped_column(default=False)
