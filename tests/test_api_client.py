import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from api_client import ApiClient, ApiClientError


class _Handler(BaseHTTPRequestHandler):
    def _handle(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append(
            {
                "method": self.command,
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
        )
        if self.server.responses:
            status, payload = self.server.responses.pop(0)
        else:
            status, payload = 200, {"status": "ok"}
        data = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *args):
        return


@pytest.fixture
def http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    server.responses = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _base_url(server):
    return f"http://127.0.0.1:{server.server_address[1]}"


def test_post_sync_sends_bearer_and_json(http_server):
    http_server.responses.append((200, {"status": "accepted", "sync_id": "abc"}))
    sleeps = []
    client = ApiClient(
        _base_url(http_server),
        "my-token",
        timeout=3,
        max_retries=2,
        backoff_base=0.01,
        sleep=sleeps.append,
    )

    result = client.post_sync({"sync_id": "abc", "loot_wins": []})

    assert result == {"status": "accepted", "sync_id": "abc"}
    assert sleeps == []
    request = http_server.requests[0]
    assert request["method"] == "POST"
    assert request["path"] == "/api/v1/dkp/sync"
    assert request["headers"]["authorization"] == "Bearer my-token"
    assert request["headers"]["content-type"].startswith("application/json")
    assert json.loads(request["body"]) == {"sync_id": "abc", "loot_wins": []}


def test_post_sync_retries_transient_500(http_server):
    http_server.responses.extend(
        [(500, {"error": "boom"}), (200, {"status": "accepted"})]
    )
    sleeps = []
    client = ApiClient(
        _base_url(http_server),
        "tok",
        timeout=3,
        max_retries=3,
        backoff_base=0.02,
        sleep=sleeps.append,
    )

    result = client.post_sync({"sync_id": "x"})

    assert result["status"] == "accepted"
    assert len(http_server.requests) == 2
    assert sleeps == [0.02]


def test_post_sync_401_is_not_retried(http_server):
    http_server.responses.append((401, {"error": "Unauthorized"}))
    sleeps = []
    client = ApiClient(
        _base_url(http_server),
        "bad",
        timeout=3,
        max_retries=3,
        backoff_base=0.02,
        sleep=sleeps.append,
    )

    with pytest.raises(ApiClientError) as exc_info:
        client.post_sync({"sync_id": "x"})

    assert exc_info.value.status_code == 401
    assert exc_info.value.retryable is False
    assert len(http_server.requests) == 1
    assert sleeps == []


def test_post_sync_422_is_not_retried(http_server):
    http_server.responses.append((422, {"error": "Validation error"}))
    client = ApiClient(
        _base_url(http_server), "tok", timeout=3, max_retries=3, sleep=lambda s: None
    )

    with pytest.raises(ApiClientError) as exc_info:
        client.post_sync({"sync_id": "x"})

    assert exc_info.value.status_code == 422
    assert len(http_server.requests) == 1


def test_post_sync_retries_429_then_gives_up(http_server):
    http_server.responses.extend(
        [(429, {"error": "slow down"}), (429, {"error": "slow down"})]
    )
    sleeps = []
    client = ApiClient(
        _base_url(http_server),
        "tok",
        timeout=3,
        max_retries=2,
        backoff_base=0.01,
        sleep=sleeps.append,
    )

    with pytest.raises(ApiClientError) as exc_info:
        client.post_sync({"sync_id": "x"})

    assert exc_info.value.status_code == 429
    assert len(http_server.requests) == 2
    assert len(sleeps) == 1


def test_network_error_is_retryable():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    free_port = sock.getsockname()[1]
    sock.close()

    sleeps = []
    client = ApiClient(
        f"http://127.0.0.1:{free_port}",
        "tok",
        timeout=1,
        max_retries=2,
        backoff_base=0.01,
        sleep=sleeps.append,
    )

    with pytest.raises(ApiClientError) as exc_info:
        client.post_sync({"sync_id": "x"})

    assert exc_info.value.retryable is True
    assert len(sleeps) == 1


def test_test_connection_success(http_server):
    http_server.responses.extend(
        [(200, {"status": "ok"}), (200, {"items": []})]
    )
    client = ApiClient(_base_url(http_server), "tok", timeout=3)

    ok, message = client.test_connection()

    assert ok is True
    assert "Connection OK" in message
    assert http_server.requests[1]["headers"]["authorization"] == "Bearer tok"


def test_test_connection_rejects_bad_token(http_server):
    http_server.responses.extend(
        [(200, {"status": "ok"}), (401, {"error": "Unauthorized"})]
    )
    client = ApiClient(_base_url(http_server), "bad", timeout=3)

    ok, message = client.test_connection()

    assert ok is False
    assert "401" in message


def test_test_connection_unreachable_or_unconfigured():
    ok, message = ApiClient("", "tok").test_connection()
    assert ok is False
    assert "not configured" in message.lower()

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    free_port = sock.getsockname()[1]
    sock.close()
    ok, message = ApiClient(
        f"http://127.0.0.1:{free_port}", "tok", timeout=1
    ).test_connection()
    assert ok is False
    assert "unreachable" in message.lower()
