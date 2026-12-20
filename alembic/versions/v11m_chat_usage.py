"""独立记录正式、测试调用和存储请求。"""
from alembic import op
import sqlalchemy as sa
from backend.models.memory_control import INSTANT, ascii_string

revision="v11m_chat_meter_001"
down_revision="v11l_chat_admin_001"
branch_labels=depends_on=None


def upgrade():
    c=sa.Column
    op.create_table("chat_voice_usage",
        c("environment",ascii_string(40),primary_key=True),c("kind",ascii_string(20),primary_key=True),
        c("call_id",ascii_string(96),primary_key=True),c("testing",sa.Boolean,primary_key=True),
        c("at",INSTANT,nullable=False),c("model",sa.String(96),nullable=False),
        c("subject",sa.String(96),nullable=False),c("outcome",sa.String(48),nullable=False),
        c("quantity",sa.BigInteger),c("valid",sa.Boolean),c("elapsed_ms",sa.Integer),
        c("region",sa.String(64),nullable=False),c("tier",sa.String(48),nullable=False))
    op.create_index("ix_chat_usage_at","chat_voice_usage",["environment","at"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_voice_usage LIMIT 1")):
        raise RuntimeError("已有调用记录，禁止直接回退")
    op.drop_table("chat_voice_usage")
