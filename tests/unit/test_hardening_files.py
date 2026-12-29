"""Static rules for the TASK-023 container hardening: web headers, the proxy overlay, defaults.

No Docker daemon is needed. These pin what keeps a deployment safe, so that a later edit that
loosens one of them fails here instead of in production.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
HEADERS = ROOT / "docker" / "web" / "security-headers.inc"
NGINX = ROOT / "docker" / "web" / "nginx.conf"
WEB_DOCKERFILE = ROOT / "docker" / "web" / "Dockerfile"
COMPOSE = ROOT / "docker-compose.yml"
OVERLAY = ROOT / "docker-compose.proxy.yml"
ENV_EXAMPLE = ROOT / ".env.example"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _csp() -> dict[str, list[str]]:
    """The Content-Security-Policy of the web app, as directive -> its sources."""
    line = next(
        line
        for line in _read(HEADERS).splitlines()
        if line.startswith("add_header Content-Security-Policy")
    )
    policy = line.split('"')[1]
    directives: dict[str, list[str]] = {}
    for part in policy.split(";"):
        words = part.split()
        if words:
            directives[words[0]] = words[1:]
    return directives


class _ComposeLoader(yaml.SafeLoader):
    """Reads Compose's ``!override`` and ``!reset`` tags, which plain YAML does not know."""


def _tagged(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_ComposeLoader.add_multi_constructor("!", _tagged)


def _overlay() -> dict[str, Any]:
    loaded = yaml.load(_read(OVERLAY), Loader=_ComposeLoader)  # noqa: S506 (a safe subclass)
    assert isinstance(loaded, dict)
    return loaded


# --- the web app's headers and policy -------------------------------------------------------


class TestWebContentSecurityPolicy:
    def test_scripts_and_styles_come_only_from_the_app_itself(self) -> None:
        csp = _csp()
        assert csp["script-src"] == ["'self'"]
        assert csp["style-src"] == ["'self'"]

    @pytest.mark.parametrize("word", ["'unsafe-inline'", "'unsafe-eval'", "*", "data:", "http:"])
    def test_no_way_to_run_foreign_or_inline_code(self, word: str) -> None:
        csp = _csp()
        for directive in ("default-src", "script-src", "style-src", "connect-src", "object-src"):
            assert word not in csp.get(directive, []), f"{directive} allows {word}"

    def test_the_default_is_the_app_itself(self) -> None:
        assert _csp()["default-src"] == ["'self'"]

    def test_pictures_may_come_from_the_app_and_githubs_avatar_host_only(self) -> None:
        sources = set(_csp()["img-src"])
        assert sources == {"'self'", "data:", "https://avatars.githubusercontent.com"}

    def test_the_page_may_talk_to_itself_and_to_the_api_and_nothing_else(self) -> None:
        assert _csp()["connect-src"] == ["'self'", "__API_ORIGIN__"]

    def test_nothing_may_frame_the_app_or_change_where_it_points(self) -> None:
        csp = _csp()
        assert csp["frame-ancestors"] == ["'none'"]
        assert csp["base-uri"] == ["'self'"]
        assert csp["form-action"] == ["'self'"]
        assert csp["object-src"] == ["'none'"]

    def test_the_api_address_is_a_placeholder_until_the_image_is_built(self) -> None:
        assert "__API_ORIGIN__" in _read(HEADERS)
        assert "localhost" not in _read(HEADERS)


class TestWebHeaders:
    @pytest.mark.parametrize(
        "header",
        [
            'X-Content-Type-Options "nosniff"',
            'X-Frame-Options "DENY"',
            'Referrer-Policy "no-referrer"',
            'Cross-Origin-Opener-Policy "same-origin"',
        ],
    )
    def test_the_protective_headers_are_set(self, header: str) -> None:
        assert f"add_header {header} always;" in _read(HEADERS)

    def test_every_header_is_sent_on_errors_too(self) -> None:
        for line in _read(HEADERS).splitlines():
            if line.startswith("add_header"):
                assert line.rstrip().endswith("always;"), line

    def test_hsts_is_left_to_whatever_terminates_tls(self) -> None:
        """This server speaks plain http inside the network; promising https here would be false."""
        for path in (HEADERS, NGINX):
            directives = [
                line
                for line in _read(path).splitlines()
                if line.strip().startswith("add_header") and "Strict-Transport-Security" in line
            ]
            assert directives == [], path.name


class TestNginx:
    def test_every_location_includes_the_headers(self) -> None:
        """An ``add_header`` inside a location hides the ones from outside it."""
        text = _read(NGINX)
        locations = re.findall(r"location\s+\S+\s*\{(.*?)\n    \}", text, re.DOTALL)
        assert len(locations) == 2
        for body in locations:
            assert "include /etc/nginx/snippets/security-headers.inc;" in body

    def test_only_reading_is_allowed(self) -> None:
        text = _read(NGINX)
        assert "$request_method !~ ^(GET|HEAD)$" in text
        assert "return 405;" in text

    def test_a_missing_file_is_still_a_real_404_for_assets(self) -> None:
        assert "try_files $uri =404;" in _read(NGINX)


class TestWebImageBuild:
    def test_the_api_origin_is_put_in_during_the_build(self) -> None:
        text = _read(WEB_DOCKERFILE)
        assert "COPY docker/web/nginx.conf docker/web/security-headers.inc /conf/" in text
        assert "sed -i" in text and "__API_ORIGIN__" in text

    def test_the_address_is_taken_apart_and_checked_before_it_is_used(self) -> None:
        text = _read(WEB_DOCKERFILE)
        assert "new URL(process.env.VITE_API_BASE_URL)" in text
        assert "u.origin" in text  # only scheme, host and port survive
        assert "grep -Eq" in text  # and the result is checked against a strict pattern
        assert "'http:'" in text and "'https:'" in text

    def test_the_build_fails_if_the_placeholder_is_left_in(self) -> None:
        assert '! grep -q "__API_ORIGIN__"' in _read(WEB_DOCKERFILE).replace("&& !", "&& !")

    def test_the_final_image_gets_the_checked_files_not_the_raw_ones(self) -> None:
        text = _read(WEB_DOCKERFILE)
        assert "COPY --from=build /conf/nginx.conf /etc/nginx/conf.d/default.conf" in text
        assert "COPY --from=build /conf/security-headers.inc" in text
        final = text[text.rindex("FROM nginxinc/nginx-unprivileged") :]
        assert "COPY docker/web" not in final


# --- the optional Docker socket proxy -------------------------------------------------------


class TestProxyOverlay:
    def test_the_proxy_image_is_pinned_by_digest(self) -> None:
        image = _overlay()["services"]["docker-proxy"]["image"]
        assert re.fullmatch(r"tecnativa/docker-socket-proxy@sha256:[0-9a-f]{64}", image)

    def test_the_proxy_holds_the_socket_read_only_and_publishes_nothing(self) -> None:
        proxy = _overlay()["services"]["docker-proxy"]
        assert proxy["volumes"] == ["/var/run/docker.sock:/var/run/docker.sock:ro"]
        assert "ports" not in proxy

    def test_the_api_loses_the_socket_and_the_group_that_opened_it(self) -> None:
        api = _overlay()["services"]["api"]
        mounts = [str(v) for v in api["volumes"]]
        assert not any("docker.sock" in m for m in mounts)
        assert api["group_add"] == []

    def test_the_api_keeps_exactly_one_mount_the_workspace(self) -> None:
        (mount,) = _overlay()["services"]["api"]["volumes"]
        assert mount["target"] == "/workspaces"
        assert mount["source"] == "${WORKSPACE_HOST_DIR}"
        assert mount["bind"]["create_host_path"] is False

    def test_the_api_reaches_docker_through_the_proxy(self) -> None:
        api = _overlay()["services"]["api"]
        assert api["environment"]["DOCKER_HOST"] == "tcp://docker-proxy:2375"
        assert api["depends_on"]["docker-proxy"]["condition"] == "service_started"

    @pytest.mark.parametrize(
        "switch",
        [
            "EXEC",
            "VOLUMES",
            "NETWORKS",
            "BUILD",
            "COMMIT",
            "CONFIGS",
            "INFO",
            "PLUGINS",
            "SECRETS",
            "SERVICES",
            "SWARM",
            "SYSTEM",
            "AUTH",
            "NODES",
            "TASKS",
            "SESSION",
            "DISTRIBUTION",
        ],
    )
    def test_everything_the_runner_does_not_use_is_switched_off(self, switch: str) -> None:
        environment = _overlay()["services"]["docker-proxy"]["environment"]
        assert str(environment[switch]) == "0"

    @pytest.mark.parametrize("switch", ["CONTAINERS", "IMAGES", "POST", "ALLOW_START", "PING"])
    def test_what_the_runner_needs_is_on(self, switch: str) -> None:
        environment = _overlay()["services"]["docker-proxy"]["environment"]
        assert str(environment[switch]) == "1"

    def test_running_a_command_inside_a_container_is_refused(self) -> None:
        """EXEC is the call that would let a flaw in the API reach into other containers."""
        assert str(_overlay()["services"]["docker-proxy"]["environment"]["EXEC"]) == "0"

    def test_the_proxy_is_locked_down_itself(self) -> None:
        proxy = _overlay()["services"]["docker-proxy"]
        assert proxy["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in proxy["security_opt"]

    def test_the_proxy_is_on_a_network_with_no_way_out_shared_only_with_the_api(self) -> None:
        overlay = _overlay()
        assert overlay["networks"]["sandbox-control"]["internal"] is True
        assert overlay["services"]["docker-proxy"]["networks"] == ["sandbox-control"]
        assert "sandbox-control" in overlay["services"]["api"]["networks"]
        for other in ("web", "db"):
            assert other not in overlay["services"]  # the overlay does not put them on it

    def test_the_file_says_plainly_that_it_is_a_reduction_not_a_fix(self) -> None:
        assert "REDUCES THE RISK, IT DOES NOT REMOVE IT" in _read(OVERLAY)


# --- defaults that must stay safe -----------------------------------------------------------


class TestSafeDefaults:
    def test_the_install_phase_is_off_in_the_template(self) -> None:
        assert re.search(r"^SANDBOX_SETUP_ENABLED=false$", _read(ENV_EXAMPLE), re.MULTILINE)

    def test_the_compose_file_never_turns_the_install_phase_on(self) -> None:
        assert "SANDBOX_SETUP_ENABLED" not in _read(COMPOSE)
        assert "SANDBOX_SETUP_ENABLED" not in _read(OVERLAY)

    def test_the_template_starts_in_the_single_user_mode(self) -> None:
        assert re.search(r"^AUTH_MODE=local$", _read(ENV_EXAMPLE), re.MULTILINE)

    @pytest.mark.parametrize(
        "setting",
        [
            "ALLOWED_GITHUB_USERS",
            "RATE_LIMIT_READS_PER_MINUTE",
            "RATE_LIMIT_WRITES_PER_MINUTE",
            "RATE_LIMIT_AUTH_PER_MINUTE",
            "MAX_ACTIVE_RUNS_PER_USER",
            "MAX_RUNS_PER_USER_PER_DAY",
            "MAX_ACTIVE_RUNS_TOTAL",
            "MAX_REQUEST_BYTES",
            "API_DOCS_ENABLED",
            "SANDBOX_RUNTIME",
        ],
    )
    def test_every_new_setting_is_explained_in_the_template(self, setting: str) -> None:
        assert re.search(rf"^#?\s*{setting}=", _read(ENV_EXAMPLE), re.MULTILINE), setting

    def test_the_template_defaults_match_the_ones_in_the_code(self) -> None:
        from issue_solver.core.config import Settings

        defaults = Settings(_env_file=None)  # type: ignore[call-arg]
        text = _read(ENV_EXAMPLE)
        for name in (
            "rate_limit_reads_per_minute",
            "rate_limit_writes_per_minute",
            "rate_limit_auth_per_minute",
            "max_active_runs_per_user",
            "max_runs_per_user_per_day",
            "max_active_runs_total",
            "max_request_bytes",
        ):
            match = re.search(rf"^#?\s*{name.upper()}=(\d+)$", text, re.MULTILINE)
            assert match, name
            assert int(match.group(1)) == getattr(defaults, name), name
