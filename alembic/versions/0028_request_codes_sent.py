"""Count the email codes sent per newcomer link, to cap guessing (SR-8).

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("workflow_request") as batch:
        batch.add_column(sa.Column("codes_sent", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("workflow_request") as batch:
        batch.drop_column("codes_sent")
