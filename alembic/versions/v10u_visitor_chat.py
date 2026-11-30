"""Minimal speech/round links with an independent lifetime from the chat tombstone."""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = "v10u_visitor_chat_001"
down_revision = "v10t_visitor_cohort_001"
branch_labels = None
depends_on = None


def upgrade():
    name = "h5_visitor_chat_fact"
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    if not inspector or not inspector.has_table(name):
        op.create_table(name, sa.Column("conversation_id", sa.Integer(), primary_key=True, autoincrement=False),
                        sa.Column("event_id", sa.String(36), nullable=False, unique=True),
                        sa.Column("visitor_id", sa.String(36), nullable=False), sa.Column("user_id", sa.Integer(), nullable=False),
                        sa.Column("accepted_at", sa.DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=False),
                        sa.Column("round_id", sa.String(36)))
    if not inspector or "ix_h5_chat_accepted" not in {i["name"] for i in inspector.get_indexes(name)}:
        op.create_index("ix_h5_chat_accepted", name, ["accepted_at"])


def downgrade():
    op.drop_table("h5_visitor_chat_fact")
