"""disable author attribution as a chapter pattern

Revision ID: c8d4e2a91b70
Revises: f1a7c9d3e5b2
"""

import sqlalchemy as sa
from alembic import op

revision = "c8d4e2a91b70"
down_revision = "f1a7c9d3e5b2"
branch_labels = None
depends_on = None

PATTERN = r"\bby\s+\w+"


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE chapter_patterns
            SET enabled = 0
            WHERE pattern = :pattern
              AND is_builtin = 1
            """
        ).bindparams(pattern=PATTERN)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE chapter_patterns
            SET enabled = 1
            WHERE pattern = :pattern
              AND is_builtin = 1
            """
        ).bindparams(pattern=PATTERN)
    )
