"""FastAPI dependencies: the per-request database session and repositories, and app-level services.

Services live on ``app.state`` (set up in ``main.lifespan``), so each app instance, including
the ones created in tests, owns its own database engine, executor and checkpointer. One database
session is shared by everything a single request uses, and is always closed afterwards.
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from issue_solver.api.executor import RunExecutor
from issue_solver.core.config import Settings
from issue_solver.core.crypto import TokenCipher
from issue_solver.db.audit_repository import AuditRepository
from issue_solver.db.auth_repository import AuthRepository
from issue_solver.db.repository import RunRepository


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def get_repository(session: SessionDep) -> RunRepository:
    return RunRepository(session)


def get_executor(request: Request) -> RunExecutor:
    executor: RunExecutor = request.app.state.executor
    return executor


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_cipher(request: Request) -> TokenCipher | None:
    cipher: TokenCipher | None = getattr(request.app.state, "cipher", None)
    return cipher


CipherDep = Annotated[TokenCipher | None, Depends(get_cipher)]


def get_auth_repository(session: SessionDep, cipher: CipherDep) -> AuthRepository:
    return AuthRepository(session, cipher)


def get_audit_repository(session: SessionDep) -> AuditRepository:
    return AuditRepository(session)


RepositoryDep = Annotated[RunRepository, Depends(get_repository)]
ExecutorDep = Annotated[RunExecutor, Depends(get_executor)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
AuthRepositoryDep = Annotated[AuthRepository, Depends(get_auth_repository)]
AuditDep = Annotated[AuditRepository, Depends(get_audit_repository)]
