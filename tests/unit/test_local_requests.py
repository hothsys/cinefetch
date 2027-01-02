"""Only the app's own page may drive the local server."""

import asyncio

from app.main import app

PORT = 8080


def status(method, path, host, origin=None):
    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", PORT),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent[0]["status"]


def test_own_page_and_local_clients_are_served():
    assert status("GET", "/api/health", f"localhost:{PORT}") == 200
    assert status("GET", "/api/health", f"127.0.0.1:{PORT}") == 200
    origin = f"http://localhost:{PORT}"
    assert status("POST", "/api/import/none/cancel", f"localhost:{PORT}", origin) != 403


def test_foreign_host_is_refused():
    assert status("GET", "/api/health", f"evil.example:{PORT}") == 403
    assert status("GET", "/api/health", "localhost:9999") == 403


def test_foreign_origin_write_is_refused():
    for origin in ("http://evil.example", "null"):
        assert status("POST", "/api/clear-cache", f"localhost:{PORT}", origin) == 403
