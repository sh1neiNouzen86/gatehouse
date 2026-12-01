# Healthcheck for the Gatehouse API container (see deploy/docker-compose.yml).
# Exits 0 only when GET /health returns 200. No token needed: /health is open.
import sys
import urllib.request

try:
    with urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=5) as response:
        sys.exit(0 if response.status == 200 else 1)
except Exception:
    sys.exit(1)
