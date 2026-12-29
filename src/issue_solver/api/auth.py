"""Who is calling, and whether the request may change data.

Two modes (``Settings.auth_mode``):

* ``local``: single user, no sign-in. Everyone is the same anonymous operator.
* ``github``: a request is only served for a signed-in user, identified by a session cookie.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request

from issue_solver.api.dependencies import AuthRepositoryDep, SettingsDep
from issue_solver.core.config import Settings

SESSION_COOKIE = "issue_solver_session"
STATE_COOKIE = "issue_solver_oauth_state"
STATE_COOKIE_PATH = "/auth"
STATE_MAX_AGE_SECONDS = 600
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def session_cookie_name(settings: Settings) -> str:
    """Over https the cookie gets the ``__Host-`` prefix: the browser then refuses it unless it is
    Secure, has Path=/ and no Domain, so a sibling subdomain cannot plant or overwrite it."""
    return f"__Host-{SESSION_COOKIE}" if settings.cookie_secure else SESSION_COOKIE


@dataclass(frozen=True)
class Principal:
    """The caller. ``user_id`` is ``None`` only in local mode, where nothing is scoped to a user."""

    user_id: str | None
    login: str
    mode: Literal["local", "github"]


def get_principal(request: Request, settings: SettingsDep, auth: AuthRepositoryDep) -> Principal:
    """The signed-in user, or ``401``. In local mode, the anonymous operator."""
    if settings.auth_mode == "local":
        return Principal(user_id=None, login="local", mode="local")
    user = auth.get_session_user(request.cookies.get(session_cookie_name(settings), ""))
    # A user taken off the allowlist loses access now, not when their session runs out.
    if user is None or not settings.allowlist.allows(user.login, user.github_id):
        raise HTTPException(status_code=401, detail="Not signed in")
    return Principal(user_id=user.id, login=user.login, mode="github")


def csrf_guard(request: Request, settings: SettingsDep) -> None:
    """Refuse a state-changing request that did not come from a page we trust.

    A browser attaches the session cookie to any request to this site, including ones started by
    another site's page (cross-site request forgery). The ``Origin`` header names the page that
    started the request and cannot be forged by that page, so it must be one of ours. A request
    with no ``Origin`` is refused too: browsers always send one on POST.
    """
    if settings.auth_mode != "github" or request.method not in UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None or origin not in settings.trusted_origins:
        raise HTTPException(status_code=403, detail="This request did not come from the web app.")


PrincipalDep = Annotated[Principal, Depends(get_principal)]
