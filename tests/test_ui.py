import logging

import pytest

from conftest import make_config


def test_queue_log_handler_formats_records():
    import queue

    from ui import QueueLogHandler

    log_queue = queue.Queue()
    handler = QueueLogHandler(log_queue)
    logger = logging.getLogger("qdkp_watcher.ui_test")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        logger.info("hello")
        logger.warning("careful")
        logger.info(
            r"Checking D:\WoW\WTF\Account\NDZL\SavedVariables\QDKP_V2.lua"
        )
    finally:
        logger.removeHandler(handler)

    level1, line1 = log_queue.get_nowait()
    level2, line2 = log_queue.get_nowait()
    level3, line3 = log_queue.get_nowait()
    assert level1 == "INFO"
    assert "hello" in line1
    assert level2 == "WARNING"
    assert "careful" in line2
    assert "NDZL" not in line3
    assert r"Account\***\SavedVariables" in line3


def test_status_mappings_cover_core_statuses():
    from core import WatcherCore
    import inspect

    from ui import STATUS_COLOR, STATUS_TEXT

    source = inspect.getsource(WatcherCore)
    for status in STATUS_TEXT:
        if status == "idle":
            continue
        assert status in source or status == "idle"
    assert set(STATUS_TEXT) == set(STATUS_COLOR)


def test_watcher_app_builds_and_closes(tmp_path, sample_lua_path):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()

    from ui import WatcherApp

    config = make_config(tmp_path, lua_path=str(sample_lua_path))
    try:
        app = WatcherApp(root, config, config_path=str(tmp_path / "config.json"))
        assert app.lua_path_var.get() == str(sample_lua_path)
        assert app.status_text_var.get() == "Idle"
        assert "Lua file OK" in app.path_status_var.get()
        assert app.log_text is not None
        assert app.core is None
    finally:
        root.destroy()


def test_form_config_renames_default_paths_on_watcher_id_change(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()

    from ui import WatcherApp

    config = make_config(
        tmp_path,
        watcher_id="oldhost",
        lua_path=str(tmp_path / "missing.lua"),
        state_file=str(tmp_path / "appdata" / "QDKP_lua_watcher" / "state" / "watcher_oldhost.json"),
        log_file=str(tmp_path / "appdata" / "QDKP_lua_watcher" / "logs" / "watcher_oldhost.log"),
    )
    try:
        app = WatcherApp(root, config, config_path=str(tmp_path / "config.json"))
        app.watcher_id_var.set("Armi")
        new_config = app._form_config()
        assert new_config.watcher_id == "Armi"
        assert new_config.state_file.endswith("watcher_Armi.json")
        assert new_config.log_file.endswith("watcher_Armi.log")
    finally:
        root.destroy()
