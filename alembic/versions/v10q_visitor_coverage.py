"""Bounded source coverage and minimal, typed H5 observations."""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = "v10q_visitor_coverage_001"
down_revision = "v10p_star_attempt_price_001"
branch_labels = None
depends_on = None


def upgrade():
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("h5_visitor_event")} if inspector else set()
    for name, dtype in (("action", sa.String(32)), ("subject_id", sa.BigInteger())):
        if name not in columns:
            op.add_column("h5_visitor_event", sa.Column(name, dtype, nullable=True))
    if inspector is None or not inspector.has_table("h5_visitor_coverage"):
        time = sa.DateTime().with_variant(DATETIME(fsp=6), "mysql")
        op.create_table("h5_visitor_coverage",
                        sa.Column("source", sa.String(64), primary_key=True),
                        sa.Column("starts_at", time, primary_key=True),
                        sa.Column("ends_at", time, nullable=False),
                        sa.Column("evidence", sa.String(120), nullable=False),
                        sa.CheckConstraint("ends_at > starts_at", name="ck_h5_coverage_interval"))


def downgrade():
    op.drop_table("h5_visitor_coverage")
    op.drop_column("h5_visitor_event", "subject_id")
    op.drop_column("h5_visitor_event", "action")
