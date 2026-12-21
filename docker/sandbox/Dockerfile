# Hardened, non-root image for running UNTRUSTED repository tests (see SECURITY.md).
#
# Build:  docker build -t issue-solver-sandbox:latest docker/sandbox
#
# This image only provides the runtime. The isolation flags (read-only root fs, tmpfs,
# cap_drop=ALL, no-new-privileges, network_mode=none, memory/cpu/pids limits) are applied by
# DockerSandboxRunner at `docker run` time (TASK-010). No secrets are ever copied in or passed.
FROM python:3.12-slim

ARG SANDBOX_UID=10001
ARG SANDBOX_GID=10001

# git (some test suites call it) and pytest. Nothing else; apt lists removed to keep it small.
# DL3008: apt versions are not pinned on purpose. Debian drops old versions from its mirrors,
# so a pin would break rebuilds. The base image tag is the version anchor.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "pytest>=8.0,<9"

# Unprivileged user with a fixed numeric ID, no login shell and no home directory.
# The workspace is bind-mounted from the host and owned by someone else, so tell git to
# trust it (system-wide, because the root filesystem is read-only at runtime).
RUN groupadd --gid "${SANDBOX_GID}" sandboxuser \
    && useradd --uid "${SANDBOX_UID}" --gid "${SANDBOX_GID}" \
        --no-create-home --shell /usr/sbin/nologin sandboxuser \
    && mkdir /workspace \
    && chown "${SANDBOX_UID}:${SANDBOX_GID}" /workspace \
    && git config --system --add safe.directory /workspace

# Python must not write .pyc files into the mounted workspace. HOME points at /tmp, which the
# runner mounts as a writable tmpfs, because the rest of the filesystem is read-only.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/tmp

WORKDIR /workspace

# Everything from here on runs as the numeric non-root user (matches SECURITY.md: 10001:10001).
USER 10001:10001

CMD ["pytest", "-q"]
