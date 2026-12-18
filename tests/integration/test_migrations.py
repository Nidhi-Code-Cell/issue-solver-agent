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
