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


def _existing_tables() -> set[str]:
    """Tables already in the database. Empty in offline mode, where there is nothing to inspect.

    SQLite does not undo a created table when a later step of the migration fails, so a failed
    attempt can leave some of these tables behind. Skipping what exists lets the migration be run
    again after the cause is fixed, instead of stopping at "table already exists".
    """
    if op.get_context().as_sql:
        return set()
    return set(sa.inspect(op.get_bind()).get_table_names())


def _existing_indexes(table: str) -> set[str]:
    if table not in _existing_tables():
        return set()
    return {str(index["name"]) for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _has_column(table: str, column: str) -> bool:
    if op.get_context().as_sql or table not in _existing_tables():
        return False
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def _create_index_once(name: str, table: str, columns: list[str], unique: bool = False) -> None:
    if name not in _existing_indexes(table):
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    tables = _existing_tables()
    if "users" not in tables:
        _create_users()
    _create_index_once("ix_users_github_id", "users", ["github_id"], unique=True)
    _create_index_once("ix_users_login", "users", ["login"])

    if "sessions" not in tables:
        _create_sessions()
    _create_index_once("ix_sessions_user_id", "sessions", ["user_id"])
    _create_index_once("ix_sessions_expires_at", "sessions", ["expires_at"])

    if not _has_column("solve_runs", "user_id"):
        _add_run_owner()
    _create_index_once("ix_solve_runs_user_id", "solve_runs", ["user_id"])


def _create_users() -> None:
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


def _create_sessions() -> None:
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def _add_run_owner() -> None:
    context = op.get_context()
    if context.dialect.name == "sqlite" and context.as_sql:
        # Offline mode writes a SQL script and cannot rebuild a table, but SQLite accepts a nullable
        # column that carries its own REFERENCES clause in a plain ALTER TABLE.
        op.execute(
            "ALTER TABLE solve_runs ADD COLUMN user_id VARCHAR(36) "
            "REFERENCES users (id) ON DELETE SET NULL"
        )
    else:
        # A failed earlier attempt can leave its half-built copy of the table behind.
        op.execute("DROP TABLE IF EXISTS _alembic_tmp_solve_runs")
        # Against a live database the foreign key is added as a named table constraint (SQLite
        # rebuilds the table), which is also what the models describe.
        with op.batch_alter_table("solve_runs") as batch:
            batch.add_column(sa.Column("user_id", sa.String(36), nullable=True))
            batch.create_foreign_key(
                "fk_solve_runs_user_id", "users", ["user_id"], ["id"], ondelete="SET NULL"
            )


def downgrade() -> None:
    op.drop_index("ix_solve_runs_user_id", table_name="solve_runs")
    with op.batch_alter_table("solve_runs") as batch:
        batch.drop_constraint("fk_solve_runs_user_id", type_="foreignkey")
        batch.drop_column("user_id")
    op.drop_table("sessions")
    op.drop_table("users")
