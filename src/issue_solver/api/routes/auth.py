"""Sign in with GitHub, sign out, and ask who is signed in."""

import logging
import re
from datetime import timedelta
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from issue_solver.api.auth import (
    STATE_COOKIE,
    STATE_COOKIE_PATH,
    STATE_MAX_AGE_SECONDS,
    csrf_guard,
    session_cookie_name,
)
from issue_solver.api.dependencies import AuditDep, AuthRepositoryDep, SettingsDep
from issue_solver.api.limits import enforce_auth_rate_limit
from issue_solver.api.schemas import MeResponse, MeUser, SignOutResponse
from issue_solver.core.config import Settings
from issue_solver.core.crypto import new_secret, same_secret
from issue_solver.core.exceptions import AuthError
from issue_solver.db.audit_repository import AuditAction
from issue_solver.github.oauth import GitHubOAuth

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(csrf_guard)])

# What a ``code`` or ``state`` value may look like. Anything else is refused before it is used.
_PLAIN_VALUE = re.compile(r"[A-Za-z0-9._~\-]{1,256}")
NO_STORE = {"Cache-Control": "no-store"}


def _require_github_mode(settings: Settings) -> None:
    if settings.auth_mode != "github":
        raise HTTPException(status_code=404, detail="Sign-in is not enabled on this server")


def _oauth(request: Request, settings: Settings) -> GitHubOAuth:
    """The GitHub client. Tests replace ``app.state.github_oauth`` to avoid the network."""
    existing: GitHubOAuth | None = getattr(request.app.state, "github_oauth", None)
    return existing or GitHubOAuth(settings)


def _back_to_app(settings: Settings, error: str | None = None) -> RedirectResponse:
    """Send the browser to the web app. The only redirect target there is, and it is configured.

    ``error`` is one of our own short codes, never text that came from GitHub or the caller.
    """
    parts = urlsplit(settings.web_app_url)
    query = parse_qsl(parts.query)
    if error:
        query.append(("login_error", error))
    target = urlunsplit(parts._replace(query=urlencode(query)))
    response = RedirectResponse(target, status_code=302, headers=NO_STORE)
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response


@router.get("/login", include_in_schema=True, dependencies=[Depends(enforce_auth_rate_limit)])
def login(request: Request, settings: SettingsDep) -> Response:
    """Start signing in: remember a random ``state`` and send the browser to GitHub."""
    _require_github_mode(settings)
    state = new_secret()
    response = RedirectResponse(
        _oauth(request, settings).authorize_url(state), status_code=302, headers=NO_STORE
    )
    # Lax (not Strict) so the cookie comes back when GitHub redirects the browser here again.
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_MAX_AGE_SECONDS,
        path=STATE_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    return response


@router.get("/callback", dependencies=[Depends(enforce_auth_rate_limit)])
def callback(
    request: Request,
    settings: SettingsDep,
    auth: AuthRepositoryDep,
    audit: AuditDep,
    code: Annotated[str | None, Query(max_length=300)] = None,
    state: Annotated[str | None, Query(max_length=300)] = None,
    error: Annotated[str | None, Query(max_length=100)] = None,
) -> Response:
    """Finish signing in: check ``state``, trade the code for a token, start a session."""
    _require_github_mode(settings)
    expected = request.cookies.get(STATE_COOKIE)

    # The user turned GitHub's request down (or GitHub reported a problem).
    if error:
        return _back_to_app(
            settings, "access_denied" if error == "access_denied" else "github_error"
        )

    # ``state`` proves this browser started the sign-in. Without it an attacker could sign a
    # victim into the attacker's account. A missing or different value ends the attempt here.
    if not expected or not state or not same_secret(expected, state):
        logger.warning("Sign-in refused: the state value did not match")
        return _back_to_app(settings, "invalid_state")
    if not code or _PLAIN_VALUE.fullmatch(code) is None:
        return _back_to_app(settings, "github_error")

    try:
        oauth = _oauth(request, settings)
        token = oauth.exchange_code(code)
        identity = oauth.fetch_identity(token)
        if not settings.allowlist.allows(identity.login, identity.github_id):
            # Nothing is stored: no user row, no token, no session. The token GitHub just issued
            # is dropped here. (The person can remove the app from their GitHub settings.)
            logger.warning("Sign-in refused: %s is not on the allowlist", identity.login)
            audit.record(
                AuditAction.SIGN_IN_REFUSED,
                actor_login=identity.login,
                detail=f"github_id={identity.github_id}; not on the allowlist",
            )
            return _back_to_app(settings, "not_allowed")
        user = auth.upsert_user(
            github_id=identity.github_id,
            login=identity.login,
            name=identity.name,
            avatar_url=identity.avatar_url,
            token=token,
        )
        auth.delete_expired_sessions()
        session_id = auth.create_session(user.id, timedelta(hours=settings.session_ttl_hours))
    except AuthError as exc:
        logger.warning("Sign-in failed: %s", exc)
        return _back_to_app(settings, "github_error")

    response = _back_to_app(settings)
    response.set_cookie(
        session_cookie_name(settings),
        session_id,
        max_age=settings.session_ttl_hours * 3600,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    logger.info("User %s signed in", identity.login)
    audit.record(AuditAction.SIGNED_IN, actor_login=user.login, actor_user_id=user.id)
    return response


@router.get("/me", response_model=MeResponse)
def me(
    request: Request, response: Response, settings: SettingsDep, auth: AuthRepositoryDep
) -> MeResponse:
    """Who is signed in. Answers ``200`` either way so a page can ask without causing an error."""
    response.headers.update(NO_STORE)
    if settings.auth_mode == "local":
        return MeResponse(mode="local", authenticated=True, user=None)
    user = auth.get_session_user(request.cookies.get(session_cookie_name(settings), ""))
    if user is None or not settings.allowlist.allows(user.login, user.github_id):
        return MeResponse(mode="github", authenticated=False, user=None)
    return MeResponse(
        mode="github",
        authenticated=True,
        user=MeUser(login=user.login, name=user.name, avatar_url=user.avatar_url),
    )


@router.post("/logout", response_model=SignOutResponse)
def logout(
    request: Request,
    response: Response,
    settings: SettingsDep,
    auth: AuthRepositoryDep,
    audit: AuditDep,
) -> SignOutResponse:
    """End this browser's session on the server, then clear the cookie. Safe to repeat."""
    _require_github_mode(settings)
    name = session_cookie_name(settings)
    raw = request.cookies.get(name, "")
    user = auth.get_session_user(raw)  # who is leaving, before the session is deleted
    auth.delete_session(raw)
    if user is not None:
        audit.record(AuditAction.SIGNED_OUT, actor_login=user.login, actor_user_id=user.id)
    response.delete_cookie(
        name, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )
    response.headers.update(NO_STORE)
    return SignOutResponse(signed_out=True)
