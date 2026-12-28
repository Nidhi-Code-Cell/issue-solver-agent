from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

from issue_solver.core.config import get_settings
from issue_solver.db.models import Base
from issue_solver.db.session import create_db_engine

ROOT = Path(__file__).resolve().parents[2]
APP_TABLES = {"solve_runs", "run_events", "human_approvals"}


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'migrate.db'}"


@pytest.fixture
def alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def test_upgrade_head_creates_all_tables(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    assert _tables(engine) >= APP_TABLES
    engine.dispose()


def test_migration_matches_models(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()
    assert diff == []


def test_downgrade_base_removes_all_tables(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")

    engine = create_db_engine(db_url)
    assert _tables(engine) & APP_TABLES == set()
    engine.dispose()


def test_round_trip_can_upgrade_again(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    assert _tables(engine) >= APP_TABLES
    engine.dispose()


def test_env_falls_back_to_settings_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path / 'from_settings.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    finally:
        get_settings.cache_clear()

    engine = create_db_engine(url)
    assert _tables(engine) >= APP_TABLES
    engine.dispose()


def test_offline_mode_emits_sql(alembic_cfg: Config, capsys: pytest.CaptureFixture[str]) -> None:
    command.upgrade(alembic_cfg, "head", sql=True)

    assert "CREATE TABLE solve_runs" in capsys.readouterr().out


# --- 0002: per-run sandbox image and setup command (TASK-017) -------------------------------

OLD_ROW = (
    "INSERT INTO solve_runs (id, repo_url, issue_number, status, test_command, retry_count, "
    "max_retries, created_at, updated_at) VALUES ('old-run', 'https://github.com/o/r', 1, "
    "'completed', 'pytest', 0, 3, '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
)


def _columns(engine: Engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("solve_runs")}


def test_0002_adds_two_nullable_columns(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "0001")
    engine = create_db_engine(db_url)
    assert not {"sandbox_image", "setup_command"} & _columns(engine)
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    columns = {c["name"]: c for c in inspect(engine).get_columns("solve_runs")}
    engine.dispose()
    for name in ("sandbox_image", "setup_command"):
        assert columns[name]["nullable"] is True
        assert getattr(columns[name]["type"], "length", None) == 256


def test_0002_keeps_existing_rows_and_leaves_the_new_columns_empty(
    alembic_cfg: Config, db_url: str
) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0001")
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        connection.execute(text(OLD_ROW))
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT test_command, sandbox_image, setup_command FROM solve_runs")
        ).one()
    engine.dispose()
    assert tuple(row) == ("pytest", None, None)


def test_0002_downgrades_cleanly_and_keeps_rows(alembic_cfg: Config, db_url: str) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        connection.execute(text(OLD_ROW))
    engine.dispose()

    command.downgrade(alembic_cfg, "0001")

    engine = create_db_engine(db_url)
    assert not {"sandbox_image", "setup_command"} & _columns(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM solve_runs")).scalar_one() == 1
    engine.dispose()


# --- 0003: users, sessions and run owners (TASK-021) ------------------------------------------


def test_0003_adds_users_sessions_and_the_run_owner(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "0002")
    engine = create_db_engine(db_url)
    assert {"users", "sessions"}.isdisjoint(_tables(engine))
    assert "user_id" not in _columns(engine)
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    assert {"users", "sessions"} <= _tables(engine)
    runs = {c["name"]: c for c in inspect(engine).get_columns("solve_runs")}
    assert runs["user_id"]["nullable"] is True
    users = {c["name"] for c in inspect(engine).get_columns("users")}
    assert users == {
        "id",
        "github_id",
        "login",
        "name",
        "avatar_url",
        "github_token_encrypted",
        "created_at",
        "last_login_at",
    }
    sessions = {c["name"] for c in inspect(engine).get_columns("sessions")}
    assert sessions == {"id", "user_id", "created_at", "expires_at"}
    engine.dispose()


def test_0003_keeps_existing_runs_and_leaves_them_without_an_owner(
    alembic_cfg: Config, db_url: str
) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0002")
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        connection.execute(text(OLD_ROW))
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        row = connection.execute(text("SELECT test_command, user_id FROM solve_runs")).one()
    engine.dispose()
    assert tuple(row) == ("pytest", None)


def test_0003_indexes_the_lookups_that_every_request_makes(
    alembic_cfg: Config, db_url: str
) -> None:
    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    inspector = inspect(engine)
    indexed = {
        table: {col for index in inspector.get_indexes(table) for col in index["column_names"]}
        for table in ("users", "sessions", "solve_runs")
    }
    engine.dispose()
    assert "github_id" in indexed["users"]
    assert {"user_id", "expires_at"} <= indexed["sessions"]
    assert "user_id" in indexed["solve_runs"]


def test_0003_makes_github_ids_unique(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    unique = [i for i in inspect(engine).get_indexes("users") if i["unique"]]
    engine.dispose()
    assert any(i["column_names"] == ["github_id"] for i in unique)


def test_0003_downgrades_cleanly_and_keeps_runs(alembic_cfg: Config, db_url: str) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        connection.execute(text(OLD_ROW))
    engine.dispose()

    command.downgrade(alembic_cfg, "0002")

    engine = create_db_engine(db_url)
    assert {"users", "sessions"}.isdisjoint(_tables(engine))
    assert "user_id" not in _columns(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM solve_runs")).scalar_one() == 1
    engine.dispose()


def _seed_run_with_children(db_url: str) -> None:
    """A run that events and approvals point at, like every run that has been worked on."""
    from sqlalchemy import text

    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        connection.execute(text(OLD_ROW))
        connection.execute(
            text(
                "INSERT INTO run_events (run_id, node_name, event_type, message, created_at) "
                "VALUES ('old-run', 'fetch_issue', 'info', 'hello', '2026-12-01 00:00:00')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO human_approvals (run_id, approved, reviewer, created_at) "
                "VALUES ('old-run', 1, 'me', '2026-12-01 00:00:00')"
            )
        )
    engine.dispose()


def test_0003_upgrades_a_database_whose_runs_have_events_and_approvals(
    alembic_cfg: Config, db_url: str
) -> None:
    """Regression: SQLite rebuilds solve_runs and must not trip over rows that point at it."""
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0002")
    _seed_run_with_children(db_url)

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        counts = [
            connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in ("solve_runs", "run_events", "human_approvals")
        ]
        owner = connection.execute(text("SELECT user_id FROM solve_runs")).scalar_one()
        broken = connection.execute(text("PRAGMA foreign_key_check")).all()
        enforced = connection.execute(text("PRAGMA foreign_keys")).scalar_one()
    engine.dispose()
    assert counts == [1, 1, 1]
    assert owner is None
    assert broken == []
    assert enforced == 1  # the rebuild must not leave enforcement switched off


def test_0003_downgrades_a_database_whose_runs_have_events_and_approvals(
    alembic_cfg: Config, db_url: str
) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "head")
    _seed_run_with_children(db_url)

    command.downgrade(alembic_cfg, "0002")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        counts = [
            connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in ("solve_runs", "run_events", "human_approvals")
        ]
        broken = connection.execute(text("PRAGMA foreign_key_check")).all()
    engine.dispose()
    assert counts == [1, 1, 1]
    assert broken == []


def test_0003_can_be_run_again_after_a_failed_attempt_left_tables_behind(
    alembic_cfg: Config, db_url: str
) -> None:
    """SQLite keeps tables a failed migration created; running it again must pick up from there."""
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0002")
    _seed_run_with_children(db_url)
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        # What a first attempt that died at the rebuild of solve_runs leaves behind.
        Base.metadata.tables["users"].create(connection)
        Base.metadata.tables["sessions"].create(connection)
        connection.execute(text("CREATE TABLE _alembic_tmp_solve_runs (id VARCHAR(36))"))
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    assert "_alembic_tmp_solve_runs" not in _tables(engine)
    assert "user_id" in _columns(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM solve_runs")).scalar_one() == 1
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    inspector = inspect(engine)
    indexed = {
        index["name"]
        for table in ("users", "sessions", "solve_runs")
        for index in inspector.get_indexes(table)
    }
    engine.dispose()
    assert version == "0004"  # the newest migration; this test is about 0003's leftovers
    assert {"ix_users_github_id", "ix_sessions_user_id", "ix_solve_runs_user_id"} <= indexed


# --- 0004: the audit log (TASK-023) -----------------------------------------------------------

AUDIT_COLUMNS = {"id", "created_at", "actor_user_id", "actor_login", "action", "run_id", "detail"}


def test_0004_adds_the_audit_log(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "0003")
    engine = create_db_engine(db_url)
    assert "audit_log" not in _tables(engine)
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    assert "audit_log" in _tables(engine)
    columns = {c["name"]: c for c in inspect(engine).get_columns("audit_log")}
    assert set(columns) == AUDIT_COLUMNS
    assert columns["actor_user_id"]["nullable"] is True
    assert columns["run_id"]["nullable"] is True
    assert columns["actor_login"]["nullable"] is False
    assert columns["action"]["nullable"] is False
    engine.dispose()


def test_0004_indexes_what_the_log_is_read_by(alembic_cfg: Config, db_url: str) -> None:
    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    indexed = {
        column
        for index in inspect(engine).get_indexes("audit_log")
        for column in index["column_names"]
    }
    engine.dispose()
    assert indexed == {"created_at", "actor_user_id", "action", "run_id"}


def test_0004_keeps_the_log_when_a_run_or_user_is_gone(alembic_cfg: Config, db_url: str) -> None:
    """The run id is not a foreign key, and a deleted user only clears the link."""
    command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(db_url)
    keys = inspect(engine).get_foreign_keys("audit_log")
    engine.dispose()
    assert [(fk["referred_table"], fk["constrained_columns"]) for fk in keys] == [
        ("users", ["actor_user_id"])
    ]
    assert keys[0]["options"].get("ondelete") == "SET NULL"


def test_0004_upgrades_a_database_that_already_holds_runs_and_users(
    alembic_cfg: Config, db_url: str
) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0003")
    _seed_run_with_children(db_url)

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    with engine.connect() as connection:
        counts = [
            connection.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in ("solve_runs", "run_events", "human_approvals", "audit_log")
        ]
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()
    assert counts == [1, 1, 1, 0]


def test_0004_can_be_run_again_after_a_failed_attempt(alembic_cfg: Config, db_url: str) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "0003")
    engine = create_db_engine(db_url)
    with engine.begin() as connection:
        # What an attempt that created the table and one index, then stopped, leaves behind.
        Base.metadata.tables["audit_log"].create(connection, checkfirst=True)
        connection.execute(text("DROP INDEX IF EXISTS ix_audit_log_action"))
    engine.dispose()

    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    names = {i["name"] for i in inspect(engine).get_indexes("audit_log")}
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    engine.dispose()
    assert {"ix_audit_log_action", "ix_audit_log_run_id", "ix_audit_log_created_at"} <= names
    assert version == "0004"


def test_0004_downgrades_cleanly_and_keeps_everything_else(
    alembic_cfg: Config, db_url: str
) -> None:
    from sqlalchemy import text

    command.upgrade(alembic_cfg, "head")
    _seed_run_with_children(db_url)

    command.downgrade(alembic_cfg, "0003")

    engine = create_db_engine(db_url)
    assert "audit_log" not in _tables(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM solve_runs")).scalar_one() == 1
    engine.dispose()


def test_the_offline_script_for_0004_names_the_table(
    alembic_cfg: Config, capsys: pytest.CaptureFixture[str]
) -> None:
    command.upgrade(alembic_cfg, "0003:0004", sql=True)
    script = capsys.readouterr().out
    assert "CREATE TABLE audit_log" in script
    assert "CREATE INDEX ix_audit_log_run_id" in script
