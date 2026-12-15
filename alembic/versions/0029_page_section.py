"""Pages get one level of sections.

Revision ID: 0029
Revises: 0028
"""
import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("page") as batch:
        batch.add_column(sa.Column("section", sa.String(100), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("page") as batch:
        batch.drop_column("section")
