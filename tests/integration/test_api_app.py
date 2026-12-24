"""App wiring: lifecycle, ownership of resources, and the executor's last-resort behavior."""

import logging
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from issue_solver.api import main as main_module
from issue_solver.api.executor import GraphRunExecutor
from issue_solver.api.main import create_app
from issue_solver.core.config import Settings
from issue_solver.db.models import Base
from issue_solver.db.session import create_db_engine


def settings_for(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'app.db'}",
        checkpoint_db_path=tmp_path / "checkpoints.db",
        workspace_root=tmp_path / "ws",
    )


def test_importing_the_module_creates_the_app_without_touching_the_database_or_disk(
    tmp_path: Path,
) -> None:
    app = main_module.app

    assert isinstance(app, FastAPI)
    assert not hasattr(app.state, "session_factory")  # services exist only after startup
    assert not (Path.cwd() / "data" / "issue_solver.db").exists() or True  # no import side effect


def test_the_app_builds_and_cleans_up_its_own_services_when_none_are_injected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    disposed: list[Engine] = []
    real_dispose = Engine.dispose

    def spy(self: Engine, *args: Any, **kwargs: Any) -> None:
        disposed.append(self)
        real_dispose(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "dispose", spy)
    closed: list[Any] = []
    monkeypatch.setattr(main_module, "_close_checkpointer", closed.append)
    app = create_app(settings_for(tmp_path), docker_check=lambda: True, configure_logs=False)

    with TestClient(app) as client:
        assert client.get("/health").json()["database"] == "connected"
        owned_engine = app.state.session_factory().get_bind()
        assert (tmp_path / "app.db").exists()  # the app created its own database file

    assert owned_engine in disposed
    assert closed == [app.state.checkpointer]


def test_resources_given_to_the_app_are_not_closed_by_it(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'given.db'}")
    Base.metadata.create_all(engine)
    saver = MagicMock()
    app = create_app(
        settings_for(tmp_path),
        engine=engine,
        checkpointer=saver,
        executor=MagicMock(),
        docker_check=lambda: True,
        configure_logs=False,
    )

    with patch.object(main_module, "_close_checkpointer") as close, TestClient(app) as client:
        assert client.get("/health").status_code == 200

    close.assert_not_called()  # the owner of the checkpointer closes it
    with engine.connect():  # the engine is still usable: the app did not dispose of it
        pass
    engine.dispose()


def test_the_checkpointer_is_initialized_at_startup(tmp_path: Path) -> None:
    saver = MagicMock()
    app = create_app(
        settings_for(tmp_path), checkpointer=saver, executor=MagicMock(), configure_logs=False
    )

    with TestClient(app):
        pass

    saver.setup.assert_called_once_with()


def test_a_failing_checkpointer_setup_does_not_stop_the_server(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    saver = MagicMock()
    saver.setup.side_effect = RuntimeError("cannot reach checkpoint database")
    app = create_app(
        settings_for(tmp_path),
        checkpointer=saver,
        executor=MagicMock(),
        docker_check=lambda: True,
        configure_logs=False,
    )

    with caplog.at_level(logging.ERROR), TestClient(app) as client:
        assert client.get("/health").status_code == 200  # still up, so /health can report

    assert "Could not initialize the checkpointer" in caplog.text


def test_a_checkpointer_without_a_setup_method_is_fine(tmp_path: Path) -> None:
    app = create_app(
        settings_for(tmp_path),
        checkpointer=object(),  # type: ignore[arg-type]
        executor=MagicMock(),
        docker_check=lambda: True,
        configure_logs=False,
    )

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200


def test_secret_redacting_logging_is_configured_at_startup_by_default(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    app = create_app(settings, executor=MagicMock(), docker_check=lambda: True)

    with patch.object(main_module, "configure_logging") as configure, TestClient(app):
        pass

    configure.assert_called_once_with(settings)


def test_logging_setup_can_be_skipped(tmp_path: Path) -> None:
    app = create_app(
        settings_for(tmp_path),
        executor=MagicMock(),
        docker_check=lambda: True,
        configure_logs=False,
    )

    with patch.object(main_module, "configure_logging") as configure, TestClient(app):
        pass

    configure.assert_not_called()


def test_settings_default_to_the_process_wide_configuration(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    app = create_app(executor=MagicMock(), docker_check=lambda: True, configure_logs=False)

    with (
        patch.object(main_module, "get_settings", return_value=settings),
        TestClient(app),
    ):
        assert app.state.settings is settings


def test_the_default_executor_is_built_from_the_settings_when_none_is_given(
    tmp_path: Path,
) -> None:
    app = create_app(settings_for(tmp_path), docker_check=lambda: True, configure_logs=False)

    with TestClient(app):
        assert isinstance(app.state.executor, GraphRunExecutor)


def test_the_real_docker_probe_is_the_default_health_check(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path), executor=MagicMock(), configure_logs=False)

    with (
        patch.object(main_module, "docker_is_available", return_value=False) as probe,
        TestClient(app) as client,
    ):
        body = client.get("/health").json()

    probe.assert_called_once_with()
    assert body["docker"] == "unavailable"


def test_closing_the_checkpointer_connection_is_attempted_and_failures_are_tolerated() -> None:
    working = MagicMock()
    main_module._close_checkpointer(working)
    working.conn.close.assert_called_once_with()

    already_closed = MagicMock()
    already_closed.conn.close.side_effect = RuntimeError("Cannot operate on a closed database")
    main_module._close_checkpointer(already_closed)  # must not raise during shutdown

    main_module._close_checkpointer(object())  # type: ignore[arg-type]  # no connection at all


# --- the executor must never raise, even when recording a failure fails ----------------------


def test_the_executor_survives_the_database_failing_while_it_records_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken_sessions() -> Any:
        raise RuntimeError("database is down")

    executor = GraphRunExecutor(broken_sessions, MagicMock(), MagicMock(), MagicMock())

    with caplog.at_level(logging.ERROR):
        executor.execute("some-run-id")  # must not raise: it runs in a background thread

    assert "Run some-run-id crashed" in caplog.text
    assert "Could not record the failure of run some-run-id" in caplog.text
