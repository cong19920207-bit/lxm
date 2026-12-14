"""Fields visible to the account owner. Never expose the stored relationship profile."""
from pydantic import BaseModel, Field


class RelationshipStatus(BaseModel):
    level: int
    level_name: str
    growth_value: int
    current_growth: int
    next_threshold: int | None
    progress_percent: int
    silence_days: int
    ai_current_emotion: str


class GrowthAction(BaseModel):
    action_type: str
    earned_today: int
    daily_limit: int
    points_per_action: int


class RelationshipLevel(BaseModel):
    level: int
    name: str
    description: str
    ai_behavior: str
    perks: list[str]
    next_level_name: str | None
    next_perks: list[str]


class GrowthProgress(BaseModel):
    current_growth: int
    next_threshold: int | None
    points_in_level: int
    points_needed: int
    progress_percent: int
    points_to_next: int
    is_max_level: bool


class Milestones(BaseModel):
    known_days: int
    total_conversation_rounds: int
    first_conversation_at: str | None
    silence_days: int
    consecutive_login_days: int


class LevelChange(BaseModel):
    from_level: int
    to_level: int
    level_name: str
    achieved_at: str | None


class TodayGrowth(BaseModel):
    today_total_points: int
    today_dialog_points: int
    today_login_points: int
    today_session_points: int
    today_reply_points: int
    today_voice_points: int
    today_dialog_limit: int
    today_session_limit: int
    today_reply_limit: int
    today_voice_limit: int | None = Field(description="配置暂不可用时为 null，0 表示今日无语音奖励。")
    today_dialog_limit_reached: bool
    today_remaining_dialog: int


class RelationshipDetail(BaseModel):
    level_info: RelationshipLevel
    growth_info: GrowthProgress
    milestones: Milestones
    level_history: list[LevelChange]
    today_growth: TodayGrowth
    ai_current_emotion: str


class GrowthLogItem(BaseModel):
    id: int
    action_type: str
    action_label: str
    points: int
    created_at: str | None


class GrowthLogPage(BaseModel):
    list: list[GrowthLogItem]
    total: int
    page: int
    page_size: int
    window_start: str
    window_end: str
