"""已核实异常的最小引用。没有文稿、模型响应或音频位置。"""
from datetime import datetime
from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column
from backend.database import Base
from backend.models.memory_control import INSTANT, ascii_string


class VoiceAlert(Base):
    __tablename__ = "chat_voice_alert"
    __table_args__ = (Index("ix_chat_alert_env_at","environment","at"),)
    environment: Mapped[str] = mapped_column(ascii_string(40), primary_key=True)
    code: Mapped[str] = mapped_column(ascii_string(36), primary_key=True)
    reference: Mapped[str] = mapped_column(ascii_string(64), primary_key=True)
    at: Mapped[datetime] = mapped_column(INSTANT,default=datetime.utcnow)
    reviewed_by: Mapped[int | None]
    reviewed_at: Mapped[datetime | None] = mapped_column(INSTANT)
    resolution: Mapped[str | None] = mapped_column(ascii_string(24))
