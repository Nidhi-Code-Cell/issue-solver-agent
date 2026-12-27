"""Add users and sessions, and the owner of each run.

``solve_runs.user_id`` is nullable: runs made before sign-in existed, and runs made in local mode,
have no owner and keep working unchanged.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("github_id", sa.BigInteger(), nullable=False),
        sa.Column("login", sa.String(64), nullable=False),
        sa.Column("name", sa.String(256), nullable=True),
        sa.Column("avatar_url", sa.String(512), nullable=True),
        sa.Column("github_token_encrypted", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_github_id", "users", ["github_id"], unique=True)
    op.create_index("ix_users_login", "users", ["login"])

    op.create_table(
        "sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])

    context = op.get_context()
    if context.dialect.name == "sqlite" and context.as_sql:
        # Offline mode writes a SQL script and cannot rebuild a table, but SQLite accepts a nullable
        # column that carries its own REFERENCES clause in a plain ALTER TABLE.
        op.execute(
            "ALTER TABLE solve_runs ADD COLUMN user_id VARCHAR(36) "
            "REFERENCES users (id) ON DELETE SET NULL"
        )
    else:
        # Against a live database the foreign key is added as a named table constraint (SQLite
        # rebuilds the table), which is also what the models describe.
        with op.batch_alter_table("solve_runs") as batch:
            batch.add_column(sa.Column("user_id", sa.String(36), nullable=True))
            batch.create_foreign_key(
                "fk_solve_runs_user_id", "users", ["user_id"], ["id"], ondelete="SET NULL"
            )
    op.create_index("ix_solve_runs_user_id", "solve_runs", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_solve_runs_user_id", table_name="solve_runs")
    with op.batch_alter_table("solve_runs") as batch:
        batch.drop_constraint("fk_solve_runs_user_id", type_="foreignkey")
        batch.drop_column("user_id")
    op.drop_table("sessions")
    op.drop_table("users")
