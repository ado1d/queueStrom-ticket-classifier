# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# QueueStorm Ticket Classifier — minimal CPU image
# Base: python:3.11-slim  (PRD §13)
# Runs: uvicorn on 0.0.0.0:$APP_PORT  (default 8000)
# ---------------------------------------------------------------------------

FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_PORT=8000 \
    LOG_LEVEL=info

# Slim images don't bundle curl by default; useful for container healthchecks.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/app

# Install dependencies first to maximize layer caching.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Copy the application code.
COPY app ./app
# Copy the entrypoint wrapper for portable LOG_LEVEL lowercasing.
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Run as a non-root user for a small security hardening win.
RUN useradd --create-home --uid 10001 qstorm \
    && chown -R qstorm:qstorm /srv/app
USER qstorm

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${APP_PORT}/health" || exit 1

CMD ["docker-entrypoint.sh"]  