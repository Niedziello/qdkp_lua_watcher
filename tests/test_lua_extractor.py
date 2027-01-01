from pathlib import Path

import pytest

from lua_extractor import (
    LuaExtractionError,
    extract_file,
    extract_from_code,
    extract_item_info,
    format_timestamp,
    resolve_main,
)

REAL_DATA_LUA = (
    Path(__file__).resolve().parents[2]
    / "QDKP-Helper-enhanced"
    / "data"
    / "QDKP_V2.lua"
)


def test_extract_sample_loot_wins(sample_lua_path):
    data = extract_file(str(sample_lua_path), "Icecrown", "Wyszczekani")

    assert data["guild_key"] == "Icecrown-Wyszczekani"

    loot = data["loot_wins"]
    assert len(loot) == 3
    event_ids = [win["event_id"] for win in loot]
    assert event_ids == [
        "32.Spelbreaker|Armish|1774802495.12|54577",
        "32.Spelbreaker|Drwal|1774802578.39|54580",
        "32.Spelbreaker|Crewetcat|1774802646.55|54579",
    ]

    by_player = {win["player"]: win for win in loot}
    drwal = by_player["Drwal"]
    assert drwal["dkp_spent"] == 170
    assert drwal["item_id"] == 54580
    assert drwal["item_name"] == "Umbrage Armbands"
    assert drwal["item_link"].startswith("|cffa335ee|Hitem:54580")
    assert drwal["raid_name"] == "The Ruby Sanctum (25)"
    assert drwal["master"] == "Spelbreaker"
    assert drwal["session_key"] == "32.Spelbreaker"
    assert drwal["raid_start_ts"] == pytest.approx(1774802453.53)
    assert drwal["charged_at"] == pytest.approx(1774802578.39)
    assert drwal["won_at"] == pytest.approx(1774802576.37)
    assert drwal["player_main"] == "Drwal"

    crewetcat = by_player["Crewetcat"]
    assert crewetcat["dkp_spent"] == 10
    assert crewetcat["item_name"] == "Treads of Impending Resurrection"
    assert crewetcat["won_at"] == pytest.approx(1774802645.54)

    armish = by_player["Armish"]
    assert armish["dkp_spent"] == 1
    assert armish["item_name"] == "Returning Footfalls"

    assert "Lusiaa" not in by_player


def test_extract_type4_unuploaded_charge_as_loot_win():
    fixture = Path(__file__).resolve().parent / "fixtures" / "qdkp_sample.lua"
    code = fixture.read_text(encoding="utf-8")
    code += (
        '\nQDKP2_Data["Icecrown-Wyszczekani"]["log"]["32.Spelbreaker"]["Drwal"][6] = '
        '{ 4, 1774802900.5, "|cffffffff|Hitem:33454:0:0:0:0:0:0:0:72|h[Salted Venison]|h|r", '
        "0, { [2] = 6 } }\n"
    )

    data = extract_from_code(code, "Icecrown", "Wyszczekani")
    by_id = {win["event_id"]: win for win in data["loot_wins"]}

    win = by_id["32.Spelbreaker|Drwal|1774802900.50|33454"]
    assert win["item_name"] == "Salted Venison"
    assert win["item_id"] == 33454
    assert win["dkp_spent"] == 6
    assert win["charged_at"] == pytest.approx(1774802900.5)


def test_extract_sample_dkp_gains_with_reason(sample_lua_path):
    data = extract_file(str(sample_lua_path), "Icecrown", "Wyszczekani")

    gains = data["dkp_gains"]
    assert len(gains) == 2
    assert [gain["event_id"] for gain in gains] == [
        "32.Spelbreaker|Drwal|1774802461.79|gain12",
        "32.Spelbreaker|Armish|1774802520.00|gain3",
    ]

    drwal = gains[0]
    assert drwal["player"] == "Drwal"
    assert drwal["player_main"] == "Drwal"
    assert drwal["dkp_gain"] == 12
    assert drwal["reason"] == "rs25nm"
    assert drwal["raid_name"] == "The Ruby Sanctum (25)"
    assert drwal["master"] == "Spelbreaker"
    assert drwal["session_key"] == "32.Spelbreaker"
    assert drwal["ts"] == pytest.approx(1774802461.79)

    armish = gains[1]
    assert armish["dkp_gain"] == 3
    assert armish["reason"] == "Iron Man Bonus"
    assert armish["ts"] == pytest.approx(1774802520.0)


def test_extract_dkp_gain_without_reason_omits_reason():
    fixture = Path(__file__).resolve().parent / "fixtures" / "qdkp_sample.lua"
    code = fixture.read_text(encoding="utf-8")
    code += (
        '\nQDKP2_Data["Icecrown-Wyszczekani"]["log"]["32.Spelbreaker"]["Drwal"][6] = '
        '{ 4, 1774802950.5, nil, 0, { [1] = 7 } }\n'
    )

    gains = extract_from_code(code, "Icecrown", "Wyszczekani")["dkp_gains"]
    by_id = {gain["event_id"]: gain for gain in gains}

    gain = by_id["32.Spelbreaker|Drwal|1774802950.50|gain7"]
    assert gain["dkp_gain"] == 7
    assert gain["reason"] is None


def test_extract_sample_dkp_spends_with_reason(sample_lua_path):
    data = extract_file(str(sample_lua_path), "Icecrown", "Wyszczekani")

    spends = data["dkp_spends"]
    assert [spend["event_id"] for spend in spends] == [
        "32.Spelbreaker|Lusiaa|1774802743.81|spend2"
    ]

    spend = spends[0]
    assert spend["player"] == "Lusiaa"
    assert spend["dkp_spent"] == 2
    assert spend["reason"] == "2x(-1dkp) za wywalenie sie"
    assert spend["ts"] == pytest.approx(1774802743.81)
    assert spend["session_key"] == "32.Spelbreaker"
    assert spend["raid_name"] == "The Ruby Sanctum (25)"
    assert spend["master"] == "Spelbreaker"


def test_item_charge_rows_are_not_extracted_as_dkp_spends(sample_lua_path):
    data = extract_file(str(sample_lua_path), "Icecrown", "Wyszczekani")

    spend_ids = [spend["event_id"] for spend in data["dkp_spends"]]
    assert not any("|54580|" in event_id for event_id in spend_ids)
    assert all("Drwal" not in event_id for event_id in spend_ids)


GENERAL_SESSION_LUA = (
    '\nQDKP2_Data["Icecrown-Wyszczekani"]["log"]["0"] = {\n'
    '  ["Drwal"] = {\n'
    '    [1] = { 4, 1774803000.50, "Manual edit award", 0, { [1] = 5 }, nil, nil, 0, "Drwal" },\n'
    '    [2] = { 4, 1774803100.50, "Lottery fee", 0, { [2] = 7 }, nil, nil, 0, "Drwal" },\n'
    '  },\n'
    '  ["Kajen"] = {\n'
    '    [1] = { 4, 1774803200.50, "Both ways", 0, { [1] = 4, [2] = 2 }, nil, nil, 0, "Kajen" },\n'
    '  },\n'
    '}\n'
)


def test_general_session_edits_are_extracted_with_reason(sample_lua_path):
    code = sample_lua_path.read_text(encoding="utf-8") + GENERAL_SESSION_LUA

    data = extract_from_code(code, "Icecrown", "Wyszczekani")

    gains = {
        gain["event_id"]: gain
        for gain in data["dkp_gains"]
        if gain["event_id"].startswith("0|")
    }
    spends = {
        spend["event_id"]: spend
        for spend in data["dkp_spends"]
        if spend["event_id"].startswith("0|")
    }

    assert set(gains) == {
        "0|Drwal|1774803000.50|gain5",
        "0|Kajen|1774803200.50|gain4",
    }
    assert set(spends) == {
        "0|Drwal|1774803100.50|spend7",
        "0|Kajen|1774803200.50|spend2",
    }

    gain = gains["0|Drwal|1774803000.50|gain5"]
    assert gain["reason"] == "Manual edit award"
    assert gain["session_key"] == "0"
    assert gain["raid_name"] == "General"
    assert gain["raid_start_ts"] is None
    assert gain["master"] == "Drwal"
    assert gain["dkp_gain"] == 5

    spend = spends["0|Drwal|1774803100.50|spend7"]
    assert spend["reason"] == "Lottery fee"
    assert spend["dkp_spent"] == 7
    assert spend["raid_name"] == "General"

    assert gains["0|Kajen|1774803200.50|gain4"]["player_main"] == "Drwal"
    assert spends["0|Kajen|1774803200.50|spend2"]["reason"] == "Both ways"


def test_extract_sample_notes_alts_and_sync_fields(sample_lua_path):
    data = extract_file(str(sample_lua_path), "Icecrown", "Wyszczekani")

    assert set(data["notes"].keys()) == {"Drwal", "Crewetcat", "Armish", "Kajen"}
    assert data["notes"]["Drwal"] == {"total": 300, "spent": 170, "hours": 12.5}
    assert data["notes"]["Armish"] == {"total": 50, "spent": 1, "hours": 12.5}

    assert data["alts"] == {"Kajen": "Drwal", "AltChain": "Kajen"}
    assert data["qdkp2_discord_last_sync"] == 1798543551
    assert data["qdkp2_discord_last_sync_count"] == 1


def test_resolve_main_follows_chains_and_guards_cycles():
    alts = {"Alt1": "Mid", "Mid": "Main", "CycleA": "CycleB", "CycleB": "CycleA"}
    assert resolve_main(alts, "Alt1") == "Main"
    assert resolve_main(alts, "Other") == "Other"
    assert resolve_main(alts, "CycleA") in ("CycleA", "CycleB")

    loot = extract_from_code(
        Path(str(Path(__file__).parent / "fixtures" / "qdkp_sample.lua")).read_text(
            encoding="utf-8"
        ),
        "Icecrown",
        "Wyszczekani",
    )["loot_wins"]
    assert all(win["player_main"] == win["player"] for win in loot)


def test_extract_item_info_variants():
    item_id, name, link = extract_item_info(
        "|cffa335ee|Hitem:54580:0:0:0:0:0:0:0:80|h[Umbrage Armbands]|h|r"
    )
    assert item_id == 54580
    assert name == "Umbrage Armbands"
    assert "Hitem:54580" in link

    item_id, name, link = extract_item_info("item:54579:0:0:0:0:0:0:0:80")
    assert item_id == 54579
    assert name == "Item 54579"
    assert "Hitem:54579" in link

    assert extract_item_info("2x(-1dkp) za wywalenie sie") is None
    assert extract_item_info("Leaves the Raid") is None
    assert extract_item_info(None) is None


def test_format_timestamp_is_stable():
    assert format_timestamp(1774802578.39) == "1774802578.39"
    assert format_timestamp(1774802578) == "1774802578.00"


def test_missing_guild_key_raises(sample_lua_path):
    with pytest.raises(LuaExtractionError):
        extract_file(str(sample_lua_path), "Icecrown", "NoSuchGuild")


def test_invalid_lua_raises():
    with pytest.raises(LuaExtractionError):
        extract_from_code("QDKP2_Data = {", "Icecrown", "Wyszczekani")


def test_missing_qdkp2_data_raises():
    with pytest.raises(LuaExtractionError):
        extract_from_code("SomeOtherVariable = {}", "Icecrown", "Wyszczekani")


@pytest.mark.skipif(not REAL_DATA_LUA.is_file(), reason="real QDKP data file not present")
def test_real_data_extracts_known_session_loot():
    data = extract_file(str(REAL_DATA_LUA), "Icecrown", "Wyszczekani")
    session_wins = {
        win["event_id"]: win
        for win in data["loot_wins"]
        if win["session_key"] == "32.Spelbreaker"
    }
    assert "32.Spelbreaker|Drwal|1774802578.39|54580" in session_wins
    assert session_wins["32.Spelbreaker|Drwal|1774802578.39|54580"]["dkp_spent"] == 170
    assert "32.Spelbreaker|Crewetcat|1774802646.55|54579" in session_wins
    assert "32.Spelbreaker|Armish|1774802495.12|54577" in session_wins
    assert len(session_wins) == 3
