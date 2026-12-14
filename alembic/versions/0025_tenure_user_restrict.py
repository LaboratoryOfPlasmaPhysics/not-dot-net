"""Deleting a person no longer cascades to their tenures (RESTRICT).

Headcounts are built from tenures, so a cascade silently erased a departed
person from every past statistic.

The naming convention gives SQLite's reflected (unnamed) foreign key the same
name PostgreSQL gives it by default, so one drop works on both.

Revision ID: 0025
Revises: 0024
"""
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

_FK = "user_tenure_user_id_fkey"
_NAMING = {"fk": "%(table_name)s_%(column_0_name)s_fkey"}


def _set_ondelete(rule: str) -> None:
    with op.batch_alter_table("user_tenure", naming_convention=_NAMING) as batch:
        batch.drop_constraint(_FK, type_="foreignkey")
        batch.create_foreign_key(_FK, "user", ["user_id"], ["id"], ondelete=rule)


def upgrade() -> None:
    _set_ondelete("RESTRICT")


def downgrade() -> None:
    _set_ondelete("CASCADE")
