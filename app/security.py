"""Host and Origin checks, so only the app's own page can drive the local server.

Binding to 127.0.0.1 keeps other machines out, but not other web pages open in the
same browser. The Host check blocks DNS rebinding and the Origin check blocks
cross-site writes.
"""

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def allows_request(method, headers, port):
    hosts = headers.getlist("host")
    if len(hosts) != 1 or hosts[0].lower() not in {f"{host}:{port}" for host in LOCAL_HOSTS}:
        return False
    if method in SAFE_METHODS:
        return True
    # Browsers always send Origin on a cross-site write; a missing one is a local
    # non-browser client.
    origins = headers.getlist("origin")
    if not origins:
        return True
    return len(origins) == 1 and origins[0].lower() == f"http://{hosts[0].lower()}"


class LocalRequestMiddleware:
    """Pure ASGI, so video streams are not re-buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not allows_request(
            scope["method"], Headers(scope=scope), scope["server"][1]
        ):
            await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
