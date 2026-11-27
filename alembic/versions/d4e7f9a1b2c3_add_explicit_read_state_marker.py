"""add explicit chapter read-state marker

Revision ID: d4e7f9a1b2c3
Revises: c3d8b1f6a2e4
Create Date: 2026-11-27 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d4e7f9a1b2c3"
down_revision: str | Sequence[str] | None = "c3d8b1f6a2e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("chapter_progress") as batch_op:
        batch_op.add_column(
            sa.Column("is_read_explicit", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("chapter_progress") as batch_op:
        batch_op.drop_column("is_read_explicit")
