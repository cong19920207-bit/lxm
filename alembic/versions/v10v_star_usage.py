"""Keep the independently proven draw gate and bounded anonymous action facts."""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = "v10v_star_usage_001"
down_revision = "v10u_visitor_chat_001"
branch_labels = depends_on = None
timestamp = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")


def upgrade():
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    if not inspector or not inspector.has_table("h5_tarot_gate"):
        op.create_table("h5_tarot_gate", sa.Column("stream", sa.String(12), primary_key=True),
                        sa.Column("effective_at", timestamp, primary_key=True), sa.Column("enabled", sa.Boolean, nullable=False))
    if not inspector or not inspector.has_table("h5_star_action"):
        op.create_table("h5_star_action", sa.Column("id", sa.String(36), primary_key=True),
                        sa.Column("action", sa.String(24), nullable=False), sa.Column("occurred_at", timestamp, nullable=False),
                        sa.Column("member",sa.String(64),nullable=False))
    if not inspector or "ix_h5_star_action_time" not in {i["name"] for i in inspector.get_indexes("h5_star_action")}:
        op.create_index("ix_h5_star_action_time","h5_star_action",["action","occurred_at"])


def downgrade():
    op.drop_table("h5_star_action")
    op.drop_table("h5_tarot_gate")
