"""Start of a confirmed foreground interval. Legacy events remain unmeasured."""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = "v10s_visitor_duration_001"
down_revision = "v10r_visitor_page_001"
branch_labels = None
depends_on = None


def upgrade():
    if context.is_offline_mode() or "interval_start" not in {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns("h5_visitor_event")
    }:
        op.add_column("h5_visitor_event", sa.Column("interval_start",
                      sa.DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=True))


def downgrade():
    op.drop_column("h5_visitor_event", "interval_start")
