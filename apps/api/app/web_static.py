from __future__ import annotations

import html
import re
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

RESERVED_PREFIXES = ('api/', 'health', 'version', 'docs', 'openapi.json')
_PREFIX_RE = re.compile(r'^(/[A-Za-z0-9._~-]+)*/?$')


def base_href(prefix: str | None) -> str:
    """Where the app is mounted, from the proxy's X-Forwarded-Prefix ('/gatehouse' -> '/gatehouse/'). Anything odd -> '/'."""
    prefix = (prefix or '').split(',')[0].strip()
    if not prefix or not _PREFIX_RE.match(prefix):
        return '/'
    return prefix.rstrip('/') + '/'


def render_index(text: str, prefix: str | None) -> str:
    # The web build uses relative asset paths; <base href> makes them, fetch() and the router resolve under the prefix.
    tag = '<base href="' + html.escape(base_href(prefix), quote=True) + '" />'
    return text.replace('<head>', '<head>\n    ' + tag, 1)


def _not_found():
    return JSONResponse(status_code=404, content={'error': {'code': 'not_found', 'message': 'not found'}})


def mount_web(app, web_dir: str | None) -> bool:
    if not web_dir:
        return False
    web_path = Path(web_dir)
    index_path = web_path / 'index.html'
    if not index_path.is_file():
        return False
    assets_path = web_path / 'assets'
    if assets_path.is_dir():
        app.mount('/assets', StaticFiles(directory=str(assets_path)), name='web-assets')

    def _static_file(name: str):
        path = web_path / name
        if not path.is_file():
            return

        async def _serve():
            return FileResponse(str(path))

        app.get('/' + name)(_serve)

    _static_file('favicon.svg')
    _static_file('icons.svg')

    index_text = index_path.read_text(encoding='utf-8')

    def _index(request: Request):
        return HTMLResponse(render_index(index_text, request.headers.get('x-forwarded-prefix')), headers={'Cache-Control': 'no-cache'})

    @app.get('/')
    async def _spa_root(request: Request):
        return _index(request)

    @app.get('/{full_path:path}')
    async def _spa_fallback(full_path: str, request: Request):
        if '..' in Path(full_path).parts:
            return _not_found()
        if full_path == 'api' or full_path.startswith(RESERVED_PREFIXES):
            return _not_found()
        return _index(request)

    return True
