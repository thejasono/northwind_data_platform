# Builder stage: creates a virtual environment and installs base app dependencies.
FROM python:3.14-slim@sha256:5e59aae31ff0e87511226be8e2b94d78c58f05216efda3b07dbbed938ec8583b AS builder

# Python runtime behavior:
# - PYTHONDONTWRITEBYTECODE=1 avoids generating .pyc files in containers.
# - PYTHONUNBUFFERED=1 forces stdout/stderr flushing for clearer logs.
# - VENV_PATH defines where the project virtualenv is created.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VENV_PATH=/opt/venv

# All subsequent paths are resolved relative to /app.
WORKDIR /app

# Install compiler and PostgreSQL headers needed for building Python wheels
# (for example psycopg/other packages with native extensions).
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Create an isolated Python environment used by downstream stages.
RUN python -m venv "$VENV_PATH"

# Prepend virtualenv binaries so pip/python run from /opt/venv by default.
ENV PATH="$VENV_PATH/bin:$PATH"

# Copy dependency manifests first to maximize Docker layer cache hits.
# - requirements.txt: human-edited direct dependencies.
# - requirements.lock: fully resolved + hashed lock consumed by image builds.
COPY requirements.txt requirements.lock ./

# Upgrade pip and install runtime dependencies from the hashed lockfile.
RUN pip install --upgrade pip \
    && pip install --no-cache-dir --require-hashes -r requirements.lock

# Runtime stage: app services (init/api/scheduler) build from this content.
FROM python:3.14-slim@sha256:5e59aae31ff0e87511226be8e2b94d78c58f05216efda3b07dbbed938ec8583b AS runtime

# Keep Python flags and virtualenv path consistent at runtime.
# PATH includes /opt/venv/bin so installed CLIs (uvicorn, alembic, etc.) resolve.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VENV_PATH=/opt/venv \
    APP_UID=10001 \
    APP_GID=10001 \
    API_WORKER_COUNT=2 \
    API_GRACEFUL_TIMEOUT_SECONDS=30 \
    API_KEEPALIVE_TIMEOUT_SECONDS=5 \
    API_MAX_REQUESTS=2000 \
    PATH="/opt/venv/bin:$PATH"

# Application code lives under /app.
WORKDIR /app

# Install runtime OS libraries only (no build toolchain in final runtime image).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Create dedicated runtime identity and writable runtime paths.
RUN groupadd --gid "$APP_GID" app \
    && useradd --uid "$APP_UID" --gid "$APP_GID" --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app /tmp/app /var/log/app

# Reuse prebuilt Python virtualenv from builder to avoid reinstalling requirements.
COPY --from=builder --chown=$APP_UID:$APP_GID $VENV_PATH $VENV_PATH

# Copy runtime source needed by API/init/scheduler containers.
COPY --chown=$APP_UID:$APP_GID app ./app
COPY --chown=$APP_UID:$APP_GID scripts ./scripts
COPY --chown=$APP_UID:$APP_GID schema ./schema
COPY --chown=$APP_UID:$APP_GID migrations ./migrations
COPY --chown=$APP_UID:$APP_GID alembic.ini ./alembic.ini

RUN chown -R "$APP_UID:$APP_GID" /app /tmp/app /var/log/app

USER $APP_UID:$APP_GID

# Default command for image consumers that do not override command in compose.
# Includes hardened worker/process defaults parameterized via environment variables.
CMD ["/bin/bash", "-lc", "exec uvicorn app.runtime.main:app --host 0.0.0.0 --port 8000 --workers \"${API_WORKER_COUNT}\" --timeout-keep-alive \"${API_KEEPALIVE_TIMEOUT_SECONDS}\" --timeout-graceful-shutdown \"${API_GRACEFUL_TIMEOUT_SECONDS}\" --limit-max-requests \"${API_MAX_REQUESTS}\""]

# Dedicated dbt tooling stage:
# - Extends runtime so it inherits app dependencies and PATH.
# - Installs dbt/dev-only dependencies without impacting default runtime image.
FROM runtime AS dbt-tools

# Copy tooling lockfile into stage before hash-enforced install.
COPY requirements-dev.lock ./requirements-dev.lock

# Install dbt/dev dependencies from a hash-locked manifest for deterministic tooling builds.
RUN pip install --no-cache-dir --require-hashes -r requirements-dev.lock

# Copy dbt project files required by production dbt_run/dbt_smoke jobs.
COPY --chown=$APP_UID:$APP_GID dbt ./dbt
COPY --chown=$APP_UID:$APP_GID dbt_project.yml ./dbt_project.yml
COPY --chown=$APP_UID:$APP_GID profiles.yml ./profiles.yml

# Final/default stage:
# - Keeps plain `docker build .` (and compose services without explicit target)
#   pointed at runtime behavior instead of dbt-tools.
FROM runtime AS final
