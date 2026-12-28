"""Rate limits and run quotas (TASK-023).

Both exist to keep one person from using up a shared server. They apply only with sign-in
(``AUTH_MODE=github``): without it there is a single trusted operator and nothing to share.

The counters live in this process's memory. That fits how the project runs (one API process: runs
execute on its own threads), and it means they start again from zero when the server restarts and
are not shared between several API processes. Heavier protection against a flood of anonymous
traffic belongs in the reverse proxy in front of the server (see DEPLOYMENT.md).
"""

import logging
import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from issue_solver.api.auth import Principal, PrincipalDep
from issue_solver.api.dependencies import SettingsDep
from issue_solver.core.config import Settings
from issue_solver.db.models import RunStatus
from issue_solver.db.repository import RunRepository

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0
DAY = timedelta(days=1)
# Runs that are using the server's compute: queued for a worker, or being worked on. A run waiting
# for a person's decision is not one of them.
ACTIVE_STATUSES = (RunStatus.QUEUED, RunStatus.RUNNING)
MAX_TRACKED_KEYS = 10_000
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SlidingWindowLimiter:
    """At most ``limit`` hits per key in any ``window`` seconds. ``limit=0`` means unlimited.

    A sliding window (rather than a counter that resets every minute) cannot be used to send twice
    the limit by straddling a reset. Each key remembers only the times of its recent hits, and the
    number of keys is capped, so memory stays bounded even if somebody invents new keys at will.
    """

    def __init__(
        self,
        limit: int,
        window: float = WINDOW_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._max_keys = max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._limit > 0

    def hit(self, key: str) -> int | None:
        """Count one use for ``key``. ``None`` if it is allowed, else whole seconds to wait."""
        if not self.enabled:
            return None
        with self._lock:
            now = self._clock()
            recent = self._hits.get(key)
            if recent is None:
                recent = self._hits[key] = deque()
            self._hits.move_to_end(key)  # most recently used goes last; the oldest go first
            while recent and recent[0] <= now - self._window:
                recent.popleft()
            if len(recent) >= self._limit:
                return max(1, math.ceil(recent[0] + self._window - now))
            recent.append(now)
            self._forget_idle_keys(now)
            return None

    def _forget_idle_keys(self, now: float) -> None:
        """Keep the table small: drop keys with nothing recent, then the longest unused."""
        if len(self._hits) <= self._max_keys:
            return
        for key in [
            k for k, hits in self._hits.items() if not hits or hits[-1] <= now - self._window
        ]:
            del self._hits[key]
        while len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)

    def tracked_keys(self) -> int:
        with self._lock:
            return len(self._hits)


class Limits:
    """Everything a running app needs to enforce limits. One per app, kept on ``app.state``."""

    def __init__(self, settings: Settings, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.reads = SlidingWindowLimiter(settings.rate_limit_reads_per_minute, clock=clock)
        self.writes = SlidingWindowLimiter(settings.rate_limit_writes_per_minute, clock=clock)
        self.auth = SlidingWindowLimiter(settings.rate_limit_auth_per_minute, clock=clock)
        # Checking a quota and then creating the run must happen as one step, or two requests that
        # arrive together could both pass the check.
        self._admission = threading.Lock()

    @contextmanager
    def admission(self) -> Iterator[None]:
        with self._admission:
            yield


def get_limits(request: Request) -> Limits:
    limits: Limits = request.app.state.limits
    return limits


LimitsDep = Annotated[Limits, Depends(get_limits)]


def too_many(detail: str, retry_after: int | None) -> HTTPException:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return HTTPException(status_code=429, detail=detail, headers=headers)


def _seconds(seconds: int) -> str:
    return f"{seconds} second" if seconds == 1 else f"{seconds} seconds"


def enforce_rate_limit(request: Request, principal: PrincipalDep, limits: LimitsDep) -> None:
    """Router dependency: count this request against the signed-in user's reads or writes.

    It runs after sign-in is checked, so a request from nobody is refused as ``401`` first and
    never uses up anyone's allowance. Reads and writes are counted apart: polling can never use up
    the allowance for a decision, and a burst of writes cannot make the page stop refreshing.
    """
    if principal.user_id is None:  # local mode: one trusted operator, nothing to share
        return
    limiter = limits.reads if request.method in SAFE_METHODS else limits.writes
    wait = limiter.hit(principal.user_id)
    if wait is not None:
        logger.warning(
            "Rate limit reached by %s on %s %s", principal.login, request.method, request.url.path
        )
        raise too_many(f"Too many requests. Please wait {_seconds(wait)} and try again.", wait)


def enforce_auth_rate_limit(request: Request, settings: SettingsDep, limits: LimitsDep) -> None:
    """Route dependency for the sign-in routes, counted per client address.

    There is no user yet to count, so the address is all there is. Behind a reverse proxy every
    request seems to come from the proxy unless uvicorn is told to trust its forwarding header
    (``FORWARDED_ALLOW_IPS``); DEPLOYMENT.md explains, and why it must not be trusted blindly.
    """
    if settings.auth_mode != "github":
        return
    address = request.client.host if request.client else "unknown"
    wait = limits.auth.hit(address)
    if wait is not None:
        logger.warning("Sign-in rate limit reached by %s", address)
        raise too_many(f"Too many sign-in attempts. Please wait {_seconds(wait)}.", wait)


def check_run_quota(
    repository: RunRepository,
    settings: Settings,
    principal: Principal,
    *,
    now: datetime | None = None,
) -> None:
    """Refuse (``429``) a new run that would go over a quota. Call it inside ``Limits.admission``.

    Runs waiting for somebody's decision do not count as in progress: they are using no compute.
    """
    if principal.user_id is None:
        return
    current = now or datetime.now(UTC)

    per_user = settings.max_active_runs_per_user
    if per_user:
        active = repository.count_runs(owner_id=principal.user_id, statuses=ACTIVE_STATUSES)
        if active >= per_user:
            raise too_many(
                f"You already have {active} run{'s' if active != 1 else ''} in progress, "
                f"which is the limit ({per_user}). Wait for one to finish, or cancel one, "
                "then try again.",
                None,
            )

    per_day = settings.max_runs_per_user_per_day
    if per_day:
        since = current - DAY
        started = repository.count_runs(owner_id=principal.user_id, since=since)
        if started >= per_day:
            oldest = repository.oldest_run_time(owner_id=principal.user_id, since=since)
            wait = _seconds_until(oldest + DAY, current) if oldest else None
            raise too_many(
                f"You have started {started} runs in the last 24 hours, which is the limit "
                f"({per_day}). Try again later.",
                wait,
            )

    overall = settings.max_active_runs_total
    if overall:
        busy = repository.count_runs(statuses=ACTIVE_STATUSES)
        if busy >= overall:
            raise too_many(
                f"The server is busy: {busy} runs are already in progress, which is its limit. "
                "Try again in a few minutes.",
                60,
            )


def _seconds_until(moment: datetime, now: datetime) -> int:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return max(1, math.ceil((aware - now).total_seconds()))


__all__ = [
    "ACTIVE_STATUSES",
    "Limits",
    "LimitsDep",
    "SlidingWindowLimiter",
    "check_run_quota",
    "enforce_auth_rate_limit",
    "enforce_rate_limit",
    "get_limits",
    "too_many",
]
