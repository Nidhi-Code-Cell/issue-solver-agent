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
