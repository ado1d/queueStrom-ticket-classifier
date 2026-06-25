#!/bin/sh
# Container entrypoint — portably lowercases LOG_LEVEL then execs uvicorn.
# POSIX sh does not support bash's ${VAR,,}; use tr instead.
set -eu

PORT="${APP_PORT:-8000}"
LOG_LEVEL_LOWER=$(printf '%s' "${LOG_LEVEL:-info}" | tr '[:upper:]' '[:lower:]')

exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT}" \
    --log-level "${LOG_LEVEL_LOWER}" \
    --no-access-log