"""Users, sessions and run ownership in the database."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from issue_solver.core.crypto import TokenCipher, generate_key, hash_secret
from issue_solver.core.exceptions import AuthError, RunNotFoundError
from issue_solver.db.auth_repository import AuthRepository
from issue_solver.db.models import AuthSession, Base, SolveRun, User
from issue_solver.db.repository import RunRepository
from issue_solver.db.session import SessionLocal, create_db_engine

REPO = "https://github.com/octocat/hello-world"
KEY = generate_key()
TOKEN = "gho_16C7e42F292c6912E7710c838347Ae178B4a"


@pytest.fixture
def engine(tmp_path: object) -> Iterator[Engine]:
    engine = create_db_engine(f"sqlite:///{tmp_path}/auth.db")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with SessionLocal(bind=engine) as db:
        yield db


@pytest.fixture
def auth(session: Session) -> AuthRepository:
    return AuthRepository(session, TokenCipher(KEY))


def add_user(
    auth: AuthRepository, github_id: int = 1, login: str = "alice", token: str = TOKEN
) -> User:
    return auth.upsert_user(
        github_id=github_id, login=login, name=None, avatar_url=None, token=token
    )


class TestUsers:
    def test_a_new_user_is_created(self, auth: AuthRepository, session: Session) -> None:
        user = auth.upsert_user(
            github_id=583231,
            login="octocat",
            name="The Octocat",
            avatar_url="https://a.example/x.png",
            token=TOKEN,
        )
        assert len(user.id) == 36
        stored = session.get(User, user.id)
        assert stored is not None
        assert (stored.github_id, stored.login, stored.name) == (583231, "octocat", "The Octocat")

    def test_the_token_is_encrypted_in_the_row_itself(
        self, auth: AuthRepository, engine: Engine
    ) -> None:
        add_user(auth)
        with engine.connect() as connection:
            raw = connection.execute(text("SELECT github_token_encrypted FROM users")).scalar_one()
        assert TOKEN not in raw
        assert "gho_" not in raw
        assert TokenCipher(KEY).decrypt(raw) == TOKEN

    def test_the_same_account_is_one_user_with_a_refreshed_token_and_name(
        self, auth: AuthRepository, session: Session
    ) -> None:
        first = add_user(auth, login="alice", token="gho_old")
        again = auth.upsert_user(
            github_id=1, login="alice-new", name="Alice", avatar_url=None, token="gho_new"
        )

        assert again.id == first.id
        assert session.scalars(select(User)).all() == [again]
        assert (again.login, again.name) == ("alice-new", "Alice")
        assert auth.get_token(first.id) == "gho_new"

    def test_accounts_are_matched_on_github_id_not_on_the_name(
        self, auth: AuthRepository, session: Session
    ) -> None:
        a = add_user(auth, github_id=1, login="same-name")
        b = add_user(auth, github_id=2, login="same-name")
        assert a.id != b.id
        assert len(session.scalars(select(User)).all()) == 2

    def test_a_returning_user_keeps_their_runs(
        self, auth: AuthRepository, session: Session
    ) -> None:
        user = add_user(auth)
        run = RunRepository(session).create_run(REPO, 1, user_id=user.id)
        add_user(auth, token="gho_other")
        assert RunRepository(session).get_run(run.id, refresh=True).user_id == user.id

    def test_the_token_can_be_read_back(self, auth: AuthRepository) -> None:
        assert auth.get_token(add_user(auth).id) == TOKEN

    def test_an_unknown_user_has_no_token(self, auth: AuthRepository) -> None:
        with pytest.raises(AuthError, match="no longer exists"):
            auth.get_token("00000000-0000-0000-0000-000000000000")

    def test_a_changed_key_means_signing_in_again_not_a_crash_or_a_leak(
        self, session: Session
    ) -> None:
        user = add_user(AuthRepository(session, TokenCipher(KEY)))
        other = AuthRepository(session, TokenCipher(generate_key()))
        with pytest.raises(AuthError, match="Sign in again") as caught:
            other.get_token(user.id)
        assert TOKEN not in str(caught.value)

    def test_without_a_key_nothing_secret_can_be_stored_or_read(self, session: Session) -> None:
        bare = AuthRepository(session)
        with pytest.raises(AuthError, match="not configured"):
            bare.upsert_user(github_id=1, login="a", name=None, avatar_url=None, token=TOKEN)
        assert session.scalars(select(User)).all() == []
        with pytest.raises(AuthError):
            bare.get_token("x")


class TestSessions:
    def test_a_session_gives_back_its_user(self, auth: AuthRepository) -> None:
        user = add_user(auth)
        raw = auth.create_session(user.id, timedelta(hours=1))
        found = auth.get_session_user(raw)
        assert found is not None and found.id == user.id

    def test_only_the_hash_is_stored(self, auth: AuthRepository, session: Session) -> None:
        raw = auth.create_session(add_user(auth).id, timedelta(hours=1))
        (stored,) = session.scalars(select(AuthSession)).all()
        assert stored.id == hash_secret(raw) and stored.id != raw
        assert raw not in {
            row for row in session.execute(text("SELECT id FROM sessions")).scalars()
        }

    def test_each_session_is_unique_and_long(self, auth: AuthRepository) -> None:
        user = add_user(auth)
        values = {auth.create_session(user.id, timedelta(hours=1)) for _ in range(20)}
        assert len(values) == 20 and all(len(v) >= 43 for v in values)

    def test_the_hash_of_a_session_is_not_a_session(self, auth: AuthRepository) -> None:
        raw = auth.create_session(add_user(auth).id, timedelta(hours=1))
        assert auth.get_session_user(hash_secret(raw)) is None  # a leaked database row is useless

    @pytest.mark.parametrize(
        "value", ["", "nonsense", "a" * 257, "a" * 20000, "'; DROP TABLE sessions;--"]
    )
    def test_values_that_are_not_sessions_find_nobody(
        self, auth: AuthRepository, value: str
    ) -> None:
        add_user(auth)
        assert auth.get_session_user(value) is None

    def test_an_expired_session_finds_nobody_and_is_removed(
        self, auth: AuthRepository, session: Session
    ) -> None:
        raw = auth.create_session(add_user(auth).id, timedelta(hours=1))
        later = datetime.now(UTC) + timedelta(hours=2)
        assert auth.get_session_user(raw, now=later) is None
        assert session.scalars(select(AuthSession)).all() == []

    def test_a_session_works_until_its_last_moment(self, auth: AuthRepository) -> None:
        raw = auth.create_session(add_user(auth).id, timedelta(hours=1))
        assert auth.get_session_user(raw, now=datetime.now(UTC) + timedelta(minutes=59)) is not None

    def test_a_session_ends_exactly_at_its_expiry(self, auth: AuthRepository) -> None:
        raw = auth.create_session(add_user(auth).id, timedelta(seconds=30))
        assert auth.get_session_user(raw, now=datetime.now(UTC) + timedelta(seconds=31)) is None

    def test_deleting_a_session_ends_it(self, auth: AuthRepository) -> None:
        user = add_user(auth)
        keep = auth.create_session(user.id, timedelta(hours=1))
        drop = auth.create_session(user.id, timedelta(hours=1))
        auth.delete_session(drop)
        assert auth.get_session_user(drop) is None
        assert auth.get_session_user(keep) is not None

    def test_deleting_a_session_that_does_not_exist_is_fine(self, auth: AuthRepository) -> None:
        auth.delete_session("nope")
        auth.delete_session("")

    def test_expired_sessions_can_be_swept(self, auth: AuthRepository, session: Session) -> None:
        user = add_user(auth)
        auth.create_session(user.id, timedelta(hours=-1))
        auth.create_session(user.id, timedelta(hours=-2))
        live = auth.create_session(user.id, timedelta(hours=1))
        assert auth.delete_expired_sessions() == 2
        assert [s.id for s in session.scalars(select(AuthSession))] == [hash_secret(live)]

    def test_a_session_whose_user_vanished_finds_nobody(
        self, auth: AuthRepository, session: Session
    ) -> None:
        user = add_user(auth)
        raw = auth.create_session(user.id, timedelta(hours=1))
        session.delete(user)
        session.commit()
        assert auth.get_session_user(raw) is None


class TestRunOwnership:
    def test_a_run_remembers_its_owner(self, auth: AuthRepository, session: Session) -> None:
        user = add_user(auth)
        run = RunRepository(session).create_run(REPO, 1, user_id=user.id)
        assert RunRepository(session).get_run(run.id, refresh=True).user_id == user.id

    def test_a_run_without_an_owner_is_still_allowed(self, session: Session) -> None:
        assert RunRepository(session).create_run(REPO, 1).user_id is None

    def test_the_owner_gets_the_run(self, auth: AuthRepository, session: Session) -> None:
        user = add_user(auth)
        runs = RunRepository(session)
        run = runs.create_run(REPO, 1, user_id=user.id)
        assert runs.get_owned_run(run.id, user.id).id == run.id

    def test_someone_else_is_told_the_run_does_not_exist(
        self, auth: AuthRepository, session: Session
    ) -> None:
        alice, bob = add_user(auth, 1, "alice"), add_user(auth, 2, "bob")
        runs = RunRepository(session)
        run = runs.create_run(REPO, 1, user_id=alice.id)
        with pytest.raises(RunNotFoundError) as foreign:
            runs.get_owned_run(run.id, bob.id)
        with pytest.raises(RunNotFoundError) as missing:
            runs.get_owned_run("00000000-0000-0000-0000-000000000000", bob.id)
        assert str(foreign.value).split(":")[0] == str(missing.value).split(":")[0]

    def test_a_run_without_an_owner_belongs_to_nobody(
        self, auth: AuthRepository, session: Session
    ) -> None:
        user = add_user(auth)
        runs = RunRepository(session)
        orphan = runs.create_run(REPO, 1)
        with pytest.raises(RunNotFoundError):
            runs.get_owned_run(orphan.id, user.id)

    def test_with_no_owner_given_any_run_is_returned(
        self, auth: AuthRepository, session: Session
    ) -> None:
        # Local mode has no sign-in, so nothing is scoped.
        runs = RunRepository(session)
        run = runs.create_run(REPO, 1, user_id=add_user(auth).id)
        assert runs.get_owned_run(run.id, None).id == run.id

    def test_listing_and_counting_cover_only_the_owners_runs(
        self, auth: AuthRepository, session: Session
    ) -> None:
        alice, bob = add_user(auth, 1, "alice"), add_user(auth, 2, "bob")
        runs = RunRepository(session)
        mine = [runs.create_run(REPO, n, user_id=alice.id).id for n in (1, 2, 3)]
        runs.create_run(REPO, 9, user_id=bob.id)
        runs.create_run(REPO, 10)

        page, total = runs.list_runs(owner_id=alice.id)
        assert total == 3 and {r.id for r in page} == set(mine)
        assert runs.list_runs(owner_id=bob.id)[1] == 1
        assert runs.list_runs()[1] == 5  # no owner given: everything (local mode)
        assert runs.list_runs(status="queued", limit=2, offset=0, owner_id=alice.id)[1] == 3
        assert len(runs.list_runs(limit=2, offset=2, owner_id=alice.id)[0]) == 1

    def test_the_session_is_available_for_repositories_that_must_share_it(
        self, session: Session
    ) -> None:
        assert RunRepository(session).session is session

    def test_deleting_a_user_keeps_their_runs_but_cuts_the_link(self, engine: Engine) -> None:
        with engine.begin() as connection:
            connection.execute(text("PRAGMA foreign_keys=ON"))
        with SessionLocal(bind=engine) as db:
            db.execute(text("PRAGMA foreign_keys=ON"))
            auth = AuthRepository(db, TokenCipher(KEY))
            user = add_user(auth)
            run = RunRepository(db).create_run(REPO, 1, user_id=user.id)
            db.delete(db.get(User, user.id))
            db.commit()
            db.expire_all()
            kept = db.get(SolveRun, run.id)
            assert kept is not None
            assert kept.user_id is None
