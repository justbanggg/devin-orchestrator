# syntax=docker/dockerfile:1.7

# ---- builder ----------------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build
COPY requirements.txt .
RUN pip install --prefix=/install --no-warn-script-location -r requirements.txt \
    && pip install --prefix=/install --no-warn-script-location pip-audit==2.7.3 ruff==0.7.4

# ---- runtime ---------------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/usr/local/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /usr/sbin/nologin app

COPY --from=builder /install /usr/local

WORKDIR /app
COPY --chown=app:app app /app/app
COPY --chown=app:app scripts /app/scripts
RUN mkdir -p /data /workspace && chown -R app:app /data /workspace

USER app

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8080/healthz || exit 1

# ddtrace-run auto-instruments FastAPI, httpx, sqlite3 etc. and ships
# traces / runtime metrics to the Datadog Agent (sidecar in docker-compose).
# Set DD_AGENT_HOST=dd-agent in compose; the trace endpoint defaults to
# 127.0.0.1:8126 which is fine when there's no agent (no-ops gracefully).
ENV DD_SERVICE=devin-orchestrator \
    DD_ENV=demo \
    DD_VERSION=0.2.0 \
    DD_LOGS_INJECTION=true \
    DD_RUNTIME_METRICS_ENABLED=true \
    DD_PROFILING_ENABLED=false

CMD ["ddtrace-run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
