"""Fixtures shared by the API integration tests."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from api_support import Api, build_api
from issue_solver.db.models import Base
from issue_solver.db.session import create_db_engine


@pytest.fixture
def api_engine(tmp_path: Path) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'api.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def make_api(tmp_path: Path, api_engine: Engine) -> Iterator[Any]:
    """Factory for running APIs. Call it twice in one test to simulate a server restart."""
    clients: list[TestClient] = []

    def build(**kwargs: Any) -> Api:
        client, api = build_api(tmp_path, api_engine, **kwargs)
        client.__enter__()  # runs the app's startup
        clients.append(client)
        return api

    yield build
    for client in clients:
        client.__exit__(None, None, None)
