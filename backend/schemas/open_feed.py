"""Open v1 diary and feed projections, including owner-specific state."""
from typing import Literal

from pydantic import BaseModel

from backend.schemas.diary import DiaryListResponse


class EmptyDiary(BaseModel):
    kind: Literal["new", "active"]
    message: str


class DiaryPage(DiaryListResponse):
    empty_state: EmptyDiary | None = None


class FeedHeader(BaseModel):
    header_bg_url: str
    header_avatar_url: str
    signature: str
    display_nickname: str
    home_city: str


class FeedCommentItem(BaseModel):
    id: int
    content: str
    reply_to_lxm: bool
    lxm_reply: str | None
    lxm_reply_at: str | None
    lxm_reply_read_at: str | None


class FeedVideoItem(BaseModel):
    media_version: str
    frame_mode: str
    frame_position: int
    duration_ms: int
    width: int
    height: int
    has_audio: bool | None = None
    video_url: str
    preview_url: str
    cover_large_url: str
    cover_small_url: str


class FeedPostItem(BaseModel):
    id: int
    is_pinned: bool
    media_kind: Literal["image_text", "video"]
    content_text: str
    hashtags: list[str]
    image_urls: list[str]
    scheduled_publish_time: str
    emotion: str
    city: str
    display_likes: int
    display_comments: int
    user_liked: bool
    comments: list[FeedCommentItem]
    video: FeedVideoItem | None = None


class FeedPage(BaseModel):
    posts: list[FeedPostItem]
    next_cursor: str | None


class FeedPins(BaseModel):
    posts: list[FeedPostItem]
    total: int


class FeedEntry(BaseModel):
    anchor_comment_id: int | None
    anchor_post_id: int | None


class FeedBadge(BaseModel):
    has_new: bool
    new_post_count: int
    unread_reply_count: int


class LikeReceipt(BaseModel):
    user_liked: bool
    display_likes: int


class CommentReceipt(BaseModel):
    comment_id: int
    created_at: str
    gen_status: Literal["pending"]
    reply_to_lxm: bool


class PostRead(BaseModel):
    """帖子已读成功时返回空对象。"""


class ReplyRead(BaseModel):
    affected: int
