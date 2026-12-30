import json
import logging
import time
import urllib.error
import urllib.request

logger = logging.getLogger("qdkp_watcher.api_client")


class ApiClientError(Exception):
    def __init__(self, message, status_code=None, retryable=False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class ApiClient:
    def __init__(
        self,
        base_url,
        token=None,
        timeout=10.0,
        max_retries=5,
        backoff_base=1.0,
        sleep=None,
    ):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.token = (token or "").strip()
        self.timeout = float(timeout or 10.0)
        self.max_retries = max(1, int(max_retries or 1))
        self.backoff_base = float(backoff_base or 1.0)
        self._sleep = sleep or time.sleep

    def post_sync(self, payload):
        return self._request(
            "POST", "/api/v1/dkp/sync", payload=payload, auth=True, retry=True
        )

    def health(self):
        return self._request("GET", "/api/v1/health", retry=False)

    def test_connection(self):
        if not self.base_url:
            return False, "API URL is not configured."
        try:
            self.health()
        except ApiClientError as exc:
            return False, f"Server unreachable: {exc}"

        if not self.token:
            return False, "Server is reachable, but API token is missing."

        try:
            self._request(
                "GET", "/api/v1/dkp/loot/recent?limit=1", auth=True, retry=False
            )
        except ApiClientError as exc:
            if exc.status_code == 401:
                return False, "Connection OK, but token was rejected (401)."
            if exc.status_code == 404:
                return True, "Connection OK (authenticated endpoint not available)."
            return False, f"Connection failed: {exc}"
        return True, "Connection OK - server reachable and token accepted."

    def _request(self, method, path, payload=None, auth=True, retry=True):
        if not self.base_url:
            raise ApiClientError("API URL is not configured", retryable=False)

        url = self.base_url + path
        attempts = self.max_retries if retry else 1
        last_error = None

        for attempt in range(1, attempts + 1):
            try:
                status, body = self._do_request(url, method, payload, auth)
            except ApiClientError as exc:
                last_error = exc
                if not exc.retryable or attempt == attempts:
                    raise
            except Exception as exc:
                last_error = ApiClientError(
                    f"Network error: {exc}", retryable=True
                )
                if attempt == attempts:
                    raise last_error from exc
            else:
                if 200 <= status < 300:
                    return body
                message = self._error_message(status, body)
                retryable = status in (408, 429) or 500 <= status < 600
                last_error = ApiClientError(
                    f"HTTP {status}: {message}",
                    status_code=status,
                    retryable=retryable,
                )
                if not retryable or attempt == attempts:
                    raise last_error

            delay = min(60.0, self.backoff_base * (2 ** (attempt - 1)))
            logger.warning(
                "API request failed (%s), retrying in %.1fs (attempt %d/%d)",
                last_error,
                delay,
                attempt,
                attempts,
            )
            self._sleep(delay)

        raise last_error

    def _do_request(self, url, method, payload, auth):
        data = None
        headers = {
            "Accept": "application/json",
            "User-Agent": "QDKP_lua_watcher/1.0",
        }
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.getcode()
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except Exception:
                raw = ""
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiClientError(f"Network error: {exc}", retryable=True) from exc

        body = None
        if raw:
            try:
                body = json.loads(raw)
            except ValueError:
                body = raw
        return status, body

    @staticmethod
    def _error_message(status, body):
        if isinstance(body, dict):
            if body.get("error"):
                return str(body["error"])
            if body.get("detail"):
                return str(body["detail"])
        if isinstance(body, str) and body.strip():
            return body.strip()[:200]
        return "request failed"
