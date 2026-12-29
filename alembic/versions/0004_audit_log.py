"""Add the audit log: who did what, and when.

``run_id`` is deliberately not a foreign key, and ``actor_login`` is copied in, so an entry still
says what happened after the account or the run it concerns is gone.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = {
    "ix_audit_log_created_at": "created_at",
    "ix_audit_log_actor_user_id": "actor_user_id",
    "ix_audit_log_action": "action",
    "ix_audit_log_run_id": "run_id",
}


def _existing_indexes() -> set[str]:
    """Names of the indexes already on the table; empty in offline mode and before the table."""
    if op.get_context().as_sql:
        return set()
    inspector = sa.inspect(op.get_bind())
    if "audit_log" not in inspector.get_table_names():
        return set()
    return {str(index["name"]) for index in inspector.get_indexes("audit_log")}


def _table_exists() -> bool:
    if op.get_context().as_sql:
        return False
    return "audit_log" in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    # SQLite keeps a table a failed migration created, so running this again must pick up from
    # where it stopped instead of failing on "already exists" (see 0003 for how that was found).
    if not _table_exists():
        op.create_table(
            "audit_log",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "actor_user_id",
                sa.String(36),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("actor_login", sa.String(64), nullable=False),
            sa.Column("action", sa.String(48), nullable=False),
            sa.Column("run_id", sa.String(36), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
        )
    present = _existing_indexes()
    for name, column in INDEXES.items():
        if name not in present:
            op.create_index(name, "audit_log", [column])


def downgrade() -> None:
    for name in INDEXES:
        op.drop_index(name, table_name="audit_log")
    op.drop_table("audit_log")
