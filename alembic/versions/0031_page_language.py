"""Pages have a language and may have a version in the other one.

Revision ID: 0031
Revises: 0030
"""
import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("page") as batch:
        batch.add_column(sa.Column("language", sa.String(5), nullable=False, server_default=""))
        batch.add_column(sa.Column("translation_group", sa.String(36), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("page") as batch:
        batch.drop_column("translation_group")
        batch.drop_column("language")
