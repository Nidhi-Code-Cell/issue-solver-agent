"""Alembic environment: uses ``Base.metadata`` and ``Settings.database_url``."""

from alembic import context
from sqlalchemy import Connection

from issue_solver.core.config import get_settings
from issue_solver.db.models import Base
from issue_solver.db.session import create_db_engine

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    """Prefer an explicit ``sqlalchemy.url`` (used by tests), else the app settings."""
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting to the database."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _verify_foreign_keys(connection: Connection) -> None:
    """Fail loudly if the migration left a row pointing at something that does not exist."""
    broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(
            f"The migration left {len(broken)} row(s) with a broken foreign key; "
            "the database was not committed."
        )


def run_migrations_online() -> None:
    """Run migrations against a live database connection."""
    engine = create_db_engine(_database_url())
    with engine.connect() as connection:
        is_sqlite = connection.dialect.name == "sqlite"
        if is_sqlite:
            # SQLite changes most columns by rebuilding the table (create new, copy, drop old,
            # rename). Dropping the old table fails while other tables' rows point at it, so the
            # documented procedure is to switch enforcement off for the rebuild, check afterwards,
            # and switch it back on. The pragma is ignored inside a transaction, so it comes first.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            # The pragma opened a transaction; end it so Alembic starts (and commits) its own.
            connection.commit()
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,  # lets SQLite handle ALTER TABLE changes
            )
            with context.begin_transaction():
                context.run_migrations()
                if is_sqlite:
                    _verify_foreign_keys(connection)
        finally:
            if is_sqlite:
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
