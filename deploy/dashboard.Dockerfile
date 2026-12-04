# syntax=docker/dockerfile:1.7
#
# Hosted operations console (used by render.yaml).
#
# Unlike the lean console target in ../Dockerfile, this image also ships the
# test suite and pytest so that every part of the browser test lab works
# online: failure scenarios, pytest suites, the local CI gate, load bursts
# and live checks. The API image never contains tests.

FROM python:3.14-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY app ./app
COPY dashboard ./dashboard
COPY servicedesk ./servicedesk

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install --no-cache-dir ".[dev]"

FROM python:3.14-slim

# PYTHONPATH puts the project folder ahead of the installed copy, so the
# console finds tests/ next to dashboard/ and the suites import this source.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH=/app \
    HOME=/tmp \
    DASHBOARD_DATA_DIR=/tmp/dashboard-data

RUN groupadd --system --gid 10001 adapter \
    && useradd --system \
        --uid 10001 \
        --gid adapter \
        --home-dir /app \
        --shell /usr/sbin/nologin \
        adapter

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=adapter:adapter . .
RUN chown adapter:adapter /app

USER 10001:10001

EXPOSE 8501

# Render sets PORT; 8501 is the local default.
CMD ["sh", "-c", "exec streamlit run dashboard/app.py --server.address=0.0.0.0 --server.port=${PORT:-8501} --server.headless=true --server.enableCORS=true --server.enableXsrfProtection=true --browser.gatherUsageStats=false"]
