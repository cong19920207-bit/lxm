"""朋友圈配图批次与追溯。沿用既有帖子，旧数据无需回填。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v10w_feed_image_001"
down_revision = "v10v_star_usage_001"
branch_labels = depends_on = None


def upgrade():
    op.create_table('feed_image_batch',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('post_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('source_batch_id', sa.String(length=36), nullable=True),
    sa.Column('entry', sa.String(length=24), nullable=False),
    sa.Column('body_source', sa.String(length=24), nullable=False),
    sa.Column('actor', sa.String(length=96), nullable=True),
    sa.Column('inputs', sa.JSON(), nullable=False),
    sa.Column('image_type', sa.String(length=16), nullable=True),
    sa.Column('branch', sa.String(length=24), nullable=True),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('resume_at', sa.String(length=48), nullable=True),
    sa.Column('outcome', sa.String(length=48), nullable=True),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=False),
    sa.Column('closed_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.ForeignKeyConstraint(['post_id'], ['feed_post.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_batch_id'], ['feed_image_batch.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_feed_image_batch_post', 'feed_image_batch', ['post_id', 'kind', 'created_at'], unique=False)
    op.create_table('feed_image_origin',
    sa.Column('post_id', sa.Integer(), nullable=False),
    sa.Column('entry', sa.String(length=24), nullable=False),
    sa.Column('body_source', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=48), nullable=True),
    sa.Column('facts', sa.JSON(), nullable=False),
    sa.Column('displayed_batch_id', sa.String(length=36), nullable=True),
    sa.Column('request_key', sa.String(length=96), nullable=True),
    sa.ForeignKeyConstraint(['post_id'], ['feed_post.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('post_id'),
    sa.UniqueConstraint('request_key')
    )
    op.create_table('feed_image_item',
    sa.Column('batch_id', sa.String(length=36), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('provider_id', sa.String(length=255), nullable=True),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('detail', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=False),
    sa.ForeignKeyConstraint(['batch_id'], ['feed_image_batch.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('batch_id', 'position')
    )
    op.create_table('feed_image_request',
    sa.Column('batch_id', sa.String(length=36), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('task_id', sa.String(length=255), nullable=True),
    sa.Column('first_submit_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('deadline', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('terminal_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('returned', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('usage_status', sa.String(length=16), nullable=False),
    sa.Column('usage_value', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('usage_unit', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['batch_id'], ['feed_image_batch.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('batch_id')
    )
    op.create_table('feed_image_stage',
    sa.Column('batch_id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=16), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('result', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=False),
    sa.Column('ended_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.ForeignKeyConstraint(['batch_id'], ['feed_image_batch.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('batch_id', 'name')
    )
    op.create_table('feed_image_attempt',
    sa.Column('batch_id', sa.String(length=36), nullable=False),
    sa.Column('stage', sa.String(length=16), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('request', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('response', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=False),
    sa.Column('ended_at', sa.DateTime().with_variant(mysql.DATETIME(fsp=6), 'mysql'), nullable=True),
    sa.Column('elapsed_ms', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['batch_id', 'stage'], ['feed_image_stage.batch_id', 'feed_image_stage.name'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('batch_id', 'stage', 'number')
    )


def downgrade():
    op.drop_table('feed_image_attempt')
    op.drop_table('feed_image_stage')
    op.drop_table('feed_image_request')
    op.drop_table('feed_image_item')
    op.drop_table('feed_image_origin')
    op.drop_table('feed_image_batch')
