"""The limits and switches added in TASK-023: their defaults, and what they refuse."""

from typing import Any

import pytest
from pydantic import ValidationError

from issue_solver.core.config import Settings


def make(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


class TestDefaults:
    def test_defaults_are_set_for_a_small_shared_server(self) -> None:
        settings = make()
        assert settings.rate_limit_reads_per_minute == 300
        assert settings.rate_limit_writes_per_minute == 20
        assert settings.rate_limit_auth_per_minute == 30
        assert settings.max_active_runs_per_user == 2
        assert settings.max_runs_per_user_per_day == 20
        assert settings.max_active_runs_total == 4
        assert settings.max_request_bytes == 65_536
        assert settings.api_docs_enabled is True
        assert settings.sandbox_runtime is None

    def test_the_install_phase_is_off_unless_somebody_turns_it_on(self) -> None:
        assert make().sandbox_setup_enabled is False


class TestNumbers:
    @pytest.mark.parametrize(
        "name",
        [
            "rate_limit_reads_per_minute",
            "rate_limit_writes_per_minute",
            "rate_limit_auth_per_minute",
            "max_active_runs_per_user",
            "max_runs_per_user_per_day",
            "max_active_runs_total",
        ],
    )
    def test_zero_switches_a_limit_off_and_negative_numbers_are_refused(self, name: str) -> None:
        assert getattr(make(**{name: 0}), name) == 0
        with pytest.raises(ValidationError):
            make(**{name: -1})

    @pytest.mark.parametrize("size", [0, -1, 10_000_001])
    def test_the_body_limit_must_be_a_sensible_size(self, size: int) -> None:
        with pytest.raises(ValidationError):
            make(max_request_bytes=size)

    def test_the_largest_allowed_body_limit_is_accepted(self) -> None:
        assert make(max_request_bytes=10_000_000).max_request_bytes == 10_000_000


class TestRuntime:
    @pytest.mark.parametrize(
        "name", ["runsc", "kata", "runc", "kata-qemu", "io.containerd.runsc.v1"]
    )
    def test_a_runtime_name_is_accepted(self, name: str) -> None:
        assert make(sandbox_runtime=name).sandbox_runtime == name

    @pytest.mark.parametrize("blank", ["", "  "])
    def test_blank_means_docker_default(self, blank: str) -> None:
        assert make(sandbox_runtime=blank).sandbox_runtime is None

    @pytest.mark.parametrize("bad", ["run sc", "-runsc", "runsc;rm", "../x", "a" * 65, "ru/nsc"])
    def test_anything_else_is_refused(self, bad: str) -> None:
        with pytest.raises(ValidationError, match="SANDBOX_RUNTIME"):
            make(sandbox_runtime=bad)
