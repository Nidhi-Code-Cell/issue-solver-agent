"""Static rules for the container files (TASK-022). No Docker daemon is needed.

These pin the properties that keep a deployment safe: nothing secret in an image, nothing
published beyond this machine, no extra privileges. A later edit that breaks one fails here.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from issue_solver.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
API_DOCKERFILE = ROOT / "docker" / "api" / "Dockerfile"
WEB_DOCKERFILE = ROOT / "docker" / "web" / "Dockerfile"
ENTRYPOINT = ROOT / "docker" / "api" / "entrypoint.sh"
NGINX = ROOT / "docker" / "web" / "nginx.conf"
COMPOSE = ROOT / "docker-compose.yml"
DOCKERIGNORE = ROOT / ".dockerignore"
ENV_EXAMPLE = ROOT / ".env.example"

SECRET_WORDS = ("token", "api_key", "password", "secret", "private_key")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _instructions(path: Path) -> list[tuple[str, str]]:
    """(INSTRUCTION, arguments) pairs, comments removed and continuation lines joined."""
    text = re.sub(r"\\\n", " ", _read(path))
    pairs: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            keyword, _, rest = stripped.partition(" ")
            pairs.append((keyword.upper(), rest.strip()))
    return pairs


def _args(path: Path, keyword: str) -> list[str]:
    return [args for kw, args in _instructions(path) if kw == keyword]


def _compose() -> dict[str, Any]:
    loaded = yaml.safe_load(_read(COMPOSE))
    assert isinstance(loaded, dict)
    return loaded


def _service(name: str) -> dict[str, Any]:
    service = _compose()["services"][name]
    assert isinstance(service, dict)
    return service


# --- the API image --------------------------------------------------------------------------


class TestApiDockerfile:
    def test_it_builds_on_python_312_slim(self) -> None:
        assert _args(API_DOCKERFILE, "FROM") == ["python:3.12-slim"]

    def test_the_process_runs_as_a_numeric_non_root_user(self) -> None:
        users = _args(API_DOCKERFILE, "USER")
        assert users
        uid = users[-1].split(":")[0]
        assert uid.isdigit()
        assert int(uid) != 0

    def test_nothing_is_installed_after_dropping_privileges(self) -> None:
        instructions = _instructions(API_DOCKERFILE)
        user_index = max(i for i, (kw, _) in enumerate(instructions) if kw == "USER")
        assert all(
            i < user_index for i, (kw, _) in enumerate(instructions) if kw in {"RUN", "COPY"}
        )

    def test_git_and_the_postgres_library_are_installed_without_extras(self) -> None:
        runs = " ".join(_args(API_DOCKERFILE, "RUN"))
        assert re.search(r"\bgit\b", runs)
        assert "libpq5" in runs
        assert "--no-install-recommends" in runs
        assert "rm -rf /var/lib/apt/lists/*" in runs

    def test_it_copies_named_files_never_the_whole_build_context(self) -> None:
        for source in (args.split()[0] for args in _args(API_DOCKERFILE, "COPY")):
            assert source not in {".", "./", "*"}
            assert ".env" not in source

    def test_no_secret_can_be_baked_in(self) -> None:
        text = "\n".join(f"{kw} {args}" for kw, args in _instructions(API_DOCKERFILE)).lower()
        for word in SECRET_WORDS:
            assert word not in text, word
        assert "ARG" not in {kw for kw, _ in _instructions(API_DOCKERFILE)}

    def test_it_starts_through_the_entrypoint_in_exec_form(self) -> None:
        (entrypoint,) = _args(API_DOCKERFILE, "ENTRYPOINT")
        assert entrypoint.startswith("[")
        assert "entrypoint.sh" in entrypoint

    def test_it_has_a_health_check(self) -> None:
        assert _args(API_DOCKERFILE, "HEALTHCHECK")

    def test_line_endings_of_the_script_cannot_break_it_in_a_linux_container(self) -> None:
        assert b"\r\n" not in ENTRYPOINT.read_bytes()
        assert "sed -i 's/\\r$//'" in " ".join(_args(API_DOCKERFILE, "RUN"))


class TestEntrypoint:
    def test_it_stops_at_the_first_failure(self) -> None:
        assert re.search(r"^set -[a-z]*e", _read(ENTRYPOINT), re.MULTILINE)

    def test_the_schema_is_brought_up_to_date_before_the_api_starts(self) -> None:
        lines = [line.strip() for line in _read(ENTRYPOINT).splitlines()]
        migrate = lines.index("alembic upgrade head")
        serve = next(i for i, line in enumerate(lines) if line.startswith("exec uvicorn"))
        assert migrate < serve

    def test_it_replaces_the_shell_so_stop_signals_reach_the_api(self) -> None:
        assert "exec uvicorn issue_solver.api.main:app" in _read(ENTRYPOINT)

    def test_it_listens_on_all_interfaces_inside_the_container(self) -> None:
        # Safe because docker-compose.yml publishes the port on 127.0.0.1 only (tested below).
        assert "--host 0.0.0.0" in _read(ENTRYPOINT)


# --- the web image --------------------------------------------------------------------------


class TestWebDockerfile:
    def test_it_builds_with_node_and_serves_with_unprivileged_nginx(self) -> None:
        froms = _args(WEB_DOCKERFILE, "FROM")
        assert froms[0].startswith("node:24")
        assert "nginx-unprivileged" in froms[-1]

    def test_the_final_image_holds_only_the_built_files(self) -> None:
        final = _instructions(WEB_DOCKERFILE)[
            max(i for i, (kw, _) in enumerate(_instructions(WEB_DOCKERFILE)) if kw == "FROM") :
        ]
        copies = [args for kw, args in final if kw == "COPY"]
        assert any(args.startswith("--from=build /web/dist") for args in copies)
        assert not any("node_modules" in args or ".env" in args for args in copies)

    def test_dependencies_come_from_the_lock_file(self) -> None:
        assert "npm ci" in " ".join(_args(WEB_DOCKERFILE, "RUN"))

    def test_the_api_address_is_a_build_argument_that_defaults_to_localhost(self) -> None:
        (arg,) = _args(WEB_DOCKERFILE, "ARG")
        assert arg == "VITE_API_BASE_URL=http://localhost:8000"

    def test_it_never_switches_to_root(self) -> None:
        assert not any(
            args.split(":")[0] in {"root", "0"} for args in _args(WEB_DOCKERFILE, "USER")
        )

    def test_no_secret_can_be_baked_in(self) -> None:
        text = "\n".join(f"{kw} {args}" for kw, args in _instructions(WEB_DOCKERFILE)).lower()
        for word in ("token", "password", "secret", "api_key"):
            assert word not in text, word


class TestNginx:
    def test_every_other_address_falls_back_to_the_app(self) -> None:
        assert "try_files $uri /index.html;" in _read(NGINX)

    def test_it_listens_on_the_unprivileged_port(self) -> None:
        assert re.search(r"listen\s+8080;", _read(NGINX))

    def test_it_does_not_announce_its_version(self) -> None:
        assert "server_tokens off;" in _read(NGINX)

    def test_the_page_is_never_cached_but_hashed_assets_are(self) -> None:
        text = _read(NGINX)
        assert 'add_header Cache-Control "no-cache";' in text
        assert "immutable" in text

    def test_the_year_long_caching_header_is_never_sent_with_an_error(self) -> None:
        """With ``always`` a 404 for a missing asset would be cached for a year by the browser."""
        for line in _read(NGINX).splitlines():
            if "add_header Cache-Control" in line and not line.strip().startswith("#"):
                assert not line.rstrip().endswith("always;"), line


# --- what stays out of the images -----------------------------------------------------------


class TestDockerignore:
    @pytest.mark.parametrize(
        "entry", [".env", ".git", ".venv", "data", "workspaces", "web/node_modules"]
    )
    def test_it_keeps_out(self, entry: str) -> None:
        assert entry in _read(DOCKERIGNORE).splitlines()

    def test_it_lets_through_only_the_template_of_the_settings(self) -> None:
        lines = _read(DOCKERIGNORE).splitlines()
        assert ".env.*" in lines
        assert "!.env.example" in lines


# --- docker-compose.yml ---------------------------------------------------------------------


class TestCompose:
    def test_it_defines_the_four_services(self) -> None:
        assert set(_compose()["services"]) == {"db", "sandbox-image", "api", "web"}

    def test_every_published_port_is_bound_to_this_machine_only(self) -> None:
        published = [
            port for service in _compose()["services"].values() for port in service.get("ports", [])
        ]
        assert published, "the web app and API must be reachable"
        assert all(str(port).startswith("127.0.0.1:") for port in published)

    def test_the_database_is_not_published_at_all(self) -> None:
        assert "ports" not in _service("db")
        assert "expose" not in _service("db") or _service("db")["expose"] == []

    def test_the_web_app_and_api_keep_the_ports_the_oauth_app_was_set_up_with(self) -> None:
        assert _service("api")["ports"] == ["127.0.0.1:8000:8000"]
        assert _service("web")["ports"] == ["127.0.0.1:5173:8080"]

    @pytest.mark.parametrize("key", ["privileged", "pid", "ipc", "cap_add", "devices"])
    def test_no_service_asks_for_extra_privileges(self, key: str) -> None:
        for name, service in _compose()["services"].items():
            assert key not in service, f"{name}: {key}"

    def test_no_service_uses_the_host_network(self) -> None:
        for service in _compose()["services"].values():
            assert service.get("network_mode") != "host"

    @pytest.mark.parametrize("name", ["api", "web"])
    def test_the_long_running_containers_are_locked_down(self, name: str) -> None:
        service = _service(name)
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]

    def test_the_api_does_not_run_as_root(self) -> None:
        user = str(_service("api")["user"])
        assert not user.startswith("0:")
        assert "${APP_UID:-10002}" in user

    def test_the_docker_socket_goes_to_the_api_and_nowhere_else(self) -> None:
        def mounts_socket(service: dict[str, Any]) -> bool:
            return any("docker.sock" in str(volume) for volume in service.get("volumes", []))

        for name, service in _compose()["services"].items():
            assert mounts_socket(service) == (name == "api"), name

    def test_the_socket_mount_is_flagged_as_dangerous_in_the_file(self) -> None:
        assert "DANGER" in _read(COMPOSE)

    def test_the_api_waits_for_a_healthy_database_and_the_sandbox_image(self) -> None:
        depends = _service("api")["depends_on"]
        assert depends["db"]["condition"] == "service_healthy"
        assert depends["sandbox-image"]["condition"] == "service_completed_successfully"

    def test_the_database_has_a_health_check(self) -> None:
        assert "pg_isready" in str(_service("db")["healthcheck"]["test"])

    def test_the_api_uses_postgresql_through_the_psycopg_driver(self) -> None:
        url = _service("api")["environment"]["DATABASE_URL"]
        assert url.startswith("postgresql+psycopg://")
        assert "@db:5432/" in url

    def test_no_secret_is_written_into_the_file(self) -> None:
        """Anything that looks like a secret must be a ${VARIABLE}, never a value."""
        for name, service in _compose()["services"].items():
            environment = service.get("environment") or {}
            for key, value in environment.items():
                if any(word in key.lower() for word in SECRET_WORDS):
                    assert str(value).startswith("${"), f"{name}.{key}"
            for argument, value in (service.get("build", {}).get("args") or {}).items():
                assert str(value).startswith("${"), f"{name}.{argument}"

    def test_required_settings_stop_the_start_with_a_message_when_missing(self) -> None:
        text = _read(COMPOSE)
        assert "${POSTGRES_PASSWORD:?" in text
        assert "${WORKSPACE_HOST_DIR:?" in text

    def test_the_workspace_folder_is_one_the_user_made_and_is_the_one_the_daemon_is_told_about(
        self,
    ) -> None:
        api = _service("api")
        (workspace,) = [
            v for v in api["volumes"] if isinstance(v, dict) and v.get("target") == "/workspaces"
        ]
        assert workspace["source"] == "${WORKSPACE_HOST_DIR}"
        assert workspace["bind"]["create_host_path"] is False
        environment = api["environment"]
        assert environment["WORKSPACE_ROOT"] == "/workspaces"
        assert environment["SANDBOX_HOST_WORKSPACE_ROOT"].startswith("${WORKSPACE_HOST_DIR")

    def test_the_sandbox_image_is_tagged_the_way_the_api_looks_for_it(self) -> None:
        default = Settings(_env_file=None).sandbox_image  # type: ignore[call-arg]
        assert _service("sandbox-image")["image"] == default

    def test_the_sandbox_image_builder_has_no_network_and_stops_at_once(self) -> None:
        builder = _service("sandbox-image")
        assert builder["network_mode"] == "none"
        assert builder["restart"] == "no"
        assert builder["command"] == ["true"]

    def test_the_web_app_is_built_to_call_the_api_on_localhost_by_default(self) -> None:
        arg = _service("web")["build"]["args"]["VITE_API_BASE_URL"]
        assert arg == "${PUBLIC_API_URL:-http://localhost:8000}"

    def test_the_database_data_lives_in_a_named_volume(self) -> None:
        assert "pgdata" in _compose()["volumes"]
        assert any("pgdata:" in str(v) for v in _service("db")["volumes"])


class TestEnvTemplate:
    """Every variable the compose file reads must be explained in .env.example."""

    @pytest.mark.parametrize(
        "variable",
        [
            "POSTGRES_PASSWORD",
            "WORKSPACE_HOST_DIR",
            "APP_UID",
            "APP_GID",
            "DOCKER_GID",
            "PUBLIC_API_URL",
        ],
    )
    def test_it_is_documented(self, variable: str) -> None:
        assert re.search(rf"^#?\s*{variable}=", _read(ENV_EXAMPLE), re.MULTILINE), variable

    def test_every_variable_the_compose_file_uses_is_in_the_template(self) -> None:
        used = set(re.findall(r"\$\{([A-Z_]+)[:}?-]", _read(COMPOSE)))
        template = _read(ENV_EXAMPLE)
        missing = {v for v in used if not re.search(rf"^#?\s*{v}=", template, re.MULTILINE)}
        assert not missing, missing

    def test_the_template_holds_no_real_looking_secret(self) -> None:
        for line in _read(ENV_EXAMPLE).splitlines():
            if line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if any(word in name.lower() for word in SECRET_WORDS):
                assert value.strip() == "" or "your" in value.lower() or "here" in value.lower(), (
                    name
                )
