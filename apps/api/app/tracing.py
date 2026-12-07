from __future__ import annotations

import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db import get_engine
from app.metrics import observe_request
from app.spans import new_id, record_span


_KNOWN_METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'}


class RequestMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        started_at = datetime.now(timezone.utc)
        start = time.monotonic()
        status = 500
        path = scope.get('path', '')
        # Clients can send any method token; keep the label set bounded.
        method = scope.get('method', '') if scope.get('method', '') in _KNOWN_METHODS else 'OTHER'

        async def send_wrapper(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            status = 500
            raise
        finally:
            duration = time.monotonic() - start
            route = 'unmatched'
            matched = scope.get('route')
            if matched is not None:
                route = getattr(matched, 'path', None) or 'unmatched'
                # Included routers expose the path without their prefix; put it back so labels are unambiguous.
                if route != 'unmatched' and path.startswith('/api/v1/') and not route.startswith('/api/v1'):
                    route = '/api/v1' + route
            observe_request(method, route, status, duration)
            if path not in ('/health', '/metrics') and (status >= 500 or duration > 0.5):
                try:
                    db = Session(bind=get_engine())
                    try:
                        record_span(db, new_id(), method + ' ' + route, 'request', started_at, duration * 1000.0, status='error' if status >= 500 else 'ok', attrs={'method': method, 'route': route, 'status': status})
                        db.commit()
                    finally:
                        db.close()
                except Exception:
                    pass
