"""Add chat summary"""

import sqlalchemy as sa

from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('chats', sa.Column('summary', sa.Text(), nullable=True))
    op.add_column(
        'chats', sa.Column('summary_upto', sa.Integer(), server_default='0', nullable=False)
    )


def downgrade() -> None:
    op.drop_column('chats', 'summary_upto')
    op.drop_column('chats', 'summary')
