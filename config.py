import json
import os
import socket
import sys
import tempfile
from dataclasses import asdict, dataclass, fields

APP_NAME = "QDKP_lua_watcher"

ENV_KEYS = {
    "watcher_id": "WATCHER_ID",
    "lua_path": "QDKP_LUA_PATH",
    "api_url": "QDKP_API_URL",
    "api_token": "QDKP_API_TOKEN",
    "server": "QDKP_SERVER",
    "guild": "QDKP_GUILD",
    "account": "QDKP_ACCOUNT",
    "poll_interval_seconds": "POLL_INTERVAL_SECONDS",
    "debounce_seconds": "DEBOUNCE_SECONDS",
    "state_file": "STATE_FILE",
    "log_file": "LOG_FILE",
    "bootstrap_mode": "BOOTSTRAP_MODE",
    "http_timeout_seconds": "HTTP_TIMEOUT_SECONDS",
    "max_retries": "MAX_RETRIES",
}

FLOAT_KEYS = {"poll_interval_seconds", "debounce_seconds", "http_timeout_seconds"}
INT_KEYS = {"max_retries"}


def get_app_data_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config"
        )
    return os.path.join(base, APP_NAME)


def get_config_path():
    override = os.getenv("QDKP_WATCHER_CONFIG")
    if override and override.strip():
        return override.strip()
    return os.path.join(get_app_data_dir(), "config.json")


def default_state_file(watcher_id, app_dir=None):
    app_dir = app_dir or get_app_data_dir()
    return os.path.join(app_dir, "state", f"watcher_{watcher_id}.json")


def default_log_file(watcher_id, app_dir=None):
    app_dir = app_dir or get_app_data_dir()
    return os.path.join(app_dir, "logs", f"watcher_{watcher_id}.log")


def _default_watcher_id():
    try:
        return socket.gethostname() or "watcher"
    except OSError:
        return "watcher"


@dataclass
class WatcherConfig:
    watcher_id: str = ""
    lua_path: str = ""
    api_url: str = ""
    api_token: str = ""
    server: str = "Icecrown"
    guild: str = "Wyszczekani"
    account: str = ""
    poll_interval_seconds: float = 2.0
    debounce_seconds: float = 1.5
    state_file: str = ""
    log_file: str = ""
    bootstrap_mode: str = "skip"
    http_timeout_seconds: float = 10.0
    max_retries: int = 5

    def to_dict(self, include_token=True):
        data = asdict(self)
        if not include_token:
            data["api_token"] = "***" if self.api_token else ""
        return data


def _parse_bool_word(value):
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def _coerce(key, value):
    if key in FLOAT_KEYS:
        return float(value)
    if key in INT_KEYS:
        return int(value)
    return str(value).strip() if isinstance(value, str) else value


def load_config(config_path=None, env=None):
    env = env if env is not None else os.environ
    if env is os.environ:
        _load_dotenv_optional()

    path = config_path or get_config_path()
    raw = {}
    if path and os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f) or {}

    valid_keys = {f.name for f in fields(WatcherConfig)}
    values = {k: v for k, v in raw.items() if k in valid_keys}

    for key, env_name in ENV_KEYS.items():
        env_value = env.get(env_name)
        if env_value is None:
            continue
        env_value = str(env_value).strip()
        if not env_value:
            continue
        try:
            values[key] = _coerce(key, env_value)
        except (TypeError, ValueError):
            continue

    if not values.get("watcher_id"):
        values["watcher_id"] = _default_watcher_id()

    config = WatcherConfig(**{k: v for k, v in values.items() if k in valid_keys})
    if not config.watcher_id:
        config.watcher_id = _default_watcher_id()

    app_dir = get_app_data_dir()
    if not config.state_file:
        config.state_file = default_state_file(config.watcher_id, app_dir)
    if not config.log_file:
        config.log_file = default_log_file(config.watcher_id, app_dir)
    _align_default_paths(config, app_dir)
    return config


def _align_default_paths(config, app_dir):
    """Keep default state/log file names in sync when WATCHER_ID changes."""
    expected_state = default_state_file(config.watcher_id, app_dir)
    state_dir = os.path.dirname(os.path.abspath(expected_state))
    actual_state_dir = os.path.dirname(os.path.abspath(config.state_file))
    state_base = os.path.basename(config.state_file)
    if (
        actual_state_dir.lower() == state_dir.lower()
        and state_base.startswith("watcher_")
        and state_base.endswith(".json")
        and os.path.abspath(config.state_file).lower() != os.path.abspath(expected_state).lower()
    ):
        config.state_file = expected_state

    expected_log = default_log_file(config.watcher_id, app_dir)
    log_dir = os.path.dirname(os.path.abspath(expected_log))
    actual_log_dir = os.path.dirname(os.path.abspath(config.log_file))
    log_base = os.path.basename(config.log_file)
    if (
        actual_log_dir.lower() == log_dir.lower()
        and log_base.startswith("watcher_")
        and log_base.endswith(".log")
        and os.path.abspath(config.log_file).lower() != os.path.abspath(expected_log).lower()
    ):
        config.log_file = expected_log


def save_config(config, config_path=None, include_token=True):
    path = config_path or get_config_path()
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    data = config.to_dict(include_token=include_token)
    fd, tmp_path = tempfile.mkstemp(prefix="config_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return path


def _load_dotenv_optional():
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    candidates = [
        os.path.join(os.getcwd(), ".env"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            load_dotenv(candidate, override=False)
