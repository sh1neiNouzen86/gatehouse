# Gatehouse for Kubernetes: one image, the API also serves the web UI, which is built in the first stage so a plain
# git checkout is enough. Build context is the repo root.
FROM node:24-alpine AS web
WORKDIR /app/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web ./
ARG VITE_BASE_PATH=/gatehouse/
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/api apps/api
COPY packages packages
COPY agents agents
COPY --from=web /app/apps/web/dist apps/web/dist
ENV PYTHONPATH=/app/apps/api:/app/packages/shared:/app/packages/proxy-engine:/app/packages/dns-providers:/app/packages/service-discovery:/app/packages/ingress:/app/packages/certificate-manager:/app/agents \
    GATEHOUSE_DATA_DIR=/data GATEHOUSE_WEB_DIR=/app/apps/web/dist GATEHOUSE_LIVE_DNS=0
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin gatehouse && mkdir /data && chown 10001:10001 /data
USER 10001
EXPOSE 8787
CMD [".venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"]
