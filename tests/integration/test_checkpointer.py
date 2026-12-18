import os
from pathlib import Path
from typing import TypedDict

import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from issue_solver.core.config import Settings
from issue_solver.db.checkpointer import _postgres_conninfo, create_checkpointer

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")


class _State(TypedDict):
    value: int


def _double(state: _State) -> _State:
    return {"value": state["value"] * 2}


def _settings(tmp_path: Path, database_url: str) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        checkpoint_db_path=tmp_path / "data" / "checkpoints.db",
    )


def test_sqlite_url_returns_sqlite_saver(tmp_path: Path) -> None:
    saver = create_checkpointer(_settings(tmp_path, "sqlite:///./data/app.db"))

    assert isinstance(saver, SqliteSaver)
    assert (tmp_path / "data").is_dir()


def test_sqlite_checkpoints_survive_a_new_saver(tmp_path: Path) -> None:
    settings = _settings(tmp_path, f"sqlite:///{tmp_path / 'app.db'}")
    config = {"configurable": {"thread_id": "run-1"}}

    builder = StateGraph(_State)
    builder.add_node("double", _double)
    builder.add_edge(START, "double")
    builder.add_edge("double", END)
    builder.compile(checkpointer=create_checkpointer(settings)).invoke({"value": 21}, config)  # type: ignore[arg-type]

    reopened = builder.compile(checkpointer=create_checkpointer(settings))
    assert reopened.get_state(config).values == {"value": 42}  # type: ignore[arg-type]


def test_postgres_url_returns_postgres_saver_without_a_server(tmp_path: Path) -> None:
    url = "postgresql+psycopg://user:pass@127.0.0.1:1/issue_solver"

    saver = create_checkpointer(_settings(tmp_path, url))
    try:
        assert isinstance(saver, PostgresSaver)
    finally:
        saver.conn.close()  # type: ignore[union-attr]


def test_postgres_conninfo_drops_driver_and_keeps_password() -> None:
    conninfo = _postgres_conninfo("postgresql+psycopg://user:p%40ss@db:5432/app")

    assert conninfo == "postgresql://user:p%40ss@db:5432/app"


def test_unsupported_backend_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unsupported"):
        create_checkpointer(_settings(tmp_path, "mysql://user:pass@localhost/db"))


@pytest.mark.skipif(POSTGRES_URL is None, reason="set TEST_POSTGRES_URL to run against Postgres")
def test_postgres_saver_setup_against_live_server(tmp_path: Path) -> None:
    assert POSTGRES_URL is not None
    saver = create_checkpointer(_settings(tmp_path, POSTGRES_URL))
    try:
        saver.setup()  # type: ignore[attr-defined]
        assert list(saver.list({"configurable": {"thread_id": "no-such-thread"}})) == []
    finally:
        saver.conn.close()  # type: ignore[union-attr]
