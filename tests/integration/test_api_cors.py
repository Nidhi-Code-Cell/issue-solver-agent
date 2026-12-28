"""CORS: which browser origins may call the API (TASK-018)."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from api_support import make_settings
from issue_solver.core.config import Settings

ALLOWED = "http://localhost:5173"
OTHER = "https://evil.example.com"
PREFLIGHT = {
    "Origin": ALLOWED,
    "Access-Control-Request-Method": "POST",
    "Access-Control-Request-Headers": "content-type",
}


# --- the middleware --------------------------------------------------------------------------


def test_a_preflight_from_an_allowed_origin_is_accepted(make_api: Any) -> None:
    api = make_api()

    response = api.client.options("/api/v1/runs", headers=PREFLIGHT)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()


def test_a_preflight_from_another_origin_is_refused(make_api: Any) -> None:
    api = make_api()

    response = api.client.options("/api/v1/runs", headers={**PREFLIGHT, "Origin": OTHER})

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_a_real_request_from_an_allowed_origin_gets_the_allow_header(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/api/v1/runs", headers={"Origin": ALLOWED})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED


def test_a_real_request_from_another_origin_gets_no_allow_header(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/api/v1/runs", headers={"Origin": OTHER})

    assert "access-control-allow-origin" not in response.headers  # the browser will block it


def test_the_second_default_origin_works_too(make_api: Any) -> None:
    api = make_api()

    response = api.client.get("/health", headers={"Origin": "http://127.0.0.1:5173"})

    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


@pytest.mark.parametrize("method", ["DELETE", "PUT", "PATCH"])
def test_only_get_and_post_are_allowed_across_origins(make_api: Any, method: str) -> None:
    api = make_api()

    response = api.client.options(
        "/api/v1/runs", headers={**PREFLIGHT, "Access-Control-Request-Method": method}
    )

    assert response.status_code == 400


def test_other_request_headers_are_not_allowed(make_api: Any) -> None:
    api = make_api()

    response = api.client.options(
        "/api/v1/runs",
        headers={**PREFLIGHT, "Access-Control-Request-Headers": "authorization"},
    )

    assert response.status_code == 400


def test_the_web_app_may_send_cookies_but_only_from_a_named_origin(make_api: Any) -> None:
    """The UI cannot know the mode before it asks /auth/me, so it always sends credentials."""
    api = make_api()

    named = api.client.get("/api/v1/runs", headers={"Origin": ALLOWED})
    other = api.client.get("/api/v1/runs", headers={"Origin": "https://evil.example"})

    assert named.headers["access-control-allow-credentials"] == "true"
    assert named.headers["access-control-allow-origin"] == ALLOWED
    assert "access-control-allow-origin" not in other.headers  # no permission to read the answer


def test_an_origin_can_be_added_in_the_settings(make_api: Any, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, cors_allowed_origins="https://agent.example.org")
    api = make_api(settings=settings)

    allowed = api.client.get("/health", headers={"Origin": "https://agent.example.org"})
    default = api.client.get("/health", headers={"Origin": ALLOWED})

    assert allowed.headers["access-control-allow-origin"] == "https://agent.example.org"
    assert "access-control-allow-origin" not in default.headers  # replaced, not added to


def test_an_empty_setting_turns_cross_origin_access_off(make_api: Any, tmp_path: Path) -> None:
    api = make_api(settings=make_settings(tmp_path, cors_allowed_origins=""))

    response = api.client.get("/health", headers={"Origin": ALLOWED})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_the_api_still_answers_requests_without_an_origin(make_api: Any) -> None:
    api = make_api()

    assert api.client.get("/health").status_code == 200


# --- the setting -----------------------------------------------------------------------------


def _settings(value: str) -> Settings:
    return Settings(_env_file=None, cors_allowed_origins=value)  # type: ignore[call-arg]


def test_the_default_origins_are_the_vite_dev_server() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]


def test_origins_are_trimmed_and_duplicates_and_blanks_dropped() -> None:
    settings = _settings(
        " https://a.example.com , ,https://b.example.com:8443,https://a.example.com,"
    )
    assert settings.cors_origins == ["https://a.example.com", "https://b.example.com:8443"]


def test_a_blank_setting_means_no_origins() -> None:
    assert _settings("").cors_origins == []
    assert _settings("  ,  ").cors_origins == []


@pytest.mark.parametrize(
    "bad",
    [
        "*",
        "https://*.example.com",
        "example.com",
        "https://example.com/",
        "https://example.com/path",
        "ftp://example.com",
        "https://",
        "http://localhost:5173, *",
        "https://exa mple.com",
        "javascript:alert(1)",
    ],
)
def test_wildcards_paths_and_odd_values_are_refused(bad: str) -> None:
    with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
        _settings(bad)
