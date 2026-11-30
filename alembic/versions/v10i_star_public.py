"""每日星语公共版本、运行任务和专用审计表。"""
from alembic import op
import sqlalchemy as sa

revision = "v10i_star_public_001"
down_revision = "v10h_star_private_001"
branch_labels = None
depends_on = None


def upgrade():
    existing = set() if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())

    def create(name, *columns, **options):
        if name not in existing:
            op.create_table(name, *columns, **options)

    create('star_operation',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('actor_kind', sa.String(length=16), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=True),
        sa.Column('actor_role', sa.String(length=24), nullable=False),
        sa.Column('action', sa.String(length=48), nullable=False),
        sa.Column('target_type', sa.String(length=32), nullable=False),
        sa.Column('target_id', sa.String(length=128), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=True),
        sa.Column('source_version', sa.String(length=64), nullable=True),
        sa.Column('target_version', sa.String(length=64), nullable=True),
        sa.Column('request_digest', sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_sky_snapshot',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('reference_utc', sa.DateTime(), nullable=False),
        sa.Column('coordinates', sa.String(length=128), nullable=False),
        sa.Column('library_version', sa.String(length=64), nullable=False),
        sa.Column('rule_version', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('positions', sa.JSON(none_as_null=True), nullable=True),
        sa.Column('aspects', sa.JSON(none_as_null=True), nullable=True),
        sa.Column('moon_phase', sa.String(length=32), nullable=True),
        sa.Column('error_code', sa.String(length=48), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('business_date', name='uq_star_sky_day'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_audit',
        sa.Column('operation_id', sa.String(length=64), nullable=False),
        sa.Column('reason_code', sa.String(length=48), nullable=False),
        sa.Column('outcome', sa.String(length=32), nullable=False),
        sa.Column('recorded_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['operation_id'], ['star_operation.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('operation_id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_config_version',
        sa.Column('path', sa.String(length=48), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('state', sa.String(length=24), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_by', sa.Integer(), nullable=True),
        sa.Column('effective_at', sa.DateTime(), nullable=True),
        sa.Column('operation_id', sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(['operation_id'], ['star_operation.id'], ),
        sa.PrimaryKeyConstraint('path', 'version'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_public_version',
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('sign', sa.String(length=16), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('state', sa.String(length=24), nullable=False),
        sa.Column('content', sa.JSON(), nullable=False),
        sa.Column('snapshot_id', sa.String(length=64), nullable=True),
        sa.Column('rule_version', sa.String(length=64), nullable=True),
        sa.Column('model_version', sa.String(length=128), nullable=True),
        sa.Column('prompt_version', sa.String(length=64), nullable=True),
        sa.Column('operation_id', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['operation_id'], ['star_operation.id'], ),
        sa.ForeignKeyConstraint(['snapshot_id'], ['star_sky_snapshot.id'], ),
        sa.PrimaryKeyConstraint('business_date', 'sign', 'version'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_tarot_deck',
        sa.Column('version', sa.String(length=64), nullable=False),
        sa.Column('state', sa.String(length=24), nullable=False),
        sa.Column('card_back', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('operation_id', sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(['operation_id'], ['star_operation.id'], ),
        sa.PrimaryKeyConstraint('version'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_task',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('task_key', sa.String(length=128), nullable=False),
        sa.Column('kind', sa.String(length=32), nullable=False),
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('sign', sa.String(length=16), nullable=True),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('versions', sa.JSON(), nullable=False),
        sa.Column('retry_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('error_code', sa.String(length=48), nullable=True),
        sa.Column('operation_id', sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(['operation_id'], ['star_operation.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('task_key'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_public_day',
        sa.Column('business_date', sa.Date(), nullable=False),
        sa.Column('sign', sa.String(length=16), nullable=False),
        sa.Column('active_version', sa.Integer(), nullable=True),
        sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
        sa.Column('blocked', sa.Boolean(), server_default='0', nullable=False),
        sa.Column('withdrawn', sa.Boolean(), server_default='0', nullable=False),
        sa.Column('auto_replaced', sa.Boolean(), server_default='0', nullable=False),
        sa.Column('switched_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['business_date', 'sign', 'active_version'], ['star_public_version.business_date', 'star_public_version.sign', 'star_public_version.version'], name='fk_star_public_day_active'),
        sa.PrimaryKeyConstraint('business_date', 'sign'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_tarot_card',
        sa.Column('deck_version', sa.String(length=64), nullable=False),
        sa.Column('card_id', sa.String(length=64), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('upright', sa.JSON(), nullable=False),
        sa.Column('reversed', sa.JSON(), nullable=False),
        sa.Column('asset', sa.JSON(), nullable=False),
        sa.Column('state', sa.String(length=24), nullable=False),
        sa.ForeignKeyConstraint(['deck_version'], ['star_tarot_deck.version'], ),
        sa.PrimaryKeyConstraint('deck_version', 'card_id'),
        sa.UniqueConstraint('deck_version', 'position', name='uq_star_deck_position'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_task_attempt',
        sa.Column('task_id', sa.String(length=64), nullable=False),
        sa.Column('attempt', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('finished_at', sa.DateTime(), nullable=True),
        sa.Column('elapsed_ms', sa.Integer(), nullable=True),
        sa.Column('input_tokens', sa.Integer(), nullable=True),
        sa.Column('output_tokens', sa.Integer(), nullable=True),
        sa.Column('error_code', sa.String(length=48), nullable=True),
        sa.ForeignKeyConstraint(['task_id'], ['star_task.id'], ),
        sa.PrimaryKeyConstraint('task_id', 'attempt'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )
    create('star_trial',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('path', sa.String(length=48), nullable=False),
        sa.Column('draft_version', sa.Integer(), nullable=False),
        sa.Column('sample_type', sa.String(length=16), nullable=False),
        sa.Column('passed', sa.Boolean(), nullable=False),
        sa.Column('elapsed_ms', sa.Integer(), nullable=False),
        sa.Column('input_tokens', sa.Integer(), nullable=True),
        sa.Column('output_tokens', sa.Integer(), nullable=True),
        sa.Column('error_code', sa.String(length=48), nullable=True),
        sa.Column('operator_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['path', 'draft_version'], ['star_config_version.path', 'star_config_version.version'], name='fk_star_trial_draft'),
        sa.PrimaryKeyConstraint('id'),
        mysql_charset='utf8mb4',
        mysql_collate='utf8mb4_bin',
        mysql_engine='InnoDB'
    )


def downgrade():
    existing = None if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())
    for name in (
        "star_trial",
        "star_task_attempt",
        "star_tarot_card",
        "star_public_day",
        "star_task",
        "star_tarot_deck",
        "star_public_version",
        "star_config_version",
        "star_audit",
        "star_sky_snapshot",
        "star_operation",
    ):
        if existing is None or name in existing:
            op.drop_table(name)
