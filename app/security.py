"""Host and Origin checks, so only the app's own page can drive the local server.

Binding to 127.0.0.1 keeps other machines out, but not other web pages open in the
same browser. The Host check blocks DNS rebinding and the Origin check blocks
cross-site writes. Plain ASGI with no imports, so video streams are not
re-buffered and the unit suite can test it without the server packages.
"""

LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def allows_request(method, headers, port):
    """headers is the ASGI list of (name, value) byte pairs, names lowercased."""
    hosts = [value.decode("latin-1").lower() for name, value in headers if name == b"host"]
    if len(hosts) != 1 or hosts[0] not in {f"{host}:{port}" for host in LOCAL_HOSTS}:
        return False
    if method in SAFE_METHODS:
        return True
    # Browsers always send Origin on a cross-site write; a missing one is a local
    # non-browser client.
    origins = [value.decode("latin-1").lower() for name, value in headers if name == b"origin"]
    return not origins or origins == [f"http://{hosts[0]}"]


class LocalRequestMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not allows_request(
            scope["method"], scope["headers"], scope["server"][1]
        ):
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"Forbidden"})
            return
        await self.app(scope, receive, send)
