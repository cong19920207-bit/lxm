"""Keep the rolling wish creation limit independent of H5 data cleanup."""
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "v10y_star_wish_rate_001"
down_revision = "v10x_pet_request_key_001"
branch_labels = depends_on = None


def upgrade():
    events = op.create_table(
        "star_wish_rate_event",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("accepted_at", sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql"), nullable=False),
        mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin",
    )
    op.create_index("ix_star_wish_rate_owner_time", events.name, ["user_id", "accepted_at"])
    op.create_index("ix_star_wish_rate_time", events.name, ["accepted_at"])

    # Preserve active limits during cutover without carrying old identifiers into the new table.
    receipts = sa.table(
        "star_wish_receipt", sa.column("user_id", sa.Integer), sa.column("occurred_at", sa.DateTime),
        sa.column("action", sa.String),
    )
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=60)
    recent = sa.select(receipts.c.user_id, receipts.c.occurred_at).where(
        receipts.c.action == "create", receipts.c.occurred_at > cutoff
    )
    op.execute(events.insert().from_select(["user_id", "accepted_at"], recent))


def downgrade():
    op.drop_table("star_wish_rate_event")
