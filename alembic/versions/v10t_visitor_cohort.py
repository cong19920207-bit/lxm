"""Keep device first-main cohorts beyond the raw event retention limit."""
from alembic import context, op
import sqlalchemy as sa

revision = "v10t_visitor_cohort_001"
down_revision = "v10s_visitor_duration_001"
branch_labels = None
depends_on = None


def upgrade():
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("h5_visitor_device")} if inspector else set()
    for col in (sa.Column("cohort_origin_known", sa.Boolean(), server_default="0", nullable=False),
                sa.Column("main_first_day", sa.Date(), nullable=True),
                sa.Column("main_days_mask", sa.BigInteger(), server_default="0", nullable=False)):
        if col.name not in columns:
            op.add_column("h5_visitor_device", col)
    if not inspector or not inspector.has_table("h5_visitor_cohort_day"):
        op.create_table("h5_visitor_cohort_day", sa.Column("day", sa.Date(), primary_key=True),
                        *(sa.Column(k, sa.BigInteger(), server_default="0", nullable=False)
                          for k in ("firsts", "uncertain", "d1", "d7", "d14", "d30")))


def downgrade():
    op.drop_table("h5_visitor_cohort_day")
    for name in ("main_days_mask", "main_first_day", "cohort_origin_known"):
        op.drop_column("h5_visitor_device", name)
