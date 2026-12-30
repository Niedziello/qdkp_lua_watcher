import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLE_LUA = FIXTURES / "qdkp_sample.lua"


class FakeApiClient:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.fail_message = "server down"
        self.connection_result = (True, "Connection OK")

    def post_sync(self, payload):
        self.calls.append(payload)
        if self.fail:
            from api_client import ApiClientError

            raise ApiClientError(self.fail_message, retryable=True)
        return {"status": "accepted", "sync_id": payload.get("sync_id")}

    def test_connection(self):
        return self.connection_result


def make_config(tmp_path, **overrides):
    from config import WatcherConfig

    values = dict(
        watcher_id="test-watcher",
        lua_path=str(tmp_path / "QDKP_V2.lua"),
        api_url="https://dkp.example.com",
        api_token="secret-token",
        server="Icecrown",
        guild="Wyszczekani",
        account="NDZL",
        poll_interval_seconds=0.05,
        debounce_seconds=0.05,
        state_file=str(tmp_path / "state.json"),
        log_file=str(tmp_path / "watcher.log"),
        bootstrap_mode="skip",
        http_timeout_seconds=5.0,
        max_retries=2,
    )
    values.update(overrides)
    return WatcherConfig(**values)


@pytest.fixture
def sample_lua_path(tmp_path):
    target = tmp_path / "QDKP_V2.lua"
    shutil.copyfile(SAMPLE_LUA, target)
    return target


@pytest.fixture
def fake_api():
    return FakeApiClient()


@pytest.fixture
def core(sample_lua_path, tmp_path, fake_api):
    from core import WatcherCore

    config = make_config(tmp_path, lua_path=str(sample_lua_path))
    return WatcherCore(config, api_client=fake_api)
