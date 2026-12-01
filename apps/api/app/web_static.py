from __future__ import annotations

from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

RESERVED_PREFIXES = ('api/', 'health', 'version', 'docs', 'openapi.json')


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

    @app.get('/')
    async def _spa_root():
        return FileResponse(str(index_path))

    @app.get('/{full_path:path}')
    async def _spa_fallback(full_path: str):
        if '..' in Path(full_path).parts:
            return _not_found()
        if full_path == 'api' or full_path.startswith(RESERVED_PREFIXES):
            return _not_found()
        return FileResponse(str(index_path))

    return True
