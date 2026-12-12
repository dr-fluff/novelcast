"""add unique constraint on chapter_files (chapter_id, file_path)

Revision ID: f1a7c9d3e5b2
Revises: b65a2d8e91c4
"""

from alembic import op

revision = "f1a7c9d3e5b2"
down_revision = "b65a2d8e91c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM chapter_files
        WHERE id NOT IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY chapter_id, file_path
                           ORDER BY is_canonical DESC, id DESC
                       ) AS rn
                FROM chapter_files
            ) WHERE rn = 1
        )
        """
    )
    with op.batch_alter_table("chapter_files") as batch_op:
        batch_op.create_unique_constraint("uq_chapter_files_chapter_path", ["chapter_id", "file_path"])


def downgrade() -> None:
    with op.batch_alter_table("chapter_files") as batch_op:
        batch_op.drop_constraint("uq_chapter_files_chapter_path", type_="unique")