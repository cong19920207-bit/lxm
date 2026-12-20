"""隔离的后台音频授权和审计，初始名单为空。"""
from alembic import op
import sqlalchemy as sa
from backend.models.memory_control import INSTANT, UUID, DIGEST

revision="v11l_chat_admin_001"
down_revision="v11k_chat_timing_001"
branch_labels=depends_on=None


def upgrade():
    c=sa.Column
    op.create_table("chat_voice_admin_grant",
        c("environment",sa.String(40),primary_key=True),c("admin_id",sa.Integer,primary_key=True),
        c("revision",UUID,nullable=False),c("granted_by",sa.Integer,nullable=False),
        c("granted_at",INSTANT,nullable=False),c("reason",sa.String(96),nullable=False),
        c("revoked_at",INSTANT),c("revoked_by",sa.Integer),c("revoke_reason",sa.String(96)),
        c("pending_audit",sa.Boolean,nullable=False))
    op.create_table("chat_voice_admin_audit",c("id",UUID,primary_key=True),
        c("environment",sa.String(40),nullable=False),c("at",INSTANT,nullable=False),c("actor",sa.Integer,nullable=False),
        c("action",sa.String(24),nullable=False),c("object_ref",sa.String(64),nullable=False),
        c("reason",sa.String(96),nullable=False),c("result",sa.String(24),nullable=False),
        c("revision",UUID),c("ticket_digest",DIGEST,unique=True),c("session_digest",DIGEST),c("expires_at",INSTANT))
    op.create_index("ix_voice_audit_env_at","chat_voice_admin_audit",["environment","at"])


def downgrade():
    for name in ("chat_voice_admin_audit","chat_voice_admin_grant"):
        if op.get_bind().scalar(sa.text("SELECT 1 FROM "+name+" LIMIT 1")):
            raise RuntimeError("已有授权或审计，禁止直接回退")
    op.drop_table("chat_voice_admin_audit")
    op.drop_table("chat_voice_admin_grant")
