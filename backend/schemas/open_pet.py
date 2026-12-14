"""Models for the public pet views. Rule-driven metadata may vary by published configuration."""
from typing import Literal

from pydantic import BaseModel


class PetError(BaseModel):
    reason: str
    adoption_path: str | None = None


class PetAvailability(BaseModel):
    allowed: bool
    reason: str | None
    alternative: str | None = None


class PetAppearance(BaseModel):
    snapshot_id: str
    mapping_version: str
    resource_version: str
    resources: dict[str, str]
    resource_ids: dict[str, str]
    template: dict


class PetView(BaseModel):
    pet_id: str
    name: str
    birth_date: str
    adopted_at: str
    adoption_date: str
    age_days: int
    life_days: int
    identity: dict
    stage: str
    values: dict[str, float]
    tired: bool
    record_version: int
    appearance_rule_id: str | None
    appearance: PetAppearance | None
    messages: dict[str, str]
    care_eligible: bool
    interactions_enabled: bool
    joint_entry: str
    availability: dict[str, PetAvailability]
    state_labels: dict[str, str]
    preferences: dict
    unlocked_behaviors: list
    relationship: str


class AdoptionStatus(BaseModel):
    adopted: bool
    pet: PetView | None
    adoption_path: str | None


class PetExpression(BaseModel):
    event_id: str
    body: str
    source: str
    pending: bool
    stale: bool
    fallback_reason: str | None
    invitation: str | None = None
    source_ids: list[str] | None = None


class AttemptResult(BaseModel):
    """完成、取消或拒绝的结果。合玩记录双方事件，合照记录拍摄摘要或清理标记。"""

    completed: bool | None = None
    reason: str | None = None
    active_eligible: bool | None = None
    name: str | None = None
    outcome: Literal["completed_closeness", "completed_state", "accepted_no_gain"] | None = None
    reward_family: str | None = None
    reward_reason: str | None = None
    alternative: str | None = None
    reaction: dict | None = None
    interaction_id: str | None = None
    display_body: str | None = None
    copy_config_id: str | None = None
    player_event_id: str | None = None
    xiaomeng_event_id: str | None = None
    steps: list[str] | None = None
    captured_at: str | None = None
    image_sha256: str | None = None
    contributions: dict[str, str] | None = None
    photo_cleared: bool | None = None


class PhotoProfile(BaseModel):
    name: str
    stage: str
    birth_date: str
    adopted_at: str


class PhotoState(BaseModel):
    values: dict[str, float]
    record_version: int
    pose: str


class PhotoResources(BaseModel):
    appearance_rule_id: str | None
    appearance: dict
    resource_version: str
    photo_asset_id: str


class PhotoImage(BaseModel):
    sha256: str
    size: tuple[int, int]


class AttemptPayload(BaseModel):
    """按 kind 和进度返回。joint_ball 含传球进度，photo 含准备状态和拍摄快照，growth_prompt 含 stage。"""

    completion_mode: Literal["programmatic", "gesture"] | None = None
    minimum_seconds: float | None = None
    merge_seconds: float | None = None
    actor: str | None = None
    steps: list[str] | None = None
    progress: int | None = None
    entry: str | None = None
    requested_direct: bool | None = None
    initiator: str | None = None
    invited_at: str | None = None
    event_definition_id: str | None = None
    display_template: str | None = None
    display_body: str | None = None
    copy_config_id: str | None = None
    player_event_id: str | None = None
    xiaomeng_event_id: str | None = None
    prepared: bool | None = None
    captured: bool | None = None
    storage: Literal["oss-v1"] | None = None
    prepared_at: str | None = None
    preparation: Literal["quiet_gaze", "stand_ready"] | None = None
    captured_at: str | None = None
    profile: PhotoProfile | None = None
    state: PhotoState | None = None
    resources: PhotoResources | None = None
    image: PhotoImage | None = None
    photo_cleared: bool | None = None
    stage: str | None = None


class InteractionReceipt(BaseModel):
    """同账号可查询 H5 的 joint_ball、photo、growth_prompt 回执，Open 端仅能发起 feed、touch 和 play。"""

    id: str
    kind: str
    state: str
    event_id: str | None
    result: AttemptResult | None
    expression: PetExpression | None
    started_at: str
    expires_at: str
    ready_at: str | None = None
    retry_after_ms: int | None = None
    payload: AttemptPayload
    pet: PetView


class PetRecord(BaseModel):
    event_id: str
    type: str
    title: str
    source: str
    participants: list[str]
    occurred_at: str
    recorded_at: str
    business_date: str
    result: dict
    state_before: dict
    state_after: dict
    reaction: dict | None
    rule_snapshot_id: str


class HistoricalSnapshot(BaseModel):
    available: bool
    reason: str | None = None
    image_url: str | None
    snapshot_id: str | None = None
    name: str | None = None
    stage: str | None = None
    captured_at: str | None = None
    appearance_rule_id: str | None = None
    resource_version: str | None = None
    kind: str | None = None


class ReturnContext(BaseModel):
    surface: Literal["daily", "album"]
    date: str


class PetEvent(PetRecord):
    historical: HistoricalSnapshot
    return_context: ReturnContext


class StateChange(BaseModel):
    event_id: str
    before: dict
    after: dict


class RecordSnapshot(BaseModel):
    id: str
    kind: str
    captured_at: str
    state: dict
    source_event_id: str | None


class MoodObservation(BaseModel):
    first: float
    last: float
    minimum: float
    maximum: float
    stable_observed: bool


class DaySummary(BaseModel):
    id: str
    version: int
    body: str
    source_photo_cleared: bool
    coverage_start: str
    coverage_end: str


class PetRecords(BaseModel):
    date: str
    today: str
    interaction_counts: dict[str, int]
    participants: dict[str, int]
    timeline: list[PetRecord]
    state_changes: list[StateChange]
    snapshots: list[RecordSnapshot]
    mood_observation: MoodObservation | None
    coverage_until: str | None
    rule_settlement_until: str | None
    summaries: list[DaySummary]
