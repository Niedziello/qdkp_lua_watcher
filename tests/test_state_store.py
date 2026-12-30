import json

from state_store import (
    StateStore,
    compute_dkp_updates,
    default_state,
    prune_seen_event_ids,
    select_new_loot,
)


def test_state_store_roundtrip(tmp_path):
    path = tmp_path / "state" / "watcher_test.json"
    store = StateStore(str(path), "test-watcher")

    state = store.load()
    assert state["version"] == 1
    assert state["watcher_id"] == "test-watcher"
    assert state["initialized"] is False
    assert state["seen_event_ids"] == []

    state["initialized"] = True
    state["seen_event_ids"] = ["a|b|1.00|1"]
    state["notes_snapshot"] = {"Drwal": {"total": 300, "spent": 170, "hours": 12.5}}
    store.save(state)

    loaded = StateStore(str(path), "test-watcher").load()
    assert loaded["initialized"] is True
    assert loaded["seen_event_ids"] == ["a|b|1.00|1"]
    assert loaded["notes_snapshot"]["Drwal"]["total"] == 300
    assert not list(path.parent.glob("*.tmp"))


def test_state_store_recovers_from_corrupted_file(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")

    state = StateStore(str(path), "w").load()

    assert state == default_state("w")


def test_select_new_loot_and_prune_seen_ids():
    loot = [
        {"event_id": "e1", "player": "A"},
        {"event_id": "e2", "player": "B"},
        {"event_id": "e3", "player": "C"},
    ]
    new = select_new_loot(loot, ["e2"])
    assert [win["event_id"] for win in new] == ["e1", "e3"]

    seen = prune_seen_event_ids(["e1", "e2", "e1", "e3"])
    assert seen == ["e1", "e2", "e3"]


def test_compute_dkp_updates_for_changed_players_only():
    previous = {
        "Drwal": {"total": 300, "spent": 170, "hours": 12.5},
        "Armish": {"total": 50, "spent": 1, "hours": 12.5},
        "Kajen": {"total": 20, "spent": 0, "hours": 2.0},
    }
    notes = {
        "Drwal": {"total": 310, "spent": 175, "hours": 13.0},
        "Armish": {"total": 50, "spent": 1, "hours": 12.5},
        "Kajen": {"total": 20, "spent": 0, "hours": 2.0},
        "NewPlayer": {"total": 5, "spent": 0, "hours": 0},
    }
    alts = {"Kajen": "Drwal"}

    updates = compute_dkp_updates(notes, previous, alts)

    by_player = {update["player"]: update for update in updates}
    assert set(by_player.keys()) == {"Drwal", "NewPlayer"}

    drwal = by_player["Drwal"]
    assert drwal["total"] == 310
    assert drwal["spent"] == 175
    assert drwal["net"] == 135
    assert drwal["delta_total"] == 10
    assert drwal["delta_spent"] == 5
    assert drwal["delta_hours"] == 0.5
    assert drwal["player_main"] == "Drwal"

    new_player = by_player["NewPlayer"]
    assert new_player["delta_total"] == 5
    assert new_player["player_main"] == "NewPlayer"


def test_compute_dkp_updates_uses_alts_for_main():
    notes = {"Kajen": {"total": 25, "spent": 0, "hours": 2.0}}
    previous = {"Kajen": {"total": 20, "spent": 0, "hours": 2.0}}
    alts = {"AltChain": "Kajen", "Kajen": "Drwal"}

    updates = compute_dkp_updates(notes, previous, alts)

    assert len(updates) == 1
    assert updates[0]["player"] == "Kajen"
    assert updates[0]["player_main"] == "Drwal"
