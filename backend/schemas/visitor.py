from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Text = Annotated[str, Field(min_length=1, max_length=80)]
Dimension = Annotated[int, Field(gt=0, le=100000)]
Entry = Literal["main/index", "main/chat", "main/feed", "main/diary", "main/memory",
                "main/relationship", "main/settings", "main/login", "main/pet", "main/xingyu", "public/feed"]


class DeviceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: Text | None = None
    os: Text | None = None
    os_version: Text | None = None
    model: Text | None = None
    browser: Text | None = None
    browser_version: Text | None = None
    environment: Text | None = None
    screen_width: Dimension | None = None
    screen_height: Dimension | None = None
    viewport_width: Dimension | None = None
    viewport_height: Dimension | None = None
    orientation: Literal["横屏", "竖屏"] | None = None
    pixel_ratio: Annotated[float, Field(gt=0, le=100)] | None = None
    processors: Dimension | None = None


class OpenReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    visitor_id: UUID | None = None
    occurred_at: datetime
    entry: Entry

    @field_validator("occurred_at")
    @classmethod
    def utc_instant(cls, value):
        if value.tzinfo is None:
            raise ValueError("发生时间须包含时区")
        return value.astimezone(timezone.utc).replace(tzinfo=None)


class VisitorInput(OpenReference):
    kind: Literal["open", "return", "navigate", "interaction", "identity",
                  "star_detail", "star_history", "star_guest_pick", "observe"]
    replay: bool = False
    witness: Annotated[str, Field(max_length=1200)] | None = None
    profile: DeviceProfile | None = None
    action: Literal["page_seen", "foreground", "chat_speech", "today_shown", "public_message_shown", "personal_message_shown", "post_read",
                    "today_page", "select_page", "skip", "public_history", "public_record", "tarot_history",
                    "tarot_record", "interpretation", "reopen", "wishes", "wish"] | None = None
    parent_event_id: UUID | None = None
    interval_start: datetime | None = None
    subject_id: Annotated[int, Field(strict=True, gt=0, le=2**63-1)] | None = None

    @model_validator(mode="after")
    def observation_fields(self):
        if self.kind != "open" and (self.profile is not None or self.witness is not None or self.replay):
            raise ValueError("仅打开可携带打开资料")
        if self.action == "foreground":
            if (self.kind != "observe" or self.interval_start is None or self.visitor_id is None
                    or self.parent_event_id is None or self.subject_id is not None or not self.entry.startswith("main/")):
                raise ValueError("前台时段需要已确认的主站页面")
            self.interval_start = self.utc_instant(self.interval_start)
            if not 0 < (self.occurred_at-self.interval_start).total_seconds() <= 45:
                raise ValueError("前台时段超出确认窗口")
            return self
        if self.interval_start is not None:
            raise ValueError("此动作不接受前台时段")
        if self.action == "page_seen":
            if self.kind != "observe" or self.subject_id is not None:
                raise ValueError("页面到达字段无效")
            if self.visitor_id is None and self.parent_event_id is None:
                raise ValueError("无设备页面到达需要原打开凭据")
            return self
        if self.parent_event_id is not None:
            raise ValueError("此动作不接受页面凭据")
        if self.kind == "observe":
            if self.action is None or self.visitor_id is None:
                raise ValueError("缺少观测动作或访客编号")
            if self.action == "post_read":
                if self.subject_id is None or self.entry not in ("main/feed", "public/feed"):
                    raise ValueError("阅读需要原帖与朋友圈入口")
            elif self.action == "chat_speech":
                if self.subject_id is not None or self.entry != "main/chat":
                    raise ValueError("发言关联仅限聊天页")
            elif self.subject_id is not None or self.entry != "main/xingyu":
                raise ValueError("展示仅接受星语页面")
        elif self.action is not None or self.subject_id is not None:
            raise ValueError("额外观测字段无效")
        return self
