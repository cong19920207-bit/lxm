"""选座与抽牌的当日去重和匿名成功汇总。"""
from alembic import op
import sqlalchemy as sa

revision = 'v10n_star_activity_001'
down_revision = 'v10m_star_wish_receipt_001'
branch_labels = None
depends_on = None


def upgrade():
    options=dict(mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
    op.create_table('star_activity_receipt',
        sa.Column('business_date',sa.Date(),primary_key=True),
        sa.Column('user_id',sa.Integer(),sa.ForeignKey('users.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('kind',sa.String(16),primary_key=True),sa.Column('nonce',sa.String(64),primary_key=True),**options)
    op.create_table('star_activity_count',sa.Column('business_date',sa.Date(),primary_key=True),
        sa.Column('kind',sa.String(16),primary_key=True),
        sa.Column('events',sa.BigInteger(),nullable=False,server_default='0'),
        sa.Column('members',sa.BigInteger(),nullable=False,server_default='0'),**options)


def downgrade():
    op.drop_table('star_activity_count')
    op.drop_table('star_activity_receipt')
