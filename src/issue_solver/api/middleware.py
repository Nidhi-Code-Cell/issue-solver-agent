"""Two guards that act on every request before the application sees it (TASK-023).

They are written as plain ASGI middleware, not as FastAPI dependencies, because they must also act
on requests that never reach a route (an unknown address, a body nobody asked for) and on the
responses of errors raised anywhere below them.
"""

import json
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# What the interactive documentation loads: scripts and styles from a CDN, and inline snippets.
# A strict policy would break it, so these pages get only the framing rule.
DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})

PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
# This API only ever answers with JSON or a redirect, so nothing it sends needs to load anything.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
DOCS_CSP = "frame-ancestors 'none'"
HSTS = "max-age=31536000"


class _BodyTooLargeError(Exception):
    """Raised inside the receive channel when the body grows past the limit."""


def _json_response(status: int, body: dict[str, Any]) -> tuple[Message, Message]:
    raw = json.dumps(body).encode()
    start: Message = {
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(raw)).encode()),
            (b"connection", b"close"),
        ],
    }
    return start, {"type": "http.response.body", "body": raw}


class RequestSizeLimitMiddleware:
    """Refuse a request body larger than ``max_bytes`` with ``413``, before reading all of it.

    Two ways to be too large, and both are caught. A ``Content-Length`` above the limit is refused
    without reading anything. A body that has no ``Content-Length`` (chunked), or one that claims
    less than it sends, is counted as it arrives and cut off at the limit.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = self._declared_length(scope)
        if declared is not None and declared < 0:
            await self._respond(send, 400, "The Content-Length header is not valid.")
            return
        if declared is not None and declared > self.max_bytes:
            await self._respond(send, 413, self._too_large())
            return

        received = 0
        started = False
        too_large = False
        replaced = False

        async def counted_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    too_large = True
                    raise _BodyTooLargeError
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started, replaced
            if replaced:
                return  # the real answer has been replaced; ignore the rest of the old one
            if too_large and not started and message["type"] == "http.response.start":
                # Frameworks catch whatever is raised while reading a body and answer with their
                # own error (FastAPI says 400). Whatever it was, the truthful answer is 413.
                replaced = True
                started = True
                await self._respond(send, 413, self._too_large())
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except _BodyTooLargeError:
            if not started:
                await self._respond(send, 413, self._too_large())
            # If the answer had already begun it cannot be replaced; the connection just ends.

    def _too_large(self) -> str:
        return f"The request is too large. The limit is {self.max_bytes} bytes."

    @staticmethod
    def _declared_length(scope: Scope) -> int | None:
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    return int(value)
                except ValueError:
                    return -1
        return None

    @staticmethod
    async def _respond(send: Send, status: int, detail: str) -> None:
        start, body = _json_response(status, {"detail": detail})
        await send(start)
        await send(body)


class SecurityHeadersMiddleware:
    """Add the standard protective headers to every response.

    A header the application already set is left as it is. ``Strict-Transport-Security`` is sent
    only when the server is reached over https (browsers ignore it on plain http, and sending it
    there would be a promise nobody can keep).
    """

    def __init__(
        self, app: ASGIApp, *, hsts: bool = False, docs_paths: frozenset[str] = DOCS_PATHS
    ):
        self.app = app
        self.hsts = hsts
        self.docs_paths = docs_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_docs = scope["path"] in self.docs_paths

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(raw=message["headers"])
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
                headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
                headers.setdefault("Content-Security-Policy", DOCS_CSP if is_docs else API_CSP)
                if not is_docs:
                    # Run data (diffs, test output, the audit log) must not linger in a cache.
                    headers.setdefault("Cache-Control", "no-store")
                if self.hsts:
                    headers.setdefault("Strict-Transport-Security", HSTS)
            await send(message)

        await self.app(scope, receive, send_with_headers)
