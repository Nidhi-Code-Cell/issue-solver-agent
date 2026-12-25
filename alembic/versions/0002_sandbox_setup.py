"""Add the per-run sandbox image and dependency setup command to solve_runs.

Both columns are nullable, so existing rows (which used the built-in image and no install
phase) stay valid without a backfill.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("solve_runs") as batch:
        batch.add_column(sa.Column("sandbox_image", sa.String(256), nullable=True))
        batch.add_column(sa.Column("setup_command", sa.String(256), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("solve_runs") as batch:
        batch.drop_column("setup_command")
        batch.drop_column("sandbox_image")
