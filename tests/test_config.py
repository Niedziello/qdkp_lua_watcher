import json
import os
from pathlib import Path

import pytest

from config import WatcherConfig, load_config, save_config


def test_load_config_defaults_and_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("QDKP_WATCHER_CONFIG", raising=False)

    config = load_config(config_path=str(tmp_path / "missing.json"), env={})

    assert config.watcher_id
    assert config.server == "Icecrown"
    assert config.guild == "Wyszczekani"
    assert config.bootstrap_mode == "skip"
    assert config.poll_interval_seconds == 2.0
    assert config.state_file.endswith(f"watcher_{config.watcher_id}.json")
    assert config.log_file.endswith(f"watcher_{config.watcher_id}.log")


def test_load_config_file_with_env_override(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "watcher_id": "from-file",
                "lua_path": r"D:\WoW\QDKP_V2.lua",
                "api_url": "https://file.example.com",
                "api_token": "file-token",
                "server": "FileServer",
                "guild": "FileGuild",
                "poll_interval_seconds": 3,
            }
        ),
        encoding="utf-8",
    )

    env = {
        "WATCHER_ID": "from-env",
        "QDKP_API_URL": "https://env.example.com",
        "QDKP_GUILD": "EnvGuild",
        "POLL_INTERVAL_SECONDS": "5",
        "MAX_RETRIES": "3",
    }
    config = load_config(config_path=str(path), env=env)

    assert config.watcher_id == "from-env"
    assert config.lua_path == r"D:\WoW\QDKP_V2.lua"
    assert config.api_url == "https://env.example.com"
    assert config.api_token == "file-token"
    assert config.server == "FileServer"
    assert config.guild == "EnvGuild"
    assert config.poll_interval_seconds == 5.0
    assert config.max_retries == 3


def test_load_config_ignores_unknown_and_invalid_env_values(tmp_path):
    env = {
        "POLL_INTERVAL_SECONDS": "not-a-number",
        "HTTP_TIMEOUT_SECONDS": "12.5",
    }
    config = load_config(config_path=str(tmp_path / "missing.json"), env=env)

    assert config.poll_interval_seconds == 2.0
    assert config.http_timeout_seconds == 12.5


def test_load_config_tolerates_utf8_bom(tmp_path):
    path = tmp_path / "config.json"
    content = json.dumps({"watcher_id": "bom-watcher", "server": "Icecrown"})
    path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))

    config = load_config(config_path=str(path), env={})

    assert config.watcher_id == "bom-watcher"


def test_save_config_roundtrip_and_atomic(tmp_path):
    path = tmp_path / "nested" / "config.json"
    config = WatcherConfig(
        watcher_id="pc-ndzl",
        lua_path=r"D:\WoW\QDKP_V2.lua",
        api_url="https://dkp.example.com",
        api_token="super-secret",
        server="Icecrown",
        guild="Wyszczekani",
    )

    saved_path = save_config(config, config_path=str(path))

    assert saved_path == str(path)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert data["watcher_id"] == "pc-ndzl"
    assert data["api_token"] == "super-secret"
    assert data["lua_path"] == r"D:\WoW\QDKP_V2.lua"
    assert not list(path.parent.glob("*.tmp"))

    loaded = load_config(config_path=str(path), env={})
    assert loaded.api_token == "super-secret"
    assert loaded.watcher_id == "pc-ndzl"


def test_load_config_aligns_default_state_and_log_when_watcher_id_changed(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    state_dir = tmp_path / "QDKP_lua_watcher" / "state"
    log_dir = tmp_path / "QDKP_lua_watcher" / "logs"
    state_dir.mkdir(parents=True)
    log_dir.mkdir(parents=True)

    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "watcher_id": "Armi",
                "state_file": str(state_dir / "watcher_OLDHOST.json"),
                "log_file": str(log_dir / "watcher_OLDHOST.log"),
            }
        ),
        encoding="utf-8",
    )

    config = load_config(config_path=str(path), env={})

    assert config.watcher_id == "Armi"
    assert Path(config.state_file).name == "watcher_Armi.json"
    assert Path(config.log_file).name == "watcher_Armi.log"


def test_load_config_keeps_custom_state_and_log_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    custom_state = tmp_path / "custom" / "my_state.json"
    custom_log = tmp_path / "custom" / "my.log"
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "watcher_id": "Armi",
                "state_file": str(custom_state),
                "log_file": str(custom_log),
            }
        ),
        encoding="utf-8",
    )

    config = load_config(config_path=str(path), env={})

    assert config.state_file == str(custom_state)
    assert config.log_file == str(custom_log)


def test_to_dict_masks_token():
    config = WatcherConfig(api_token="secret")
    assert config.to_dict(include_token=False)["api_token"] == "***"
    assert WatcherConfig(api_token="").to_dict(include_token=False)["api_token"] == ""
