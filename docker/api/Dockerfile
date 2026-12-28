# The Issue Solver API (see DEPLOYMENT.md).
#
# Build from the repository root:  docker build -f docker/api/Dockerfile -t issue-solver-api .
# Normally started by docker-compose.yml, which supplies the settings and the database.
#
# No secret is ever copied in: settings arrive as environment variables when the container starts,
# and .dockerignore keeps .env out of the build context.
FROM python:3.12-slim

# git: the agent clones and pushes with the git program. libpq5: the PostgreSQL driver (psycopg).
# DL3008: apt versions are not pinned on purpose, because Debian drops old versions from its
# mirrors and a pin would break rebuilds. The base image tag is the version anchor.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git libpq5 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# The package itself (a normal install, not an editable one: the image has no source checkout).
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Database migrations are not part of the package, so they are copied next to it.
COPY alembic.ini ./
COPY alembic ./alembic
COPY docker/api/entrypoint.sh docker/api/healthcheck.py /usr/local/bin/
# A checkout on Windows can turn line endings into CRLF, which a shell script cannot survive.
RUN sed -i 's/\r$//' /usr/local/bin/entrypoint.sh /usr/local/bin/healthcheck.py \
    && chmod 0755 /usr/local/bin/entrypoint.sh /usr/local/bin/healthcheck.py

# An unprivileged user with a fixed numeric id. docker-compose.yml may run the container as another
# id (so the workspace folder on the host stays yours); nothing here depends on this one.
# HOME is a writable place for git, because the root filesystem is read-only at runtime.
RUN groupadd --gid 10002 app \
    && useradd --uid 10002 --gid 10002 --no-create-home --shell /usr/sbin/nologin app
ENV HOME=/tmp

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=20s --start-period=60s --retries=3 \
    CMD ["python", "/usr/local/bin/healthcheck.py"]

# Everything from here on runs as the numeric non-root user.
USER 10002:10002

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
