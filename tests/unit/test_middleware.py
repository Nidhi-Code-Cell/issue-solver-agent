"""The request size guard and the security headers (TASK-023), tested at the ASGI level.

Driving the middleware directly, with hand-made requests, lets each case be exact: a body of a
precise size, a header that lies, a body that arrives in pieces, an answer already begun.
"""

import json
from typing import Any

import pytest
from starlette.types import Message, Receive, Scope, Send

from issue_solver.api.middleware import (
    API_CSP,
    DOCS_CSP,
    HSTS,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)

LIMIT = 100


def scope(headers: list[tuple[bytes, bytes]] | None = None, path: str = "/x") -> Scope:
    return {"type": "http", "method": "POST", "path": path, "headers": headers or []}


def body_messages(*chunks: bytes) -> list[Message]:
    return [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ] or [{"type": "http.request", "body": b"", "more_body": False}]


class Wire:
    """Plays the client (feeding body chunks) and records what the server sends back."""

    def __init__(self, *chunks: bytes) -> None:
        self.incoming = body_messages(*chunks)
        self.sent: list[Message] = []

    async def receive(self) -> Message:
        return self.incoming.pop(0) if self.incoming else {"type": "http.disconnect"}

    async def send(self, message: Message) -> None:
        self.sent.append(message)

    @property
    def status(self) -> int | None:
        for message in self.sent:
            if message["type"] == "http.response.start":
                return int(message["status"])
        return None

    @property
    def headers(self) -> dict[str, str]:
        for message in self.sent:
            if message["type"] == "http.response.start":
                return {k.decode().lower(): v.decode() for k, v in message["headers"]}
        return {}

    @property
    def body(self) -> bytes:
        return b"".join(m.get("body", b"") for m in self.sent if m["type"] == "http.response.body")

    def json(self) -> dict[str, Any]:
        return dict(json.loads(self.body))


async def reading_app(scope_: Scope, receive: Receive, send: Send) -> None:
    """An application that reads the whole body, then answers 200 with how much it read."""
    size = 0
    while True:
        message = await receive()
        size += len(message.get("body", b""))
        if not message.get("more_body", False):
            break
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": str(size).encode()})


def guarded() -> RequestSizeLimitMiddleware:
    return RequestSizeLimitMiddleware(reading_app, max_bytes=LIMIT)


def length(value: str | int) -> list[tuple[bytes, bytes]]:
    return [(b"content-length", str(value).encode())]


class TestRequestSize:
    async def test_a_small_body_goes_through(self) -> None:
        wire = Wire(b"x" * 10)
        await guarded()(scope(length(10)), wire.receive, wire.send)
        assert wire.status == 200
        assert wire.body == b"10"

    async def test_a_body_of_exactly_the_limit_goes_through(self) -> None:
        wire = Wire(b"x" * LIMIT)
        await guarded()(scope(length(LIMIT)), wire.receive, wire.send)
        assert wire.status == 200
        assert wire.body == str(LIMIT).encode()

    async def test_one_byte_over_the_limit_is_refused(self) -> None:
        wire = Wire(b"x" * (LIMIT + 1))
        await guarded()(scope(length(LIMIT + 1)), wire.receive, wire.send)
        assert wire.status == 413

    async def test_a_declared_size_over_the_limit_is_refused_without_reading_anything(self) -> None:
        wire = Wire(b"x" * 10)
        await guarded()(scope(length(10**9)), wire.receive, wire.send)
        assert wire.status == 413
        assert len(wire.incoming) == 1  # the body was never touched

    async def test_the_refusal_says_what_the_limit_is(self) -> None:
        wire = Wire()
        await guarded()(scope(length(LIMIT + 1)), wire.receive, wire.send)
        assert wire.json() == {"detail": f"The request is too large. The limit is {LIMIT} bytes."}
        assert wire.headers["content-type"] == "application/json"

    async def test_a_body_sent_in_pieces_with_no_declared_size_is_cut_off_at_the_limit(
        self,
    ) -> None:
        pieces = [b"x" * 40, b"x" * 40, b"x" * 40]  # 120 bytes in all, and no Content-Length
        wire = Wire(*pieces)
        await guarded()(scope(), wire.receive, wire.send)
        assert wire.status == 413

    async def test_a_body_in_pieces_that_stays_within_the_limit_goes_through(self) -> None:
        wire = Wire(b"x" * 40, b"x" * 40, b"x" * 20)
        await guarded()(scope(), wire.receive, wire.send)
        assert wire.status == 200
        assert wire.body == b"100"

    async def test_a_header_that_understates_the_size_does_not_help(self) -> None:
        wire = Wire(b"x" * 500)
        await guarded()(scope(length(5)), wire.receive, wire.send)
        assert wire.status == 413

    async def test_an_endless_stream_is_stopped_early(self) -> None:
        chunks = [b"x" * 60 for _ in range(1_000)]
        wire = Wire(*chunks)
        await guarded()(scope(), wire.receive, wire.send)
        assert wire.status == 413
        assert len(wire.incoming) > 990  # it did not read the whole stream

    @pytest.mark.parametrize("bad", ["abc", "-1", "1.5", "", "0x10"])
    async def test_a_content_length_that_is_not_a_number_is_a_bad_request(self, bad: str) -> None:
        wire = Wire()
        await guarded()(scope(length(bad)), wire.receive, wire.send)
        assert wire.status == 400

    async def test_a_request_with_no_body_goes_through(self) -> None:
        wire = Wire()
        await guarded()(scope(), wire.receive, wire.send)
        assert wire.status == 200

    async def test_a_framework_that_turns_the_failure_into_its_own_error_is_overruled(self) -> None:
        """FastAPI catches what goes wrong while reading a body and answers 400 itself."""

        async def catching_app(scope_: Scope, receive: Receive, send: Send) -> None:
            try:
                while (await receive()).get("more_body", False):
                    pass
            except Exception:
                await send({"type": "http.response.start", "status": 400, "headers": []})
                await send({"type": "http.response.body", "body": b'{"detail":"parse error"}'})
                return
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        wire = Wire(*([b"x" * 60] * 5))
        await RequestSizeLimitMiddleware(catching_app, max_bytes=LIMIT)(
            scope(), wire.receive, wire.send
        )

        assert wire.status == 413
        assert wire.json() == {"detail": f"The request is too large. The limit is {LIMIT} bytes."}
        assert b"parse error" not in wire.body
        assert [m["type"] for m in wire.sent] == ["http.response.start", "http.response.body"]

    async def test_an_answer_that_was_already_under_way_is_not_cut_in_half(self) -> None:
        async def streaming_app(scope_: Scope, receive: Receive, send: Send) -> None:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await receive()
            await receive()
            await receive()
            await send({"type": "http.response.body", "body": b"late"})

        wire = Wire(*([b"x" * 60] * 5))
        await RequestSizeLimitMiddleware(streaming_app, max_bytes=LIMIT)(
            scope(), wire.receive, wire.send
        )

        assert wire.status == 200  # it had begun; a second status line must never be sent
        assert [m["type"] for m in wire.sent].count("http.response.start") == 1

    async def test_it_leaves_other_kinds_of_connection_alone(self) -> None:
        seen: list[str] = []

        async def app(scope_: Scope, receive: Receive, send: Send) -> None:
            seen.append(scope_["type"])

        wire = Wire()
        await RequestSizeLimitMiddleware(app, max_bytes=1)(
            {"type": "lifespan"}, wire.receive, wire.send
        )
        assert seen == ["lifespan"]

    async def test_the_refusal_closes_the_connection(self) -> None:
        wire = Wire()
        await guarded()(scope(length(LIMIT + 1)), wire.receive, wire.send)
        assert wire.headers["connection"] == "close"


async def answering_app(headers: list[tuple[bytes, bytes]]) -> Any:
    async def app(scope_: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": list(headers)})
        await send({"type": "http.response.body", "body": b"{}"})

    return app


async def run(app: Any, path: str = "/api/v1/runs", **options: Any) -> dict[str, str]:
    wire = Wire()
    await SecurityHeadersMiddleware(app, **options)(scope(path=path), wire.receive, wire.send)
    return wire.headers


class TestSecurityHeaders:
    async def test_every_response_gets_the_protective_headers(self) -> None:
        headers = await run(await answering_app([]))
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "no-referrer"
        assert headers["cross-origin-opener-policy"] == "same-origin"
        assert "camera=()" in headers["permissions-policy"]
        assert headers["content-security-policy"] == API_CSP
        assert headers["cache-control"] == "no-store"

    async def test_the_api_policy_allows_nothing_to_load_and_no_framing(self) -> None:
        assert "default-src 'none'" in API_CSP
        assert "frame-ancestors 'none'" in API_CSP

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
    async def test_the_documentation_pages_get_only_the_framing_rule(self, path: str) -> None:
        headers = await run(await answering_app([]), path=path)
        assert headers["content-security-policy"] == DOCS_CSP == "frame-ancestors 'none'"
        assert "cache-control" not in headers  # a page may be cached; run data must not
        assert headers["x-content-type-options"] == "nosniff"

    async def test_a_lookalike_path_is_not_treated_as_documentation(self) -> None:
        headers = await run(await answering_app([]), path="/docs/../api/v1/runs")
        assert headers["content-security-policy"] == API_CSP
        headers = await run(await answering_app([]), path="/docsx")
        assert headers["content-security-policy"] == API_CSP

    async def test_a_header_the_application_set_is_left_alone(self) -> None:
        app = await answering_app(
            [(b"cache-control", b"max-age=5"), (b"x-frame-options", b"SAMEORIGIN")]
        )
        headers = await run(app)
        assert headers["cache-control"] == "max-age=5"
        assert headers["x-frame-options"] == "SAMEORIGIN"

    async def test_the_application_headers_are_all_kept(self) -> None:
        app = await answering_app([(b"content-type", b"application/json"), (b"x-mine", b"1")])
        headers = await run(app)
        assert headers["content-type"] == "application/json"
        assert headers["x-mine"] == "1"

    async def test_hsts_is_sent_only_when_asked_for(self) -> None:
        assert "strict-transport-security" not in await run(await answering_app([]))
        headers = await run(await answering_app([]), hsts=True)
        assert headers["strict-transport-security"] == HSTS == "max-age=31536000"

    async def test_hsts_does_not_cover_subdomains(self) -> None:
        """includeSubDomains would bind every other service on the domain to https too."""
        assert "includeSubDomains" not in HSTS

    async def test_the_body_is_passed_through_untouched(self) -> None:
        wire = Wire()
        app = await answering_app([])
        await SecurityHeadersMiddleware(app)(scope(), wire.receive, wire.send)
        assert wire.body == b"{}"
        assert wire.status == 200
