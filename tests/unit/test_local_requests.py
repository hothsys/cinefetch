"""Only the app's own page may drive the local server."""

import asyncio

from app.security import LocalRequestMiddleware

PORT = 8080
LOCAL = f"localhost:{PORT}"


def status(method, host, origin=None):
    """The status the middleware lets through: 200 from the app behind it, or 403."""

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})

    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    scope = {"type": "http", "method": method, "headers": headers, "server": ("127.0.0.1", PORT)}
    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(LocalRequestMiddleware(app)(scope, None, send))
    return sent[0]["status"]


def test_own_page_and_local_clients_are_served():
    assert status("GET", LOCAL) == 200
    assert status("GET", f"127.0.0.1:{PORT}") == 200
    assert status("POST", LOCAL, f"http://{LOCAL}") == 200
    assert status("POST", LOCAL) == 200


def test_foreign_host_is_refused():
    assert status("GET", f"evil.example:{PORT}") == 403
    assert status("GET", "localhost:9999") == 403


def test_foreign_origin_write_is_refused():
    for origin in ("http://evil.example", "null"):
        assert status("POST", LOCAL, origin) == 403
    assert status("DELETE", LOCAL, "http://evil.example") == 403
