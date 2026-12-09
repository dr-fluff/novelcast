"""add captured chapter label number

Revision ID: b65a2d8e91c4
Revises: e4a65c31f928
Create Date: 2026-12-09 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b65a2d8e91c4"
down_revision: str | Sequence[str] | None = "e4a65c31f928"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chapters", sa.Column("label_number", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chapters", "label_number")
