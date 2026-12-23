"""``GET /health``: liveness and readiness."""

import logging

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from issue_solver import __version__
from issue_solver.api.schemas import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


def _database_is_connected(request: Request) -> bool:
    try:
        with request.app.state.session_factory() as session:
            session.execute(text("SELECT 1"))
        return True
    except Exception:
        logger.warning("Health check: the database is not reachable", exc_info=True)
        return False


def _docker_is_up(request: Request) -> bool:
    try:
        return bool(request.app.state.docker_check())
    except Exception:
        logger.warning("Health check: the Docker probe failed", exc_info=True)
        return False


@router.get("/health", response_model=HealthResponse)
def health(request: Request, response: Response) -> HealthResponse:
    """``ok`` when everything works, ``degraded`` (200) when only Docker is missing, and
    ``unavailable`` (503) when the database cannot be reached."""
    database_ok = _database_is_connected(request)
    docker_ok = _docker_is_up(request)

    if not database_ok:
        response.status_code = 503
        status = "unavailable"
    else:
        status = "ok" if docker_ok else "degraded"
    return HealthResponse(
        status=status,  # type: ignore[arg-type]
        version=__version__,
        database="connected" if database_ok else "unavailable",
        docker="available" if docker_ok else "unavailable",
    )
