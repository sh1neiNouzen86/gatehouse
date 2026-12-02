from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import agent, audit, auth, deployments, dns, dns_zones, integrations, metrics_route, monitor, nodes, overview, public_auth, readiness, services
from app.config import get_settings
from app.db import init_db
from app.security import install_logging_filter, require_user
from app.tracing import RequestMetricsMiddleware
from app.web_static import mount_web
from app.workers.health import run_health_loop
from app.workers.k8s_sync import run_k8s_sync_loop
from app.workers.node_watch import run_node_watch_loop
from app.workers.public_address import run_public_address_loop
from app.workers.retention import run_retention_loop
from app.workers.traefik_log import run_traefik_log_loop


def _code(status):
    if status == 401:
        return 'unauthorized'
    if status == 403:
        return 'forbidden'
    if status == 429:
        return 'rate_limited'
    if status == 404:
        return 'not_found'
    if status == 409:
        return 'conflict'
    if status == 422:
        return 'validation_error'
    return 'error'


@asynccontextmanager
async def lifespan(app):
    init_db()
    stop = asyncio.Event()
    tasks = []
    interval = get_settings().gatehouse_health_interval
    if interval > 0:
        tasks.append(asyncio.create_task(run_health_loop(stop, interval)))
        tasks.append(asyncio.create_task(run_node_watch_loop(stop, interval)))
        tasks.append(asyncio.create_task(run_retention_loop(stop)))
        tasks.append(asyncio.create_task(run_traefik_log_loop(stop)))
        tasks.append(asyncio.create_task(run_public_address_loop(stop)))
        k8s_interval = get_settings().gatehouse_kubernetes_sync_seconds
        if k8s_interval > 0:
            tasks.append(asyncio.create_task(run_k8s_sync_loop(stop, k8s_interval)))
    try:
        yield
    finally:
        stop.set()
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=10)


def create_app() -> FastAPI:
    install_logging_filter()
    # The interactive docs and the OpenAPI schema are not served: every route except /health, /version and signing in needs a token, and the contract is docs/API.md.
    app = FastAPI(title='gatehouse', version='0.1.0', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(RequestMetricsMiddleware)

    @app.exception_handler(HTTPException)
    async def http_handler(request: Request, exc: HTTPException):
        return JSONResponse(status_code=exc.status_code, content={'error': {'code': _code(exc.status_code), 'message': str(exc.detail)}})

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={'error': {'code': 'validation_error', 'message': 'validation error'}})

    @app.exception_handler(Exception)
    async def generic_handler(request: Request, exc: Exception):
        # The type and the route only: an exception message can carry request data or a secret.
        logging.getLogger('uvicorn.error').error('unhandled %s on %s %s', type(exc).__name__, request.method, request.url.path)
        return JSONResponse(status_code=500, content={'error': {'code': 'internal_error', 'message': 'internal error'}})

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/version')
    def version():
        return {'name': 'gatehouse', 'version': '0.1.0'}

    app.include_router(auth.router, prefix='/api/v1')  # signing in
    api_auth = [Depends(require_user)]
    app.include_router(auth.private, prefix='/api/v1', dependencies=api_auth)
    app.include_router(overview.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(nodes.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(services.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(dns.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(deployments.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(audit.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(integrations.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(dns_zones.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(public_auth.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(readiness.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(monitor.router, prefix='/api/v1', dependencies=api_auth)
    app.include_router(agent.router, prefix='/api/v1')
    app.include_router(metrics_route.router)  # /metrics does its own auth (metrics token or API token)
    # Last, so the single-page-app fallback can never shadow an API route.
    mount_web(app, os.environ.get('GATEHOUSE_WEB_DIR'))
    return app


app = create_app()
