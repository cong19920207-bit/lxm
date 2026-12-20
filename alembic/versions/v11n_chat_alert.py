"""异常按类别和受控引用去重，放弃申请与确认放弃分列。"""
from alembic import op
import sqlalchemy as sa
from backend.models.memory_control import INSTANT, ascii_string

revision="v11n_chat_alert_001"
down_revision="v11m_chat_meter_001"
branch_labels=depends_on=None


def upgrade():
    c=sa.Column
    op.create_table("chat_voice_alert",
        c("environment",ascii_string(40),primary_key=True),c("code",ascii_string(36),primary_key=True),
        c("reference",ascii_string(64),primary_key=True),c("at",INSTANT,nullable=False),
        c("reviewed_by",sa.Integer),c("reviewed_at",INSTANT),c("resolution",ascii_string(24)))
    op.create_index("ix_chat_alert_env_at","chat_voice_alert",["environment","at"])
    op.add_column("chat_send_intent",c("abandon_requested_at",INSTANT))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_voice_alert LIMIT 1")) or op.get_bind().scalar(
            sa.text("SELECT 1 FROM chat_send_intent WHERE abandon_requested_at IS NOT NULL LIMIT 1")):
        raise RuntimeError("已有告警或申请，禁止直接回退")
    op.drop_column("chat_send_intent","abandon_requested_at")
    op.drop_table("chat_voice_alert")
