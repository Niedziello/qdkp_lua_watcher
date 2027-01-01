import json
import shutil
import threading
import time

import pytest

from conftest import SAMPLE_LUA, make_config


@pytest.fixture(scope="module")
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _close_app(app, root):
    app._closed = True
    for child in root.winfo_children():
        child.destroy()


def _make_wow_tree(base, accounts=("NDZL",)):
    retail = base / "_retail_"
    retail.mkdir(parents=True)
    wow_exe = retail / "Wow.exe"
    wow_exe.write_bytes(b"")
    lua_files = []
    for account in accounts:
        saved = retail / "WTF" / "Account" / account / "SavedVariables"
        saved.mkdir(parents=True)
        lua = saved / "QDKP_V2.lua"
        shutil.copyfile(SAMPLE_LUA, lua)
        lua_files.append(lua)
    return wow_exe, lua_files


class _FakeProc:
    """Stand-in for a running WoW process."""

    def __init__(self):
        self._released = threading.Event()

    def poll(self):
        return None

    def wait(self, timeout=None):
        self._released.wait(10)
        return 0


# ---------------------------------------------------------------- pure logic


def test_launcher_config_round_trip(tmp_path):
    import launcher

    path = tmp_path / "launcher.json"
    config = launcher.LauncherConfig(
        wow_exe=r"D:\WoW\_retail_\Wow.exe",
        lua_path=r"D:\WoW\_retail_\WTF\Account\NDZL\SavedVariables\QDKP_V2.lua",
        auto_start_watcher=False,
        stop_watcher_after_exit=False,
    )
    launcher.save_launcher_config(config, str(path))

    loaded = launcher.load_launcher_config(str(path))
    assert loaded == config
    assert launcher.load_launcher_config(str(tmp_path / "missing.json")) == launcher.LauncherConfig()


def test_launcher_config_tolerates_bad_file(tmp_path):
    import launcher

    path = tmp_path / "launcher.json"
    path.write_text("{not json", encoding="utf-8")
    assert launcher.load_launcher_config(str(path)) == launcher.LauncherConfig()

    path.write_text(
        json.dumps({"wow_exe": "  C:\\WoW\\Wow.exe  ", "unknown": 1}), encoding="utf-8"
    )
    loaded = launcher.load_launcher_config(str(path))
    assert loaded.wow_exe == r"C:\WoW\Wow.exe"
    assert loaded.auto_start_watcher is True


def test_find_wow_exe_and_lua_files(tmp_path):
    import launcher

    wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("NDZL", "Alt"))

    assert launcher.find_wow_exe(str(tmp_path)) == str(wow_exe)
    assert launcher.find_wow_exe(str(tmp_path / "_retail_")) == str(wow_exe)
    assert launcher.find_wow_exe(str(wow_exe)) == str(wow_exe)
    assert launcher.find_wow_exe(str(tmp_path / "nope")) is None
    assert launcher.find_wow_exe("") is None

    found = launcher.find_lua_files(str(wow_exe))
    assert sorted(found) == sorted(str(path) for path in lua_files)
    assert launcher.find_lua_files(str(tmp_path / "nope")) == []


def test_account_from_lua_path(tmp_path):
    import launcher

    assert (
        launcher.account_from_lua_path(
            r"D:\WoW\_retail_\WTF\Account\NDZL\SavedVariables\QDKP_V2.lua"
        )
        == "NDZL"
    )
    assert launcher.account_from_lua_path(r"D:\WoW\QDKP_V2.lua") == ""
    assert launcher.account_from_lua_path("") == ""


def test_format_duration():
    import launcher

    assert launcher.format_duration(0) == "0s"
    assert launcher.format_duration(59.9) == "59s"
    assert launcher.format_duration(65) == "1m 05s"
    assert launcher.format_duration(3720) == "1h 02m"


def test_detect_wow_installations_returns_list():
    import launcher

    assert isinstance(launcher.detect_wow_installations(), list)


def test_watcher_status_mappings_cover_core_statuses():
    import inspect

    from core import WatcherCore
    from launcher import WATCHER_STATUS_COLOR, WATCHER_STATUS_TEXT

    source = inspect.getsource(WatcherCore)
    for status in WATCHER_STATUS_TEXT:
        if status == "idle":
            continue
        assert status in source
    assert set(WATCHER_STATUS_TEXT) == set(WATCHER_STATUS_COLOR)


# ---------------------------------------------------------------- UI


def test_launcher_app_builds_and_autodetects_lua(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    wow_exe, lua_files = _make_wow_tree(tmp_path)
    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        assert app.wow_path_var.get() == ""
        assert app.watcher_status_var.get() == "Stopped"

        app.wow_path_var.set(str(wow_exe))
        app._autofill_lua_from_wow()
        assert app.lua_path_var.get() == str(lua_files[0])
        assert "detected" in app.lua_hint_var.get().lower()
    finally:
        _close_app(app, tk_root)


def test_launcher_detect_cycles_accounts(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("Alt", "NDZL"))
    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        app.wow_path_var.set(str(wow_exe))
        app.lua_path_var.set("")
        assert app._detect_lua() is True
        first = app.lua_path_var.get()
        assert app._detect_lua() is True
        second = app.lua_path_var.get()
        assert {first, second} == {str(path) for path in lua_files}
        assert "click Detect" in app.lua_hint_var.get()
    finally:
        _close_app(app, tk_root)


def test_start_watcher_reports_missing_configuration(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        errors = app._start_watcher()
        assert errors
        assert any("API URL" in error for error in errors)
        assert app.core is None
        assert app._watcher_running() is False
    finally:
        _close_app(app, tk_root)


def test_launch_starts_wow_and_watcher(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import config as config_module
    import launcher

    wow_exe, _lua_files = _make_wow_tree(tmp_path, accounts=("NDZL",))
    watcher_config = make_config(
        tmp_path,
        lua_path="",
        api_url="http://127.0.0.1:9",
        api_token="secret-token",
        state_file=str(tmp_path / "state.json"),
        log_file=str(tmp_path / "logs" / "watcher.log"),
        debounce_seconds=0.05,
        poll_interval_seconds=0.05,
    )
    watcher_config_path = tmp_path / "config.json"
    config_module.save_config(watcher_config, str(watcher_config_path))

    fake_proc = _FakeProc()
    launched = []
    monkeypatch.setattr(
        launcher, "launch_wow", lambda exe: launched.append(exe) or fake_proc
    )

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(watcher_config_path),
    )
    try:
        app.wow_path_var.set(str(wow_exe))
        app.lua_path_var.set("")
        app._autofill_lua_from_wow()
        assert app.lua_path_var.get().endswith("QDKP_V2.lua")

        app._launch()

        assert launched == [str(wow_exe)]
        assert app._wow_is_running()
        assert app._watcher_running()
        assert app.watcher_config.account == "NDZL"
        assert app.watcher_config.lua_path == app.lua_path_var.get()

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and app.core.status != "watching":
            time.sleep(0.05)
        assert app.core.status == "watching"

        saved = json.loads(watcher_config_path.read_text(encoding="utf-8"))
        assert saved["account"] == "NDZL"

        app._stop_watcher()
        assert app._watcher_running() is False
    finally:
        _close_app(app, tk_root)
