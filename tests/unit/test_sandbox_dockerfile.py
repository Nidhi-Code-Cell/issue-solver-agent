"""Static checks of docker/sandbox/Dockerfile against SECURITY.md (no Docker daemon needed)."""

import re
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).resolve().parents[2] / "docker" / "sandbox" / "Dockerfile"


def _instructions() -> list[tuple[str, str]]:
    """Return (INSTRUCTION, arguments) pairs with comments removed and continuations joined."""
    text = DOCKERFILE.read_text(encoding="utf-8").replace("\r\n", "\n")
    text = re.sub(r"\\\n", " ", text)
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            keyword, _, rest = stripped.partition(" ")
            pairs.append((keyword.upper(), rest.strip()))
    return pairs


def _args(keyword: str) -> list[str]:
    return [args for kw, args in _instructions() if kw == keyword]


def test_dockerfile_exists() -> None:
    assert DOCKERFILE.is_file()


def test_base_image_is_python_312_slim() -> None:
    assert _args("FROM") == ["python:3.12-slim"]


def test_final_user_is_numeric_non_root_10001() -> None:
    users = _args("USER")

    assert users, "USER instruction is required"
    assert users[-1] == "10001:10001"


def test_user_is_set_after_all_installation_steps() -> None:
    instructions = _instructions()
    user_index = max(i for i, (kw, _) in enumerate(instructions) if kw == "USER")
    run_indexes = [i for i, (kw, _) in enumerate(instructions) if kw == "RUN"]

    assert all(i < user_index for i in run_indexes)


def test_sandboxuser_is_created_with_fixed_ids_and_no_login_shell() -> None:
    runs = " ".join(_args("RUN"))

    assert "groupadd" in runs
    assert "useradd" in runs
    assert "sandboxuser" in runs
    assert "${SANDBOX_UID}" in runs
    assert "/usr/sbin/nologin" in runs
    arg_defaults = " ".join(_args("ARG"))
    assert "SANDBOX_UID=10001" in arg_defaults
    assert "SANDBOX_GID=10001" in arg_defaults


def test_git_and_pytest_are_installed() -> None:
    runs = " ".join(_args("RUN"))

    assert "apt-get install" in runs
    assert re.search(r"\bgit\b", runs)
    assert "pip install" in runs
    assert "pytest" in runs


def test_apt_install_is_minimal_and_cleaned_up() -> None:
    runs = " ".join(_args("RUN"))

    assert "--no-install-recommends" in runs
    assert "rm -rf /var/lib/apt/lists/*" in runs
    assert "--no-cache-dir" in runs


def test_workspace_is_a_clean_directory_owned_by_the_sandbox_user() -> None:
    runs = " ".join(_args("RUN"))

    assert "mkdir /workspace" in runs
    assert 'chown "${SANDBOX_UID}:${SANDBOX_GID}" /workspace' in runs
    assert _args("WORKDIR") == ["/workspace"]


def test_nothing_is_copied_into_the_image() -> None:
    # No COPY/ADD means no host files, .env files or tokens can end up in the image layers.
    assert _args("COPY") == []
    assert _args("ADD") == []


def test_no_secrets_or_privilege_escalation_in_the_file() -> None:
    # Instructions only: comments may legitimately say "no secrets are copied".
    text = "\n".join(f"{kw} {args}" for kw, args in _instructions()).lower()

    for forbidden in (
        "token",
        "api_key",
        "password",
        "secret",
        "sudo",
        "chmod 777",
        "--privileged",
    ):
        assert forbidden not in text, forbidden
    assert "curl" not in text
    assert "wget" not in text


def test_bytecode_is_not_written_and_home_is_tmp() -> None:
    env = " ".join(_args("ENV"))

    assert "PYTHONDONTWRITEBYTECODE=1" in env
    assert "HOME=/tmp" in env


def test_default_command_runs_pytest_without_a_shell() -> None:
    (cmd,) = _args("CMD")

    assert cmd.startswith("[")  # exec form, so no shell interprets the arguments
    assert '"pytest"' in cmd


@pytest.mark.parametrize("keyword", ["EXPOSE", "VOLUME", "HEALTHCHECK", "ENTRYPOINT"])
def test_unneeded_instructions_are_absent(keyword: str) -> None:
    assert _args(keyword) == []
