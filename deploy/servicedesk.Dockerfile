# syntax=docker/dockerfile:1.7
#
# Hosted IT Help Desk example application (used by render.yaml).
# It talks to the gateway only over HTTPS and keeps its tickets in SQLite
# under /tmp, which a free Render instance resets when it restarts.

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
    && /opt/venv/bin/pip install --no-cache-dir .

FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH=/app \
    HOME=/tmp \
    SERVICEDESK_DB=/tmp/servicedesk/tickets.db

RUN groupadd --system --gid 10001 adapter \
    && useradd --system \
        --uid 10001 \
        --gid adapter \
        --home-dir /app \
        --shell /usr/sbin/nologin \
        adapter

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=adapter:adapter servicedesk ./servicedesk

USER 10001:10001

EXPOSE 8502

CMD ["sh", "-c", "exec streamlit run servicedesk/app.py --server.address=0.0.0.0 --server.port=${PORT:-8502} --server.headless=true --server.enableXsrfProtection=true --browser.gatherUsageStats=false --theme.base=light --theme.primaryColor=#EA580C --theme.backgroundColor=#FFF8F1 --theme.secondaryBackgroundColor=#FFEDD5 --theme.sidebar.backgroundColor=#7C2D12 --theme.sidebar.secondaryBackgroundColor=#9A3412 --theme.sidebar.textColor=#FFF7ED --theme.sidebar.borderColor=#C2410C"]
