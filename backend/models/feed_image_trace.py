"""朋友圈配图的不可变输入、正式批次与独立文本试跑。"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


def timestamp():
    return DateTime().with_variant(DATETIME(fsp=6), "mysql")


class FeedImageOrigin(Base):
    __tablename__ = "feed_image_origin"

    post_id: Mapped[int] = mapped_column(ForeignKey("feed_post.id", ondelete="CASCADE"), primary_key=True)
    entry: Mapped[str] = mapped_column(String(24))
    body_source: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str | None] = mapped_column(String(48))
    facts: Mapped[dict] = mapped_column(JSON)
    displayed_batch_id: Mapped[str | None] = mapped_column(String(36))
    request_key: Mapped[str | None] = mapped_column(String(96), unique=True)


class FeedImageBatch(Base):
    __tablename__ = "feed_image_batch"
    __table_args__ = (Index("ix_feed_image_batch_post", "post_id", "kind", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("feed_post.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12))
    source_batch_id: Mapped[str | None] = mapped_column(ForeignKey("feed_image_batch.id", ondelete="CASCADE"))
    entry: Mapped[str] = mapped_column(String(24))
    body_source: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str | None] = mapped_column(String(96))
    inputs: Mapped[dict] = mapped_column(JSON)
    image_type: Mapped[str | None] = mapped_column(String(16))
    branch: Mapped[str | None] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="running")
    resume_at: Mapped[str | None] = mapped_column(String(48))
    outcome: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(timestamp(), default=datetime.utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(timestamp())


class FeedImageStage(Base):
    __tablename__ = "feed_image_stage"

    batch_id: Mapped[str] = mapped_column(ForeignKey("feed_image_batch.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(16), primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(timestamp(), default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(timestamp())


class FeedImageAttempt(Base):
    __tablename__ = "feed_image_attempt"
    __table_args__ = (ForeignKeyConstraint(["batch_id", "stage"], ["feed_image_stage.batch_id", "feed_image_stage.name"],
                                          ondelete="CASCADE"),)

    batch_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    stage: Mapped[str] = mapped_column(String(16), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    request: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    response: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(timestamp(), default=datetime.utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(timestamp())
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)


class FeedImageRequest(Base):
    __tablename__ = "feed_image_request"

    batch_id: Mapped[str] = mapped_column(ForeignKey("feed_image_batch.id", ondelete="CASCADE"), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    task_id: Mapped[str | None] = mapped_column(String(255))
    first_submit_at: Mapped[datetime | None] = mapped_column(timestamp())
    deadline: Mapped[datetime | None] = mapped_column(timestamp())
    status: Mapped[str] = mapped_column(String(24), default="prepared")
    terminal_at: Mapped[datetime | None] = mapped_column(timestamp())
    returned: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    usage_status: Mapped[str] = mapped_column(String(16), default="not_provided")
    usage_value: Mapped[float | None] = mapped_column(JSON(none_as_null=True))
    usage_unit: Mapped[str | None] = mapped_column(String(32))


class FeedImageItem(Base):
    __tablename__ = "feed_image_item"

    batch_id: Mapped[str] = mapped_column(ForeignKey("feed_image_batch.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32))
    url: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(timestamp(), default=datetime.utcnow)


TRACE_TABLES = {model.__tablename__ for model in (
    FeedImageOrigin, FeedImageBatch, FeedImageStage, FeedImageAttempt, FeedImageRequest, FeedImageItem
)}
