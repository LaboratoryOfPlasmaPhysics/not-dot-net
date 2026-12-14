FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    NICEGUI_STORAGE_PATH=/data/.nicegui

# Lab time for "today" and the cron jobs (OPS-11); stored timestamps stay UTC.
ENV TZ=Europe/Paris

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Pinned by digest: the build tool must not change under a rebuild of the same commit.
COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE alembic.ini ./
COPY not_dot_net ./not_dot_net
COPY alembic ./alembic

RUN uv sync --no-dev --locked

# The app user can write its data, never its own code or venv: a code-execution
# bug must not be able to persist itself into the image.
RUN useradd --system --uid 1000 --home /data notdotnet \
    && mkdir -p /data /secrets \
    && chown -R notdotnet:notdotnet /data /secrets

USER notdotnet
WORKDIR /data
VOLUME ["/data", "/secrets"]

EXPOSE 8088

ENTRYPOINT ["python", "-m", "not_dot_net.cli"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8088", "--secrets-file", "/secrets/secrets.key"]
