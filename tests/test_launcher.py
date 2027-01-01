import json
import os
import shutil
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from conftest import SAMPLE_LUA, make_config


class _FakeTray:
    """Stand-in for tray.TrayController that records what the launcher asks of it."""

    def __init__(self, on_show=None, on_launch=None, on_exit=None, icon_path=None, title=""):
        self.on_show = on_show
        self.on_launch = on_launch
        self.on_exit = on_exit
        self.icon_path = icon_path
        self.title = title
        self.titles = [title]
        self.notifications = []
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True
        return True

    def set_title(self, title):
        self.title = title
        self.titles.append(title)

    def notify(self, message, title=None):
        self.notifications.append((message, title))

    def stop(self):
        self.stopped = True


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
    core_statuses = set(WATCHER_STATUS_TEXT) - {"partial", "no data"}
    for status in core_statuses:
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
        assert "watched automatically" in app.lua_summary_var.get().lower()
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
        app.watch_all_var.set(False)
        app._apply_lua_mode()
        app.wow_path_var.set(str(wow_exe))
        app.lua_path_var.set("")
        assert app._detect_lua() is True
        first = app.lua_path_var.get()
        assert app._detect_lua() is True
        second = app.lua_path_var.get()
        assert {first, second} == {str(path) for path in lua_files}
        assert "single file" in app.lua_summary_var.get().lower()
    finally:
        _close_app(app, tk_root)


def test_launcher_watch_all_lists_every_account(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("Alt", "NDZL"))
    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        assert app.watch_all_var.get() is True
        assert app.lua_entry.cget("state") == "disabled"

        app.wow_path_var.set(str(wow_exe))
        app._autofill_lua_from_wow()
        summary = app.lua_summary_var.get()
        assert "Alt" in summary and "NDZL" in summary
        shown = app.lua_paths_var.get()
        for path in lua_files:
            assert str(path) in shown
        assert "Alt  \u00b7  " in shown
        assert "2 QDKP_V2.lua files" in app.watch_all_text_var.get()
        assert app._watched_lua_paths() == [str(path) for path in lua_files]

        app.watch_all_var.set(False)
        app._apply_lua_mode()
        assert app.lua_entry.cget("state") == "normal"
        assert app._watched_lua_paths() == [app.lua_path_var.get()]
    finally:
        _close_app(app, tk_root)


def test_lua_paths_are_hidden_by_default(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        assert app._advanced_visible is False
        assert app.advanced_frame.winfo_manager() == ""

        app._toggle_advanced()
        assert app._advanced_visible is True
        assert app.advanced_frame.winfo_manager() == "grid"

        app._toggle_advanced()
        assert app._advanced_visible is False
        assert app.advanced_frame.winfo_manager() == ""
    finally:
        _close_app(app, tk_root)


def test_wtf_folder_override_finds_accounts(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    _wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("Alt", "NDZL"))
    wtf = tmp_path / "_retail_" / "WTF"
    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        app.lua_source_var.set(str(wtf))
        app._autofill_lua_from_wow()
        assert app._lua_candidates() == [str(path) for path in lua_files]
        assert "2 accounts found" in app.lua_summary_var.get()
        assert app._watched_lua_paths() == [str(path) for path in lua_files]

        app.lua_source_var.set(str(tmp_path / "nowhere"))
        app._lua_cache = ("", [])
        app._apply_lua_mode()
        assert app._watched_lua_paths() == [app.lua_path_var.get()]
        assert "no qdkp_v2.lua found" in app.lua_summary_var.get().lower()
        assert app.lua_paths_var.get() == ""

        app.lua_source_var.set(str(lua_files[0].parent))
        app._lua_cache = ("", [])
        assert app._lua_candidates() == [str(lua_files[0])]
        assert app._lua_cache[0] == str(lua_files[0].parent)

        app._clear_wtf_source()
        assert app.lua_source_var.get() == ""
        assert app._lua_candidates() == []
    finally:
        _close_app(app, tk_root)


def test_find_lua_files_accepts_wtf_shapes(tmp_path):
    import launcher

    _wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("Alt", "NDZL"))
    retail = tmp_path / "_retail_"

    assert launcher.find_lua_files(str(retail / "WTF")) == [
        str(path) for path in lua_files
    ]
    assert launcher.find_lua_files(str(retail / "WTF" / "Account" / "Alt" / "SavedVariables")) == [
        str(lua_files[0])
    ]
    assert launcher.find_lua_files(str(lua_files[1])) == [str(lua_files[1])]
    assert launcher.find_lua_files(str(retail)) == [str(path) for path in lua_files]


def test_start_watcher_reports_missing_configuration(
    tmp_path, monkeypatch, tk_root, sample_lua_path
):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
    )
    try:
        app.watch_all_var.set(False)
        app._apply_lua_mode()
        assert app._start_watcher() == ["Lua file path is required."]

        app.lua_path_var.set(str(sample_lua_path))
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


def test_launch_watches_every_account_file(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import config as config_module
    import launcher

    wow_exe, lua_files = _make_wow_tree(tmp_path, accounts=("Alt", "NDZL"))
    watcher_config = make_config(
        tmp_path,
        lua_path="",
        account="",
        api_url="http://127.0.0.1:9",
        api_token="secret-token",
        state_file=str(tmp_path / "state" / "watcher_host.json"),
        log_file=str(tmp_path / "logs" / "watcher.log"),
        debounce_seconds=0.05,
        poll_interval_seconds=0.05,
    )
    watcher_config_path = tmp_path / "config.json"
    config_module.save_config(watcher_config, str(watcher_config_path))

    fake_proc = _FakeProc()
    monkeypatch.setattr(launcher, "launch_wow", lambda exe: fake_proc)

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(watcher_config_path),
    )
    try:
        app.wow_path_var.set(str(wow_exe))
        app._launch()

        members = app.core.members
        assert [core.config.account for _label, core in members] == ["Alt", "NDZL"]
        assert [core.config.lua_path for _label, core in members] == [
            str(path) for path in lua_files
        ]
        state_files = {core.config.state_file for _label, core in members}
        assert len(state_files) == 2
        assert all("__" in os.path.basename(path) for path in state_files)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not all(
            os.path.isfile(path) for path in state_files
        ):
            time.sleep(0.05)
        assert all(os.path.isfile(path) for path in state_files)

        app._poll()
        assert "2 accounts" in app.watcher_status_var.get()
        assert "Alt:" in app.watcher_details_var.get()
        assert "NDZL:" in app.watcher_details_var.get()

        app._stop_watcher()
        assert app._watcher_running() is False
    finally:
        _close_app(app, tk_root)


def _write_guild_lua(path, guild_key):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'QDKP2_Data = {\n'
        '  ["StoreVers"] = 20550,\n'
        f'  ["{guild_key}"] = {{ ["note"] = {{ ["Drwal"] = {{ 300, 170, 12.5 }} }}, ["log"] = {{}} }},\n'
        '}\n',
        encoding="utf-8",
    )
    return path


def _group_for(tmp_path, guild, lua_paths, fake_api):
    from account_watcher import AccountWatcherGroup
    from core import WatcherCore

    config = make_config(
        tmp_path,
        lua_path="",
        account="",
        server="Icecrown",
        guild=guild,
        state_file=str(tmp_path / "state" / "watcher_host.json"),
        log_file=str(tmp_path / "watcher.log"),
        debounce_seconds=0.05,
        poll_interval_seconds=0.05,
    )
    return AccountWatcherGroup(
        config,
        [str(path) for path in lua_paths],
        core_factory=lambda cfg: WatcherCore(cfg, api_client=fake_api),
    )


def _wait_until(predicate, timeout=5.0):
    """Poll ``predicate`` until it is true or the timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return bool(predicate())


def test_group_with_other_guild_accounts_stays_green(tmp_path, fake_api):
    files = [
        _write_guild_lua(
            tmp_path / "WTF" / "Account" / account / "SavedVariables" / "QDKP_V2.lua",
            guild_key,
        )
        for account, guild_key in (
            ("NDZL", "Icecrown-Wyszczekani"),
            ("Alt", "Icecrown-Wanna Head"),
            ("Bank", "Icecrown-Other"),
        )
    ]
    group = _group_for(tmp_path, "Wyszczekani", files, fake_api)

    group.start()
    try:
        assert _wait_until(
            lambda: dict(group.member_statuses())
            == {"NDZL": "watching", "Alt": "no data", "Bank": "no data"}
        )
        assert group.status == "watching"
        assert group.skipped_accounts == ["Alt", "Bank"]
        assert group.last_error is None
    finally:
        group.stop()


def test_group_with_only_other_guild_accounts_is_no_data(tmp_path, fake_api):
    files = [
        _write_guild_lua(
            tmp_path / "WTF" / "Account" / account / "SavedVariables" / "QDKP_V2.lua",
            "Icecrown-Other",
        )
        for account in ("Alt", "Bank")
    ]
    group = _group_for(tmp_path, "Wyszczekani", files, fake_api)

    group.start()
    try:
        assert _wait_until(lambda: group.status == "no data")
        assert group.skipped_accounts == ["Alt", "Bank"]
        assert group.last_error is None
    finally:
        group.stop()


def test_group_reports_partial_when_one_account_errors(tmp_path, fake_api, monkeypatch):
    from core import WatcherCore

    files = [
        _write_guild_lua(
            tmp_path / "WTF" / "Account" / account / "SavedVariables" / "QDKP_V2.lua",
            "Icecrown-Wyszczekani",
        )
        for account in ("Alt", "NDZL")
    ]
    group = _group_for(tmp_path, "Wyszczekani", files, fake_api)

    real_run_once = WatcherCore.run_once

    def flaky_run_once(self, *args, **kwargs):
        if self.config.account == "Alt":
            self.last_error = "Cannot read Lua file: access denied"
            return {"status": "error", "message": self.last_error}
        return real_run_once(self, *args, **kwargs)

    monkeypatch.setattr(WatcherCore, "run_once", flaky_run_once)

    group.start()
    try:
        assert _wait_until(lambda: group.status == "partial")
        assert group.skipped_accounts == []
        assert "Alt: Cannot read Lua file" in (group.last_error or "")
    finally:
        group.stop()


def test_group_reports_error_when_no_account_works(tmp_path, fake_api, monkeypatch):
    from core import WatcherCore

    files = [
        _write_guild_lua(
            tmp_path / "WTF" / "Account" / account / "SavedVariables" / "QDKP_V2.lua",
            "Icecrown-Wyszczekani",
        )
        for account in ("Alt", "NDZL")
    ]
    group = _group_for(tmp_path, "Wyszczekani", files, fake_api)

    def failing_run_once(self, *args, **kwargs):
        self.last_error = "Cannot read Lua file: access denied"
        return {"status": "error", "message": self.last_error}

    monkeypatch.setattr(WatcherCore, "run_once", failing_run_once)

    group.start()
    try:
        assert _wait_until(lambda: group.status == "error")
        assert group.skipped_accounts == []
    finally:
        group.stop()


def test_launcher_shows_green_with_skipped_accounts(tmp_path, monkeypatch, tk_root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import config as config_module
    import launcher

    retail = tmp_path / "World of Warcraft" / "_retail_"
    retail.mkdir(parents=True)
    wow_exe = retail / "Wow.exe"
    wow_exe.write_bytes(b"")
    for account, guild_key in (
        ("NDZL", "Icecrown-Wyszczekani"),
        ("Alt", "Icecrown-Other"),
    ):
        _write_guild_lua(
            retail / "WTF" / "Account" / account / "SavedVariables" / "QDKP_V2.lua",
            guild_key,
        )

    watcher_config = make_config(
        tmp_path,
        lua_path="",
        account="",
        server="Icecrown",
        guild="Wyszczekani",
        api_url="http://127.0.0.1:9",
        api_token="secret-token",
        state_file=str(tmp_path / "state" / "watcher_host.json"),
        log_file=str(tmp_path / "logs" / "watcher.log"),
        debounce_seconds=0.05,
        poll_interval_seconds=0.05,
    )
    watcher_config_path = tmp_path / "config.json"
    config_module.save_config(watcher_config, str(watcher_config_path))

    app = launcher.LauncherApp(
        tk_root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(watcher_config_path),
    )
    try:
        app.wow_path_var.set(str(wow_exe))
        app._autofill_lua_from_wow()
        assert app._start_watcher() == []
        assert _wait_until(
            lambda: app.core.status == "watching"
            and app.core.skipped_accounts == ["Alt"]
        )

        app._poll()
        assert app.watcher_status_var.get() == "Watching (1 of 2 accounts)"
        assert app.watcher_details_var.get().count("No QDKP data") >= 1
        details = app.watcher_details_var.get()
        assert "Alt: No QDKP data" in details
        assert "NDZL: Watching" in details
        assert "Skipped (no QDKP data for this guild): Alt" in details
        assert "Error:" not in details
        assert launcher.WATCHER_STATUS_COLOR["watching"] == launcher.GREEN
        assert launcher.WATCHER_STATUS_COLOR[app.core.status] == launcher.GREEN
    finally:
        app._stop_watcher()
        _close_app(app, tk_root)


def test_account_group_aggregates_status(tmp_path, fake_api):
    from account_watcher import AccountWatcherGroup
    from core import WatcherCore

    from conftest import SAMPLE_LUA

    files = []
    for account in ("Alt", "NDZL"):
        saved = tmp_path / "WTF" / "Account" / account / "SavedVariables"
        saved.mkdir(parents=True)
        target = saved / "QDKP_V2.lua"
        target.write_text(SAMPLE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
        files.append(str(target))

    config = make_config(
        tmp_path,
        lua_path="",
        account="",
        state_file=str(tmp_path / "state" / "watcher_host.json"),
        log_file=str(tmp_path / "watcher.log"),
        debounce_seconds=0.05,
        poll_interval_seconds=0.05,
    )
    group = AccountWatcherGroup(
        config, files, core_factory=lambda cfg: WatcherCore(cfg, api_client=fake_api)
    )

    single = AccountWatcherGroup(
        config, files[:1], core_factory=lambda cfg: WatcherCore(cfg, api_client=fake_api)
    )
    assert single.members[0][1].config.state_file == config.state_file
    assert single.members[0][1].config.account == "Alt"

    assert group.status == "idle"
    assert [label for label, _core in group.members] == ["Alt", "NDZL"]

    group.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and group.status != "watching":
            time.sleep(0.05)
        assert group.status == "watching"
        assert group.is_running
        assert not group.last_error
        assert len({core.config.state_file for _l, core in group.members}) == 2
    finally:
        group.stop()
    assert group.status == "idle"
    assert group.is_running is False


# ---------------------------------------------------------------- system tray


def _tray_app(tmp_path, monkeypatch, root):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import launcher

    trays = []

    def factory(**kwargs):
        tray = _FakeTray(**kwargs)
        trays.append(tray)
        return tray

    app = launcher.LauncherApp(
        root,
        launcher_config_path=str(tmp_path / "launcher.json"),
        watcher_config_path=str(tmp_path / "config.json"),
        tray_factory=factory,
    )
    return launcher, app, trays


def test_minimize_to_tray_hides_window_and_restores(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    tk_root.deiconify()
    tk_root.update()
    try:
        assert app.minimize_to_tray_var.get() is True
        assert app.start_tray_if_enabled() is True
        assert len(trays) == 1
        tray = trays[0]
        assert tray.started is True
        assert tray.icon_path.endswith("QDKP_wow_launcher.ico")

        app._hide_to_tray()
        assert app._hidden_in_tray is True
        assert tk_root.state() == "withdrawn"
        assert tray.notifications

        tray.on_show()
        tk_root.update()
        assert app._hidden_in_tray is False
        assert tk_root.state() == "normal"
    finally:
        app._stop_tray()
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_unchecking_minimize_to_tray_stops_the_icon(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    try:
        app.start_tray_if_enabled()
        tray = trays[0]

        app.minimize_to_tray_var.set(False)
        app._on_minimize_to_tray_toggled()

        assert tray.stopped is True
        assert app._tray is None
        assert app.start_tray_if_enabled() is False

        app._hide_to_tray()
        assert app._hidden_in_tray is False

        saved = json.loads((tmp_path / "launcher.json").read_text(encoding="utf-8"))
        assert saved["minimize_to_tray"] is False
    finally:
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_minimizing_the_window_goes_to_tray(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    try:
        monkeypatch.setattr(tk_root, "state", lambda *args: "iconic")
        app._on_window_unmap(SimpleNamespace(widget=tk_root))
        tk_root.update()
        assert app._hidden_in_tray is True
        assert trays and trays[0].started is True
    finally:
        app._stop_tray()
        monkeypatch.undo()
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_unmap_without_tray_setting_does_nothing(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    try:
        app.minimize_to_tray_var.set(False)
        monkeypatch.setattr(tk_root, "state", lambda *args: "iconic")
        app._on_window_unmap(SimpleNamespace(widget=tk_root))
        tk_root.update()
        assert app._hidden_in_tray is False
        assert trays == []
    finally:
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_tray_menu_callbacks_reach_the_launcher(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    try:
        app.start_tray_if_enabled()
        tray = trays[0]
        launched = []
        monkeypatch.setattr(app, "_launch", lambda: launched.append(True))

        tray.on_launch()
        tk_root.update()
        assert launched == [True]

        app._update_watcher_status()
        app._update_tray_title()
        assert tray.titles[-1] == "QDKP WoW Launcher"
    finally:
        app._stop_tray()
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_tray_title_follows_the_watcher_status(tmp_path, monkeypatch, tk_root):
    launcher, app, trays = _tray_app(tmp_path, monkeypatch, tk_root)
    try:
        app.start_tray_if_enabled()
        tray = trays[0]
        monkeypatch.setattr(app, "_watcher_running", lambda: True)
        app.watcher_status_var.set("Watching (2 accounts)")
        app._update_tray_title()
        assert tray.titles[-1] == "QDKP WoW Launcher \u2014 Watching (2 accounts)"
    finally:
        app._stop_tray()
        tk_root.withdraw()
        _close_app(app, tk_root)


def test_launcher_config_keeps_minimize_to_tray_flag(tmp_path):
    import launcher

    default = launcher.LauncherConfig()
    assert default.minimize_to_tray is True
    assert default.to_dict()["minimize_to_tray"] is True

    path = tmp_path / "launcher.json"
    launcher.save_launcher_config(
        launcher.LauncherConfig(minimize_to_tray=False), str(path)
    )
    assert launcher.load_launcher_config(str(path)).minimize_to_tray is False


def test_tray_controller_degrades_without_pystray(monkeypatch):
    import tray

    monkeypatch.setitem(sys.modules, "pystray", None)
    controller = tray.TrayController(on_show=lambda: None)
    assert controller.start() is False
    assert controller.started is False
    controller.set_title("ignored")
    controller.notify("ignored")
    controller.stop()


def test_tray_controller_loads_the_launcher_icon(monkeypatch):
    import tray

    icon_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "assets",
        "QDKP_wow_launcher.ico",
    )
    if not os.path.isfile(icon_path):
        pytest.skip("launcher icon not generated")
    pytest.importorskip("PIL")
    image = tray._load_icon_image(icon_path)
    assert image.mode == "RGBA"
    assert max(image.size) <= tray.ICON_SIZE
