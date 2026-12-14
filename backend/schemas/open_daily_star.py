"""Client projections only. No raw prompts, credentials or internal moderation data."""
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from backend.services.daily_star_public import PublicCopy
from backend.services.daily_star_read import Sign
from backend.services.daily_star_wishes import Category


class StarScope(BaseModel):
    enabled: bool
    zodiac: bool
    tarot: bool
    wish: bool
    date: date
    default_sign: Sign


class OpenStarScope(StarScope):
    cleanup_path: str = Field(
        description="平台站点下的 H5 设置页相对路径。由本人登录并确认清理，跳转时不附带 Key。",
        examples=["/pages/settings.html"],
    )


class FallbackText(BaseModel):
    text: str


class PublicStar(BaseModel):
    date: date
    sign: Sign
    available: bool
    disclosure: str | None = None
    source: Literal["formal", "fallback"] | None = None
    source_label: str | None = None
    version: int | None = None
    content: PublicCopy | FallbackText | None = None
    moon_phase: str | None = None


class TodayStar(PublicStar):
    default_sign: Sign


class StarSummary(BaseModel):
    id: str
    date: date
    sign: Sign
    available: bool
    source: Literal["formal", "fallback"] | None = None
    version: int | None = None
    summary: str | None = None
    keyword: str | None = None


class Pages(BaseModel):
    total: int
    page: int
    page_size: int


class StarHistory(Pages):
    list: list[StarSummary]


class StarOwner(BaseModel):
    account_id: int = Field(description="API Key 所属账号，写入时按原值提交。")
    generation: int = Field(description="本人清理代次。清理后应重新读取，丢弃旧请求。")


class AccountSign(StarOwner):
    sign: Sign | None


class Greeting(StarOwner):
    date: date
    state: Literal["none", "running", "ready"]
    greeting: str | None = None


class TarotResult(BaseModel):
    date: date
    state: Literal["drawn", "cleared"]
    available: bool
    id: UUID | None = None
    trace_id: UUID | None = None
    card_id: str | None = None
    deck_version: str | None = None
    asset_version: str | None = None
    ai_generated: bool | None = None
    direction: Literal["upright", "reversed"] | None = None
    name: str | None = None
    image: str | None = None
    keywords: list[str] | None = None
    meaning: str | None = None
    inspiration: str | None = None


class TodayDrawn(StarOwner, TarotResult):
    pass


class TodayUndrawn(StarOwner):
    date: date
    state: Literal["undrawn", "cleared"]
    can_draw: bool
    card_back: str | None = None
    ai_generated: bool | None = None


class TarotSummary(BaseModel):
    id: UUID
    date: date
    available: bool
    name: str | None = None
    direction: Literal["upright", "reversed"] | None = None
    image: str | None = None
    asset_version: str | None = None


class TarotHistory(Pages):
    list: list[TarotSummary]


class WishVersion(BaseModel):
    id: int
    status: Literal["pending", "realized"]
    archived: bool
    version: int


class WishItem(WishVersion):
    body: str
    category: Category | None
    expected_date: date | None
    realized_at: str | None
    reflection: str | None
    created_at: str


class WishSummary(BaseModel):
    pending: int
    realized: int


class Wishes(StarOwner, Pages):
    list: list[WishItem]
    summary: WishSummary


class WishReceipt(BaseModel):
    wish: WishItem
    blessing: str | None = None


class WishDeleted(BaseModel):
    deleted: Literal[True]
