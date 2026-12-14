"""每日星语的账号私有数据、当日去重事实及匿名历史计数。"""

from datetime import date, datetime

from sqlalchemy import (
    JSON, BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey,
    Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}


class StarAccountFence(Base):
    __tablename__ = "star_account_fence"
    __table_args__ = (TABLE_OPTIONS,)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    generation: Mapped[int] = mapped_column(Integer, server_default="0")


class StarAccountSign(Base):
    __tablename__ = "star_account_sign"
    __table_args__ = (TABLE_OPTIONS,)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    sign: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class StarPersonalMessage(Base):
    __tablename__ = "star_personal_message"
    __table_args__ = (TABLE_OPTIONS,)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    status: Mapped[str] = mapped_column(String(24))
    body: Mapped[str | None] = mapped_column(Text)
    model_version: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    attempt_id: Mapped[str | None] = mapped_column(String(64))


class StarTarotDraw(Base):
    __tablename__ = "star_tarot_draw"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id", name="uq_star_draw_request"),
        CheckConstraint("direction IN ('upright','reversed')", name="ck_star_draw_direction"),
        TABLE_OPTIONS,
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64))
    card_id: Mapped[str] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(8))
    meaning_snapshot: Mapped[dict] = mapped_column(JSON)
    deck_version: Mapped[str] = mapped_column(String(64))
    asset_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class StarTarotDayUse(Base):
    """当日资格只关联账号和日期，可以独立于牌面内容保留及到期。"""

    __tablename__ = "star_tarot_day_use"
    __table_args__ = (TABLE_OPTIONS,)

    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class StarWish(Base):
    __tablename__ = "star_wish"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id", name="uq_star_wish_request"),
        CheckConstraint("status IN ('pending','realized')", name="ck_star_wish_status"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    request_id: Mapped[str] = mapped_column(String(64))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(16))
    expected_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), server_default="pending")
    archived: Mapped[bool] = mapped_column(Boolean, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    realized_at: Mapped[datetime | None] = mapped_column(DateTime)
    reflection: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1")


class StarWishReceipt(Base):
    """仅用于当前账号代次的幂等和无正文事件交接。"""
    __tablename__ = "star_wish_receipt"
    __table_args__ = (TABLE_OPTIONS,)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    action: Mapped[str] = mapped_column(String(16))
    wish_id: Mapped[int] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    business_date: Mapped[date] = mapped_column(Date)
    counted: Mapped[bool] = mapped_column(Boolean, server_default="0")


class StarWishDayActor(Base):
    """当期按事件类别去重的受限事实。"""

    __tablename__ = "star_wish_day_actor"
    __table_args__ = (TABLE_OPTIONS,)

    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class StarWishDayCount(Base):
    __tablename__ = "star_wish_day_count"
    __table_args__ = (TABLE_OPTIONS,)

    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    event_count: Mapped[int] = mapped_column(BigInteger, server_default="0")
    participant_count: Mapped[int] = mapped_column(BigInteger, server_default="0")


class StarActivityReceipt(Base):
    """日内业务去重，不保存选择的星座、抽到的牌或对应结果编号。"""
    __tablename__ = "star_activity_receipt"
    __table_args__ = (TABLE_OPTIONS,)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id",ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)


class StarActivityCount(Base):
    __tablename__ = "star_activity_count"
    __table_args__ = (TABLE_OPTIONS,)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    events: Mapped[int] = mapped_column(BigInteger,server_default="0")
    members: Mapped[int] = mapped_column(BigInteger,server_default="0")


class StarWishRateEvent(Base):
    """跨清理代次的短期限频记录，不关联心愿或请求编号。"""
    __tablename__ = "star_wish_rate_event"
    __table_args__ = (
        Index("ix_star_wish_rate_owner_time", "user_id", "accepted_at"),
        Index("ix_star_wish_rate_time", "accepted_at"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    accepted_at: Mapped[datetime] = mapped_column(DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"))


STAR_PRIVATE_TABLES = frozenset(model.__tablename__ for model in (
    StarAccountFence, StarAccountSign, StarPersonalMessage, StarTarotDraw, StarTarotDayUse,
    StarWish, StarWishReceipt, StarWishRateEvent, StarWishDayActor, StarWishDayCount, StarActivityCount, StarActivityReceipt,
))
