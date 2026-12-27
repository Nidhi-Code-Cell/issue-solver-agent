"""Whose GitHub token a run acts with. A signed-in user's run must never use anyone else's."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from issue_solver.api import executor as executor_module
from issue_solver.api.executor import _run_token, build_node_deps
from issue_solver.core.config import Settings
from issue_solver.core.crypto import TokenCipher, generate_key
from issue_solver.core.exceptions import AuthError, GitHubClientError
from issue_solver.db.auth_repository import AuthRepository
from issue_solver.db.models import Base
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine

KEY = generate_key()
OPERATOR_TOKEN = "ghp_OperatorsOwnPersonalToken1234567890"
ALICE_TOKEN = "gho_AliceSignedInToken1234567890abcdef"
BOB_TOKEN = "gho_BobSignedInToken1234567890abcdefgh"


def settings(mode: str = "github", **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "auth_mode": mode,
        "github_token": OPERATOR_TOKEN,  # present on purpose: it must never be used in github mode
    }
    if mode == "github":
        values.update(
            github_oauth_client_id="id",
            github_oauth_client_secret="secret",
            oauth_redirect_url="http://localhost:8000/auth/callback",
            token_encryption_key=KEY,
        )
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture
def engine(tmp_path: object) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path}/token.db")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def repository(engine: Engine) -> Iterator[RunRepository]:
    with SessionLocal(bind=engine) as db:
        yield RunRepository(db)


def add_user(
    repository: RunRepository, github_id: int, login: str, token: str, key: str = KEY
) -> str:
    session: Session = repository.session
    return (
        AuthRepository(session, TokenCipher(key))
        .upsert_user(github_id=github_id, login=login, name=None, avatar_url=None, token=token)
        .id
    )


class TestSignInMode:
    def test_a_run_acts_with_its_owners_token(self, repository: RunRepository) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        assert _run_token(settings(), repository, alice) == ALICE_TOKEN

    def test_each_owner_gets_their_own_token(self, repository: RunRepository) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        bob = add_user(repository, 2, "bob", BOB_TOKEN)
        assert _run_token(settings(), repository, alice) == ALICE_TOKEN
        assert _run_token(settings(), repository, bob) == BOB_TOKEN

    def test_the_operators_token_is_never_used_even_when_it_is_set(
        self, repository: RunRepository
    ) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        assert _run_token(settings(), repository, alice) != OPERATOR_TOKEN

    def test_a_run_with_no_owner_does_not_fall_back_to_the_operators_token(
        self, repository: RunRepository
    ) -> None:
        with pytest.raises(AuthError) as caught:
            _run_token(settings(), repository, None)
        assert OPERATOR_TOKEN not in str(caught.value)
        assert "no signed-in owner" in str(caught.value)

    def test_an_owner_who_no_longer_exists_does_not_fall_back_either(
        self, repository: RunRepository
    ) -> None:
        with pytest.raises(AuthError, match="no longer exists"):
            _run_token(settings(), repository, "00000000-0000-0000-0000-000000000000")

    def test_a_changed_encryption_key_asks_the_user_to_sign_in_again(
        self, repository: RunRepository
    ) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        with pytest.raises(AuthError, match="Sign in again") as caught:
            _run_token(settings(token_encryption_key=generate_key()), repository, alice)
        assert ALICE_TOKEN not in str(caught.value) and OPERATOR_TOKEN not in str(caught.value)

    def test_the_operators_token_is_not_even_checked_for_being_a_placeholder(
        self, repository: RunRepository
    ) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        assert (
            _run_token(settings(github_token="ghp_your_token_here"), repository, alice)
            == ALICE_TOKEN
        )


class TestLocalMode:
    def test_the_operators_token_is_used(self, repository: RunRepository) -> None:
        assert _run_token(settings("local"), repository, None) == OPERATOR_TOKEN

    def test_a_user_id_changes_nothing_without_sign_in(self, repository: RunRepository) -> None:
        assert _run_token(settings("local"), repository, "some-user") == OPERATOR_TOKEN

    @pytest.mark.parametrize("bad", [None, "", "  ", "ghp_your_token_here"])
    def test_a_missing_or_placeholder_token_still_fails_early_with_the_usual_message(
        self, repository: RunRepository, bad: str | None
    ) -> None:
        with pytest.raises(GitHubClientError, match="GITHUB_TOKEN is not set"):
            _run_token(settings("local", github_token=bad), repository, None)


class TestBuildNodeDeps:
    @pytest.fixture(autouse=True)
    def no_outside_world(self, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        client = MagicMock(name="GitHubClient")
        monkeypatch.setattr(executor_module, "GitHubClient", client)
        monkeypatch.setattr(executor_module, "get_chat_model", lambda _settings: MagicMock())
        monkeypatch.setattr(executor_module, "DockerSandboxRunner", lambda _settings: MagicMock())
        return client

    def test_the_run_carries_its_owners_token_everywhere_it_is_used(
        self, repository: RunRepository, no_outside_world: MagicMock
    ) -> None:
        alice = add_user(repository, 1, "alice", ALICE_TOKEN)
        deps = build_node_deps(settings(), repository, alice)
        assert deps.github_token == ALICE_TOKEN
        no_outside_world.assert_called_once_with(token=ALICE_TOKEN)

    def test_a_run_without_an_owner_cannot_be_started_in_sign_in_mode(
        self, repository: RunRepository, no_outside_world: MagicMock
    ) -> None:
        with pytest.raises(AuthError):
            build_node_deps(settings(), repository, None)
        no_outside_world.assert_not_called()

    def test_local_mode_builds_with_the_operators_token(
        self, repository: RunRepository, no_outside_world: MagicMock
    ) -> None:
        deps = build_node_deps(settings("local"), repository)
        assert deps.github_token == OPERATOR_TOKEN
        no_outside_world.assert_called_once_with(token=OPERATOR_TOKEN)
