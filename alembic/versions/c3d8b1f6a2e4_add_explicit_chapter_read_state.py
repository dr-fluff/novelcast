"""add explicit chapter read state

Revision ID: c3d8b1f6a2e4
Revises: a1c9e73f2b6d
Create Date: 2026-11-27 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c3d8b1f6a2e4"
down_revision: str | Sequence[str] | None = "a1c9e73f2b6d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("chapter_progress") as batch_op:
        batch_op.add_column(
            sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false())
        )

    op.execute("""
        UPDATE chapter_progress
        SET is_read = 1
        WHERE chapter_id IN (
            SELECT c.id
            FROM chapters c
            JOIN reading_progress rp ON rp.story_id = c.story_id
            WHERE rp.furthest_chapter_id IS NOT NULL
              AND c.id <= rp.furthest_chapter_id
        )
    """)


def downgrade() -> None:
    with op.batch_alter_table("chapter_progress") as batch_op:
        batch_op.drop_column("is_read")
