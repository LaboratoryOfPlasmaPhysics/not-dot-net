"""Store only a hash of the newcomer link, and remember when its code was entered.

Links already sent keep working: each stored link is replaced by its hash,
and the page hashes the link it is opened with.

Revision ID: 0026
Revises: 0025
"""
import hashlib

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("workflow_request") as batch:
        batch.add_column(sa.Column("token_verified_at", sa.DateTime(), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, token FROM workflow_request WHERE token IS NOT NULL")).all()
    for row_id, token in rows:
        conn.execute(sa.text("UPDATE workflow_request SET token = :h WHERE id = :id"),
                     {"h": hashlib.sha256(token.encode()).hexdigest(), "id": row_id})


def downgrade() -> None:
    # A hash can't be turned back into a link: every pending link dies.
    op.execute("UPDATE workflow_request SET token = NULL, token_expires_at = NULL")
    with op.batch_alter_table("workflow_request") as batch:
        batch.drop_column("token_verified_at")
