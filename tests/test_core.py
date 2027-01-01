import time

import pytest

from conftest import make_config
from core import WatcherCore
from file_watcher import sha256_file


def append_lua(path, extra):
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n" + extra + "\n")


NEW_LOOT_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["log"]["32.Spelbreaker"]["Drwal"][6] = '
    '{ 2, 1774802900.5, "|cffa335ee|Hitem:54578:0:0:0:0:0:0:0:80|h[Test Item]|h|r", '
    '0, { [2] = 5 } }'
)
NOTE_CHANGE_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["note"]["Drwal"] = { 310, 175, 12.5 }\n'
    'QDKP2_Data["Icecrown-Wyszczekani"]["note"]["Kajen"] = { 25, 0, 2 }'
)
NEW_GAIN_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["log"]["32.Spelbreaker"]["Drwal"][6] = '
    '{ 2, 1774802950.5, "Raid night bonus", 0, { [1] = 15 } }'
)
NEW_SPEND_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["log"]["32.Spelbreaker"]["Drwal"][6] = '
    '{ 2, 1774802970.25, "Late fee", 0, { [2] = 4 } }'
)
GENERAL_SESSION_EDIT_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["log"]["0"] = {\n'
    '  ["Drwal"] = { [1] = { 4, 1774803000.50, "Manual edit", 0, { [1] = 5 }, nil, nil, 0, "Drwal" } },\n'
    '  ["Armish"] = { [1] = { 4, 1774803100.50, "Lottery fee", 0, { [2] = 7 }, nil, nil, 0, "Armish" } },\n'
    '}'
)
GENERAL_SESSION_LATER_EDIT_LUA = (
    'QDKP2_Data["Icecrown-Wyszczekani"]["log"]["0"]["Armish"][2] = '
    '{ 4, 1774803500.50, "Late manual edit", 0, { [1] = 9 }, nil, nil, 0, "Armish" }'
)


def test_general_session_entries_are_baselined_on_upgrade_then_sent(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    state = core.state_store.load()
    state.pop("general_session_baselined", None)
    core.state_store.save(state)

    append_lua(sample_lua_path, GENERAL_SESSION_EDIT_LUA)
    result = core.run_once()

    assert result["status"] in ("sent", "no_change", "up_to_date")
    assert fake_api.calls == []

    migrated = core.state_store.load()
    assert migrated["general_session_baselined"] is True
    assert "0|Drwal|1774803000.50|gain5" in migrated["seen_gain_ids"]
    assert "0|Armish|1774803100.50|spend7" in migrated["seen_spend_ids"]

    append_lua(sample_lua_path, GENERAL_SESSION_LATER_EDIT_LUA)
    result = core.run_once()

    assert result["status"] == "sent"
    assert len(fake_api.calls) == 1
    payload = fake_api.calls[-1]
    assert [gain["event_id"] for gain in payload["dkp_gains"]] == [
        "0|Armish|1774803500.50|gain9"
    ]
    assert payload["dkp_gains"][0]["reason"] == "Late manual edit"
    assert payload["dkp_gains"][0]["raid_name"] == "General"


def test_spend_rows_are_baselined_and_new_spends_are_sent(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    state = core.state_store.load()
    assert state["seen_spend_ids"] == [
        "32.Spelbreaker|Lusiaa|1774802743.81|spend2"
    ]

    append_lua(sample_lua_path, NEW_SPEND_LUA)
    result = core.run_once()

    assert result["status"] == "sent"
    assert result["dkp_spends"] == 1
    payload = fake_api.calls[0]
    assert len(payload["dkp_spends"]) == 1
    spend = payload["dkp_spends"][0]
    assert spend["event_id"] == "32.Spelbreaker|Drwal|1774802970.25|spend4"
    assert spend["player"] == "Drwal"
    assert spend["dkp_spent"] == 4
    assert spend["reason"] == "Late fee"
    assert payload["loot_wins"] == []

    state = core.state_store.load()
    assert "32.Spelbreaker|Drwal|1774802970.25|spend4" in state["seen_spend_ids"]
    assert state["outbox"] is None

    assert core.run_once()["status"] == "no_change"
    assert len(fake_api.calls) == 1


def test_state_without_seen_spends_is_migrated_without_posting_history(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    state = core.state_store.load()
    state.pop("seen_spend_ids", None)
    core.state_store.save(state)

    append_lua(sample_lua_path, NOTE_CHANGE_LUA)
    result = core.run_once()

    assert result["status"] == "sent"
    payload = fake_api.calls[0]
    assert payload["dkp_spends"] == []

    migrated = core.state_store.load()
    assert migrated["seen_spend_ids"] == [
        "32.Spelbreaker|Lusiaa|1774802743.81|spend2"
    ]


def test_gain_rows_are_baselined_and_new_gains_are_sent(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    state = core.state_store.load()
    assert state["seen_gain_ids"] == [
        "32.Spelbreaker|Drwal|1774802461.79|gain12",
        "32.Spelbreaker|Armish|1774802520.00|gain3",
    ]

    append_lua(sample_lua_path, NEW_GAIN_LUA)
    result = core.run_once()

    assert result["status"] == "sent"
    assert result["dkp_gains"] == 1
    payload = fake_api.calls[0]
    assert len(payload["dkp_gains"]) == 1
    gain = payload["dkp_gains"][0]
    assert gain["event_id"] == "32.Spelbreaker|Drwal|1774802950.50|gain15"
    assert gain["player"] == "Drwal"
    assert gain["dkp_gain"] == 15
    assert gain["reason"] == "Raid night bonus"

    state = core.state_store.load()
    assert "32.Spelbreaker|Drwal|1774802950.50|gain15" in state["seen_gain_ids"]
    assert state["outbox"] is None

    assert core.run_once()["status"] == "no_change"
    assert len(fake_api.calls) == 1


def test_first_run_skip_mode_saves_baseline_without_sending(core, fake_api):
    result = core.run_once()

    assert result["status"] == "baseline"
    assert result["loot_wins"] == 3
    assert result["players"] == 4
    assert fake_api.calls == []

    state = core.state_store.load()
    assert state["initialized"] is True
    assert len(state["seen_event_ids"]) == 3
    assert state["notes_snapshot"]["Drwal"]["total"] == 300
    assert state["outbox"] is None
    assert state["last_file_hash"].startswith("sha256:")


def test_dry_run_returns_payload_and_does_not_touch_state(core, fake_api):
    result = core.run_once(dry_run=True)

    assert result["status"] == "dry_run"
    assert result["loot_wins"] == 3
    assert result["dkp_updates"] == 4
    payload = result["payload"]
    assert payload["schema_version"] == 1
    assert payload["watcher"] == {"id": "test-watcher", "account": "NDZL"}
    assert payload["guild"] == {"server": "Icecrown", "guild": "Wyszczekani"}
    assert payload["source"]["file"] == "QDKP_V2.lua"
    assert payload["source"]["file_hash"].startswith("sha256:")
    assert payload["source"]["qdkp2_discord_last_sync"] == 1798543551
    assert len(payload["loot_wins"]) == 3
    assert fake_api.calls == []

    state = core.state_store.load()
    assert state["initialized"] is False
    assert state["seen_event_ids"] == []


def test_change_sends_only_new_data_and_updates_state(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    append_lua(sample_lua_path, NEW_LOOT_LUA + "\n" + NOTE_CHANGE_LUA)

    result = core.run_once()

    assert result["status"] == "sent"
    assert result["loot_wins"] == 1
    assert result["dkp_updates"] == 2
    assert len(fake_api.calls) == 1

    payload = fake_api.calls[0]
    assert payload["watcher"] == {"id": "test-watcher", "account": "NDZL"}
    assert payload["loot_wins"][0]["event_id"] == (
        "32.Spelbreaker|Drwal|1774802900.50|54578"
    )
    assert payload["loot_wins"][0]["item_name"] == "Test Item"
    assert payload["loot_wins"][0]["dkp_spent"] == 5

    updates = {update["player"]: update for update in payload["dkp_updates"]}
    assert set(updates.keys()) == {"Drwal", "Kajen"}
    assert updates["Drwal"]["delta_total"] == 10
    assert updates["Drwal"]["delta_spent"] == 5
    assert updates["Drwal"]["net"] == 135
    assert updates["Kajen"]["delta_total"] == 5
    assert updates["Kajen"]["player_main"] == "Drwal"

    state = core.state_store.load()
    assert state["outbox"] is None
    assert len(state["seen_event_ids"]) == 4
    assert state["notes_snapshot"]["Drwal"]["total"] == 310
    assert state["last_successful_sync"] is not None

    assert core.run_once()["status"] == "no_change"
    assert len(fake_api.calls) == 1


def test_state_without_seen_gains_is_migrated_without_posting_history(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"

    state = core.state_store.load()
    state.pop("seen_gain_ids", None)
    core.state_store.save(state)

    append_lua(sample_lua_path, NOTE_CHANGE_LUA)
    result = core.run_once()

    assert result["status"] == "sent"
    payload = fake_api.calls[0]
    assert payload["dkp_gains"] == []

    migrated = core.state_store.load()
    assert migrated["seen_gain_ids"] == [
        "32.Spelbreaker|Drwal|1774802461.79|gain12",
        "32.Spelbreaker|Armish|1774802520.00|gain3",
    ]


def test_comment_only_change_does_not_resend(
    core, fake_api, sample_lua_path, caplog
):
    import logging

    assert core.run_once()["status"] == "baseline"

    append_lua(sample_lua_path, "-- just a comment")
    with caplog.at_level(logging.INFO, logger="qdkp_watcher"):
        result = core.run_once()

    assert result["status"] == "up_to_date"
    assert fake_api.calls == []
    assert any(
        "nothing to send" in record.getMessage() for record in caplog.records
    )
    state = core.state_store.load()
    assert state["last_file_hash"] == "sha256:" + sha256_file(sample_lua_path)


def test_failed_send_keeps_outbox_and_retry_succeeds(
    core, fake_api, sample_lua_path
):
    assert core.run_once()["status"] == "baseline"
    baseline_state = core.state_store.load()

    append_lua(sample_lua_path, NEW_LOOT_LUA)
    fake_api.fail = True

    failed = core.run_once()

    assert failed["status"] == "retry_pending"
    assert failed["attempts"] == 1
    state = core.state_store.load()
    assert state["outbox"] is not None
    assert state["outbox"]["attempts"] == 1
    assert state["last_file_hash"] == baseline_state["last_file_hash"]
    assert len(state["seen_event_ids"]) == 3

    fake_api.fail = False
    retried = core.run_once()

    assert retried["status"] == "sent"
    assert len(fake_api.calls) == 2
    assert fake_api.calls[0]["sync_id"] == fake_api.calls[1]["sync_id"]
    state = core.state_store.load()
    assert state["outbox"] is None
    assert len(state["seen_event_ids"]) == 4

    assert core.run_once()["status"] == "no_change"


def test_parse_error_does_not_modify_state(core, fake_api, sample_lua_path):
    assert core.run_once()["status"] == "baseline"
    baseline_state = core.state_store.load()

    sample_lua_path.write_text("QDKP2_Data = {", encoding="utf-8")
    result = core.run_once()

    assert result["status"] == "error"
    state = core.state_store.load()
    assert state["last_file_hash"] == baseline_state["last_file_hash"]
    assert len(state["seen_event_ids"]) == 3


def test_missing_file_returns_error(core, fake_api, sample_lua_path):
    sample_lua_path.unlink()
    result = core.run_once()
    assert result["status"] == "error"
    assert "not found" in result["message"].lower()


def test_baseline_command_resets_without_sending(
    core, fake_api, sample_lua_path
):
    result = core.run_once(baseline=True)
    assert result["status"] == "baseline"
    assert fake_api.calls == []
    assert core.state_store.load()["initialized"] is True

    append_lua(sample_lua_path, NEW_LOOT_LUA)
    result = core.run_once(baseline=True)
    assert result["status"] == "baseline"
    assert result["loot_wins"] == 4
    assert fake_api.calls == []
    assert len(core.state_store.load()["seen_event_ids"]) == 4


def test_bootstrap_send_mode_sends_current_snapshot(
    tmp_path, sample_lua_path, fake_api
):
    config = make_config(
        tmp_path, lua_path=str(sample_lua_path), bootstrap_mode="send"
    )
    core = WatcherCore(config, api_client=fake_api)

    result = core.run_once()

    assert result["status"] == "sent"
    assert result["loot_wins"] == 3
    assert result["dkp_updates"] == 4
    assert len(fake_api.calls) == 1


def test_validate_settings_and_lua_path(core, sample_lua_path, tmp_path):
    assert core.validate_settings() == []

    bad_config = make_config(
        tmp_path, api_url="", api_token="", watcher_id="", lua_path=""
    )
    bad_core = WatcherCore(bad_config, api_client=core.api_client)
    errors = bad_core.validate_settings()
    assert len(errors) == 4

    ok, message = core.validate_lua_path()
    assert ok is True
    assert "Icecrown-Wyszczekani" in message

    ok, message = core.validate_lua_path(str(tmp_path / "missing.lua"))
    assert ok is False
    assert "not found" in message.lower()

    broken = tmp_path / "broken.lua"
    broken.write_text("QDKP2_Data = {", encoding="utf-8")
    ok, message = core.validate_lua_path(str(broken))
    assert ok is False
    assert "Cannot parse" in message


def test_test_connection_delegates_to_api_client(core, fake_api):
    assert core.test_connection() == (True, "Connection OK")
    fake_api.connection_result = (False, "bad token")
    assert core.test_connection() == (False, "bad token")


def test_tick_logs_startup_check_and_unchanged_result(
    core, sample_lua_path, caplog
):
    import logging

    assert core.run_once()["status"] == "baseline"
    caplog.clear()

    with caplog.at_level(logging.INFO, logger="qdkp_watcher"):
        core._tick()

    messages = [record.getMessage() for record in caplog.records]
    assert any("Checking Lua file" in message for message in messages)
    assert any("File unchanged since last sync" in message for message in messages)
    assert not any("File changed:" in message for message in messages)


def test_loop_watches_file_change_and_stops(
    tmp_path, sample_lua_path, fake_api
):
    config = make_config(tmp_path, lua_path=str(sample_lua_path))
    core = WatcherCore(config, api_client=fake_api)

    core.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if core.state_store.load().get("initialized"):
                break
            time.sleep(0.05)
        assert core.state_store.load().get("initialized") is True

        append_lua(sample_lua_path, NEW_LOOT_LUA)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if fake_api.calls:
                break
            time.sleep(0.05)
        assert len(fake_api.calls) == 1
        assert fake_api.calls[0]["loot_wins"][0]["item_id"] == 54578
    finally:
        core.stop()

    assert core.is_running is False
    assert core.status == "idle"
