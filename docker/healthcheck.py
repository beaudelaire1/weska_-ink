"""Container health probe: GET /sante/ the way the reverse proxy would send it.

Uses the first allowed host and X-Forwarded-Proto=https so neither ALLOWED_HOSTS nor the
HTTPS redirect gets in the way. Exits non-zero when the app or its database is down.
"""
import os
import sys
import urllib.request

host = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost").split(",")[0].strip().lstrip(".") or "localhost"
request = urllib.request.Request(
    "http://127.0.0.1:8000/sante/",
    headers={"Host": host, "X-Forwarded-Proto": "https"},
)
try:
    with urllib.request.urlopen(request, timeout=4) as response:
        sys.exit(0 if response.status == 200 else 1)
except Exception as error:  # noqa: BLE001 - any failure means unhealthy
    print(f"healthcheck failed: {error}", file=sys.stderr)
    sys.exit(1)
