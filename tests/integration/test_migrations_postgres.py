"""The migrations on a real PostgreSQL (TASK-022).

Until now they were only ever run on SQLite, which is not what a deployment uses. These tests run
only when ``TEST_POSTGRES_URL`` names a server, for example::

    docker run -d -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=test postgres:16-alpine
    TEST_POSTGRES_URL=postgresql+psycopg://postgres:test@127.0.0.1:55432/postgres pytest ...

Each test works in its own schema, which is dropped afterwards, so nothing else in that database
is touched. CI provides the server (see ``.github/workflows/ci.yml``).
"""

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url

from issue_solver.db.models import Base
from issue_solver.db.session import create_db_engine

ROOT = Path(__file__).resolve().parents[2]
POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
APP_TABLES = {"solve_runs", "run_events", "human_approvals", "users", "sessions", "audit_log"}

needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not set")


@pytest.fixture
def pg_url() -> Iterator[str]:
    """A URL whose connections see only a fresh, empty schema."""
    assert POSTGRES_URL
    schema = f"t_{uuid4().hex[:12]}"
    admin = create_engine(POSTGRES_URL)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    url = make_url(POSTGRES_URL).update_query_dict({"options": f"-csearch_path={schema}"})
    yield url.render_as_string(hide_password=False)
    with admin.begin() as connection:
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


@pytest.fixture
def cfg(pg_url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    # The config file format treats "%" as special, and the URL carries an encoded "=" (%3D).
    config.set_main_option("sqlalchemy.url", pg_url.replace("%", "%%"))
    return config


@pytest.fixture
def engine(pg_url: str) -> Iterator[Engine]:
    engine = create_db_engine(pg_url)
    yield engine
    engine.dispose()


def _seed_run_with_children(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO solve_runs (id, repo_url, issue_number, status, test_command, "
                "retry_count, max_retries, created_at, updated_at) VALUES "
                "('old-run', 'https://github.com/o/r', 1, 'completed', 'pytest', 0, 3, "
                "now(), now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO run_events (run_id, node_name, event_type, message, created_at) "
                "VALUES ('old-run', 'fetch_issue', 'info', 'hello', now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO human_approvals (run_id, approved, reviewer, created_at) "
                "VALUES ('old-run', true, 'me', now())"
            )
        )


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


@needs_postgres
class TestOnPostgres:
    def test_upgrade_head_builds_every_table(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        assert set(inspect(engine).get_table_names()) >= APP_TABLES

    def test_the_schema_it_builds_is_the_one_the_models_describe(
        self, cfg: Config, engine: Engine
    ) -> None:
        command.upgrade(cfg, "head")
        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        assert diff == []

    def test_running_it_again_changes_nothing(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        command.upgrade(cfg, "head")  # what happens at every start of the API container
        assert set(inspect(engine).get_table_names()) >= APP_TABLES

    def test_a_database_with_runs_upgrades_and_keeps_them(
        self, cfg: Config, engine: Engine
    ) -> None:
        command.upgrade(cfg, "0002")
        _seed_run_with_children(engine)

        command.upgrade(cfg, "head")

        assert [_count(engine, t) for t in ("solve_runs", "run_events", "human_approvals")] == [
            1,
            1,
            1,
        ]
        with engine.connect() as connection:
            assert connection.execute(text("SELECT user_id FROM solve_runs")).scalar_one() is None

    def test_the_run_owner_is_a_named_foreign_key_that_clears_when_the_user_goes(
        self, cfg: Config, engine: Engine
    ) -> None:
        command.upgrade(cfg, "head")
        foreign_keys = {fk["name"]: fk for fk in inspect(engine).get_foreign_keys("solve_runs")}
        assert "fk_solve_runs_user_id" in foreign_keys
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_id, login, github_token_encrypted, created_at, "
                    "last_login_at) VALUES ('u1', 5000000000, 'octocat', 'x', now(), now())"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO solve_runs (id, user_id, repo_url, issue_number, status, "
                    "test_command, retry_count, max_retries, created_at, updated_at) VALUES "
                    "('r1', 'u1', 'https://github.com/o/r', 1, 'queued', 'pytest', 0, 3, "
                    "now(), now())"
                )
            )
            connection.execute(text("DELETE FROM users WHERE id = 'u1'"))
            owner = connection.execute(text("SELECT user_id FROM solve_runs")).scalar_one()
        assert owner is None  # the run stays, ownerless

    def test_sessions_go_with_their_user(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_id, login, github_token_encrypted, created_at, "
                    "last_login_at) VALUES ('u1', 1, 'octocat', 'x', now(), now())"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO sessions (id, user_id, created_at, expires_at) "
                    "VALUES ('hash', 'u1', now(), now())"
                )
            )
            connection.execute(text("DELETE FROM users WHERE id = 'u1'"))
            left = connection.execute(text("SELECT count(*) FROM sessions")).scalar_one()
        assert left == 0

    def test_github_ids_beyond_32_bits_fit(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_id, login, github_token_encrypted, created_at, "
                    "last_login_at) VALUES ('u1', 9000000000, 'octocat', 'x', now(), now())"
                )
            )
            stored = connection.execute(text("SELECT github_id FROM users")).scalar_one()
        assert stored == 9_000_000_000

    def test_timestamps_keep_their_time_zone(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        with engine.connect() as connection:
            kinds = {
                row[0]
                for row in connection.execute(
                    text(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND column_name IN "
                        "('created_at', 'updated_at', 'expires_at', 'last_login_at')"
                    )
                )
            }
        assert kinds == {"timestamp with time zone"}

    def test_downgrade_with_data_in_place_keeps_the_runs(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        _seed_run_with_children(engine)

        command.downgrade(cfg, "0002")

        assert "users" not in inspect(engine).get_table_names()
        assert [_count(engine, t) for t in ("solve_runs", "run_events", "human_approvals")] == [
            1,
            1,
            1,
        ]

    def test_the_audit_log_outlives_the_user_and_the_run_it_names(
        self, cfg: Config, engine: Engine
    ) -> None:
        command.upgrade(cfg, "head")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (id, github_id, login, github_token_encrypted, created_at, "
                    "last_login_at) VALUES ('u1', 1, 'octocat', 'x', now(), now())"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO audit_log (created_at, actor_user_id, actor_login, action, "
                    "run_id, detail) VALUES (now(), 'u1', 'octocat', 'run.approved', "
                    "'a-run-that-is-gone', 'result=completed')"
                )
            )
            connection.execute(text("DELETE FROM users WHERE id = 'u1'"))
            row = connection.execute(
                text("SELECT actor_user_id, actor_login, run_id FROM audit_log")
            ).one()
        assert tuple(row) == (None, "octocat", "a-run-that-is-gone")

    def test_the_audit_log_ids_count_up_by_themselves(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        with engine.begin() as connection:
            for _ in range(3):
                connection.execute(
                    text(
                        "INSERT INTO audit_log (created_at, actor_login, action) "
                        "VALUES (now(), 'local', 'run.created')"
                    )
                )
            ids = [r[0] for r in connection.execute(text("SELECT id FROM audit_log ORDER BY id"))]
        assert ids == sorted(set(ids)) and len(ids) == 3

    def test_a_database_at_the_previous_version_upgrades_with_its_data(
        self, cfg: Config, engine: Engine
    ) -> None:
        command.upgrade(cfg, "0003")
        _seed_run_with_children(engine)
        command.upgrade(cfg, "head")
        assert _count(engine, "solve_runs") == 1
        assert _count(engine, "audit_log") == 0

    def test_a_full_round_trip_works(self, cfg: Config, engine: Engine) -> None:
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")
        assert set(inspect(engine).get_table_names()) & APP_TABLES == set()
        command.upgrade(cfg, "head")
        assert set(inspect(engine).get_table_names()) >= APP_TABLES


def test_the_postgres_script_can_be_written_without_a_server(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offline mode (``alembic upgrade head --sql``) targets PostgreSQL too."""
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", "postgresql+psycopg://u:p@127.0.0.1:1/none")

    command.upgrade(config, "head", sql=True)

    script = capsys.readouterr().out
    assert "CREATE TABLE users" in script
    assert "CREATE TABLE sessions" in script
    assert "fk_solve_runs_user_id" in script
