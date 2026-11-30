"""为每日星语安装四开关全关的初始配置和北京时间调度默认值。"""
import json

from alembic import op
import sqlalchemy as sa

revision = "v10j_star_defaults_001"
down_revision = "v10i_star_public_001"
branch_labels = None
depends_on = None


SEEDS = {
    "daily_star_switches": {"enabled": False, "zodiac": False, "tarot": False, "wish": False, "revision": 1},
    "daily_star_schedule": {"pregenerate_at": "22:00", "timeout_seconds": 30, "extra_retries": 2},
}


def upgrade():
    for key, value in SEEDS.items():
        insert = sa.text("""
            INSERT INTO admin_config (config_key, config_value, version, is_active, is_draft, updated_by, updated_at)
            SELECT :key, :value, 1, 1, 0, 'daily_star_init', CURRENT_TIMESTAMP
            WHERE NOT EXISTS (SELECT 1 FROM admin_config WHERE config_key = :key)
        """).bindparams(key=key, value=json.dumps(value, separators=(",", ":")))
        op.execute(insert)


def downgrade():
    for key in SEEDS:
        op.execute(sa.text("""
            DELETE FROM admin_config WHERE config_key = :key AND updated_by = 'daily_star_init' AND version = 1
        """).bindparams(key=key))
