"""每个已撤权对象一条清理任务，不复制对象路径。"""
from alembic import op
import sqlalchemy as sa
from backend.models.memory_control import INSTANT, UUID, DIGEST, ascii_string

revision="v11o_chat_cleanup_001"
down_revision="v11n_chat_alert_001"
branch_labels=depends_on=None


def upgrade():
    c=sa.Column
    op.create_table("chat_voice_cleanup",c("id",UUID,primary_key=True),
        c("environment",ascii_string(40),nullable=False),c("owner",sa.Integer,nullable=False),
        c("kind",ascii_string(16),nullable=False),c("subject",ascii_string(48),nullable=False),
        c("position",sa.Integer,nullable=False),c("audio",UUID,nullable=False,unique=True),
        c("trigger",ascii_string(24),nullable=False),c("authority",DIGEST,nullable=False),
        c("invalidated",sa.Boolean,nullable=False),c("reset_id",UUID),
        c("state_at",INSTANT,nullable=False),c("due",INSTANT,nullable=False),
        c("status",ascii_string(16),nullable=False),c("failure",ascii_string(36)),
        c("attempts",sa.Integer,nullable=False),c("checked",sa.Boolean,nullable=False))
    op.create_index("ix_chat_cleanup_due","chat_voice_cleanup",["environment","status","due"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_voice_cleanup LIMIT 1")):
        raise RuntimeError("保留原清理授权与结果，禁止直接回退")
    op.drop_table("chat_voice_cleanup")
