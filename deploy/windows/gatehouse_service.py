'''Gatehouse Windows service.

Cannot be run on Linux: requires pywin32 (win32serviceutil, win32service,
win32event, servicemanager). Installed by deploy/windows/install-gatehouse.ps1
to <InstallDir>/deploy-service/gatehouse_service.py and run as the Gatehouse
service (Gatehouse Control Plane) from <InstallDir>/.venv/Scripts/python.exe.
Runs as LocalSystem (pywin32 default); no interactive password is required.

On start it loads <InstallDir>/.env into os.environ (simple KEY=VALUE parser,
never printing values), sets PYTHONPATH to the app and package folders (same
list as scripts/dev.sh, using ; separators on Windows), and runs uvicorn
(app.main:app) in a thread, logging to <InstallDir>/logs/gatehouse.log with
rotation. On stop it sets server.should_exit and waits up to 20 seconds.
'''
from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

import servicemanager
import win32event
import win32service
import win32serviceutil

INSTALL_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = INSTALL_DIR / '.env'
LOG_PATH = INSTALL_DIR / 'logs' / 'gatehouse.log'
PYTHONPATH_REL = [
    'apps/api',
    'packages/shared',
    'packages/proxy-engine',
    'packages/dns-providers',
    'packages/service-discovery',
    'packages/ingress',
    'packages/certificate-manager',
    'agents',
]


def _load_env(path):
    if not path.is_file():
        return
    with path.open('r', encoding='utf-8-sig') as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            value = value.strip()
            if key:
                os.environ.setdefault(key, value)


def _setup_logging():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_PATH, maxBytes=10 * 1024 * 1024, backupCount=5, encoding='utf-8')
    logging.basicConfig(level=logging.INFO, handlers=[handler], format='%(asctime)s %(levelname)s %(name)s %(message)s')
    return logging.getLogger('gatehouse')


class GatehouseService(win32serviceutil.ServiceFramework):
    _svc_name_ = 'Gatehouse'
    _svc_display_name_ = 'Gatehouse Control Plane'
    _svc_description_ = 'Gatehouse Control Plane API'

    def __init__(self, args):
        super().__init__(args)
        self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)
        self._stop_event = threading.Event()
        self._server = None
        self._thread = None
        self._log = logging.getLogger('gatehouse')

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self._stop_event.set()
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=20)
        win32event.SetEvent(self.hWaitStop)

    def SvcDoRun(self):
        log = logging.getLogger('gatehouse')
        self._log = log
        try:
            log = _setup_logging()
            self._log = log
            _load_env(ENV_PATH)
            paths = [str(INSTALL_DIR / rel) for rel in PYTHONPATH_REL]
            existing = os.environ.get('PYTHONPATH', '')
            parts = paths + ([existing] if existing else [])
            os.environ['PYTHONPATH'] = ';'.join(parts)
            for path in reversed(paths):
                if path not in sys.path:
                    sys.path.insert(0, path)
            import uvicorn
            host = os.environ.get('GATEHOUSE_BIND_ADDRESS') or '127.0.0.1'
            port_raw = os.environ.get('GATEHOUSE_PORT') or '8787'
            port = int(port_raw)
            config = uvicorn.Config('app.main:app', host=host, port=port, log_config=None)
            self._server = uvicorn.Server(config)
            self._thread = threading.Thread(target=self._server.run, daemon=True)
            self._thread.start()
            log.info('Gatehouse service started')
            while not self._stop_event.wait(1.0):
                if not self._thread.is_alive():
                    break
            if not self._stop_event.is_set() and not self._thread.is_alive():
                log.error('Gatehouse uvicorn thread exited unexpectedly')
            if self._thread.is_alive():
                self._thread.join(timeout=20)
        except Exception:
            log.exception('Gatehouse service failed')
            raise


if __name__ == '__main__':
    win32serviceutil.HandleCommandLine(GatehouseService)
