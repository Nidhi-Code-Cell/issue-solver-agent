"""Persistence for signed-in users and their browser sessions."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from issue_solver.core.crypto import TokenCipher, hash_secret, new_secret
from issue_solver.core.exceptions import AuthError
from issue_solver.db.models import AuthSession, User


class AuthRepository:
    """Users, their encrypted GitHub tokens, and sessions. Every write is one transaction."""

    def __init__(self, session: Session, cipher: TokenCipher | None = None) -> None:
        self._session = session
        self._cipher = cipher

    def _need_cipher(self) -> TokenCipher:
        if self._cipher is None:
            raise AuthError("Sign-in is not configured on this server.")
        return self._cipher

    def _commit(self) -> None:
        try:
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

    # -- users --------------------------------------------------------------------------------

    def upsert_user(
        self,
        *,
        github_id: int,
        login: str,
        name: str | None,
        avatar_url: str | None,
        token: str,
    ) -> User:
        """Create the user, or refresh their name and token if they have signed in before.

        Users are matched on GitHub's numeric id, not the login: a login can be renamed, or
        reused by somebody else after the original owner leaves.
        """
        encrypted = self._need_cipher().encrypt(token)
        now = datetime.now(UTC)
        user = self._session.scalar(select(User).where(User.github_id == github_id))
        if user is None:
            user = User(
                github_id=github_id,
                login=login,
                name=name,
                avatar_url=avatar_url,
                github_token_encrypted=encrypted,
                last_login_at=now,
            )
            self._session.add(user)
        else:
            user.login = login
            user.name = name
            user.avatar_url = avatar_url
            user.github_token_encrypted = encrypted
            user.last_login_at = now
        self._commit()
        return user

    def get_user(self, user_id: str) -> User | None:
        return self._session.get(User, user_id)

    def get_token(self, user_id: str) -> str:
        """The user's GitHub token, decrypted. Raises ``AuthError`` if it cannot be used."""
        user = self.get_user(user_id)
        if user is None:
            raise AuthError("The account that owns this run no longer exists. Sign in again.")
        return self._need_cipher().decrypt(user.github_token_encrypted)

    # -- sessions -----------------------------------------------------------------------------

    def create_session(self, user_id: str, lifetime: timedelta) -> str:
        """Start a session and return the secret to put in the cookie.

        Only its hash is stored. A new value is made on every sign-in, so a value an attacker
        planted in a victim's browser beforehand is never the one that ends up signed in.
        """
        raw = new_secret()
        now = datetime.now(UTC)
        self._session.add(
            AuthSession(
                id=hash_secret(raw), user_id=user_id, created_at=now, expires_at=now + lifetime
            )
        )
        self._commit()
        return raw

    def get_session_user(self, raw: str, now: datetime | None = None) -> User | None:
        """The user of a live session, or ``None`` (unknown, expired or malformed value)."""
        if not raw or len(raw) > 256:
            return None
        current = now or datetime.now(UTC)
        found = self._session.scalar(select(AuthSession).where(AuthSession.id == hash_secret(raw)))
        if found is None:
            return None
        if _as_utc(found.expires_at) <= current:
            self._session.delete(found)  # an expired session is dead: remove it
            self._commit()
            return None
        return self._session.get(User, found.user_id)

    def delete_session(self, raw: str) -> None:
        if not raw or len(raw) > 256:
            return
        self._session.execute(delete(AuthSession).where(AuthSession.id == hash_secret(raw)))
        self._commit()

    def delete_expired_sessions(self, now: datetime | None = None) -> int:
        """Remove every expired session; returns how many were removed."""
        current = now or datetime.now(UTC)
        result = self._session.execute(delete(AuthSession).where(AuthSession.expires_at <= current))
        self._commit()
        return int(getattr(result, "rowcount", 0) or 0)


def _as_utc(moment: datetime) -> datetime:
    """SQLite hands datetimes back without a zone; they were stored as UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
