"""Bind visible page observations to the foreground document."""
from alembic import context, op
import sqlalchemy as sa

revision = "v10r_visitor_page_001"
down_revision = "v10q_visitor_coverage_001"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode() or "parent_event_id" not in {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns("h5_visitor_event")
    }:
        op.add_column("h5_visitor_event", sa.Column("parent_event_id", sa.String(36), nullable=True))


def downgrade():
    op.drop_column("h5_visitor_event", "parent_event_id")
