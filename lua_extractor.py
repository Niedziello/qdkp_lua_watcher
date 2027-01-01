import logging
import os
import re
from datetime import datetime

import lupa

logger = logging.getLogger("qdkp_watcher.extractor")

LOG_TYPE_CONFIRMED = 2
LOG_TYPE_UNUPLOADED = 4
LOOT_CHARGE_TYPES = (LOG_TYPE_CONFIRMED, LOG_TYPE_UNUPLOADED)
LOG_TYPE_BIDDING = 13

# Entries made while no raid session is running land in QDKP2log["0"],
# the addon's "General" session (it has no _NAME/_TSTA/_KPR metadata).
GENERAL_SESSION_KEY = "0"
GENERAL_SESSION_NAME = "General"
GENERAL_SESSION_PREFIX = f"{GENERAL_SESSION_KEY}|"
LOG_FIELD_CREATOR = 9

_HITEM_ID_RE = re.compile(r"Hitem:(\d+)", re.IGNORECASE)
_BARE_ITEM_ID_RE = re.compile(r"^item:(\d+)", re.IGNORECASE)
_ITEM_NAME_RE = re.compile(r"\|h\[(.*?)\]\|h")
_WINS_TEXT = "Wins the bidding for"


class LuaExtractionError(Exception):
    pass


def _get(table, key, default=None):
    if table is None:
        return default
    try:
        value = table[key]
    except Exception:
        return default
    return default if value is None else value


def _table_len(table):
    try:
        return len(table)
    except Exception:
        return 0


def _as_int(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _as_float(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def format_timestamp(ts):
    return f"{float(ts):.2f}"


def extract_item_info(action):
    if action is None:
        return None
    text = str(action)

    item_id = None
    match = _HITEM_ID_RE.search(text)
    if match:
        item_id = int(match.group(1))
        item_link = text
    else:
        match = _BARE_ITEM_ID_RE.search(text.strip())
        if not match:
            return None
        item_id = int(match.group(1))
        item_link = (
            f"|cff808080|Hitem:{item_id}:0:0:0:0:0:0:0:0|h[Item {item_id}]|h|r"
        )

    name_match = _ITEM_NAME_RE.search(text)
    item_name = name_match.group(1) if name_match else f"Item {item_id}"
    return item_id, item_name, item_link


def _row_amounts(row):
    amounts = _get(row, 5)
    if amounts is None:
        return {}
    result = {}
    for key in (1, 2, 3):
        value = _get(amounts, key)
        if value is not None:
            result[key] = value
    return result


def resolve_main(alts, name):
    if not name:
        return name
    seen = set()
    current = str(name)
    alts = alts or {}
    while current in alts and current not in seen:
        seen.add(current)
        nxt = alts.get(current)
        if not nxt:
            break
        current = str(nxt)
    return current


def read_lua_file(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def parse_qdkp_data(lua_code):
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    try:
        runtime.execute(lua_code)
    except Exception as exc:
        raise LuaExtractionError(f"Failed to execute Lua file: {exc}") from exc

    globals_table = runtime.globals()
    data = _get(globals_table, "QDKP2_Data")
    if data is None:
        raise LuaExtractionError("QDKP2_Data not found in Lua file")
    return runtime, globals_table, data


def _extract_notes(guild_data):
    notes_table = _get(guild_data, "note") or {}
    notes = {}
    try:
        items = list(notes_table.items())
    except Exception:
        return notes
    for player, values in items:
        if player is None:
            continue
        total = _as_int(_get(values, 1))
        spent = _as_int(_get(values, 2))
        hours = _as_float(_get(values, 3))
        if total is None:
            total = 0
        if spent is None:
            spent = 0
        if hours is None:
            hours = 0.0
        notes[str(player)] = {
            "total": total,
            "spent": spent,
            "hours": hours,
        }
    return notes


def _extract_alts(guild_data):
    alts_table = _get(guild_data, "Alts") or {}
    alts = {}
    try:
        items = list(alts_table.items())
    except Exception:
        return alts
    for alt, main in items:
        if alt is None or main is None:
            continue
        alt_name = str(alt).strip()
        main_name = str(main).strip()
        if not alt_name or not main_name:
            continue
        alts[alt_name] = main_name
    return alts


def _iter_session_tabs(session):
    try:
        keys = list(session.keys())
    except Exception:
        return
    for key in keys:
        name = str(key)
        if name.startswith("_") or name == "RAID":
            continue
        tab = _get(session, key)
        if tab is None or not hasattr(tab, "keys"):
            continue
        yield name, tab


def _collect_win_timestamps(tab):
    wins = {}
    for i in range(1, _table_len(tab) + 1):
        row = _get(tab, i)
        if row is None:
            continue
        log_type = _as_int(_get(row, 1))
        if log_type != LOG_TYPE_BIDDING:
            continue
        action = _get(row, 3)
        if action is None or _WINS_TEXT not in str(action):
            continue
        info = extract_item_info(action)
        if not info:
            continue
        item_id = info[0]
        ts = _as_float(_get(row, 2))
        if ts is None:
            continue
        wins.setdefault(item_id, []).append(ts)
    return wins


def _nearest_win_time(win_timestamps, charged_at):
    if not win_timestamps:
        return None
    if charged_at is None:
        return max(win_timestamps)
    return min(win_timestamps, key=lambda ts: abs(ts - charged_at))


def _extract_session_loot(session_key, session, alts):
    raid_name = str(_get(session, "_NAME"))
    raid_start_ts = _as_float(_get(session, "_TSTA"))
    master = _get(session, "_KPR")
    master = str(master) if master is not None else "Unknown"

    loot_wins = []
    for player_name, tab in _iter_session_tabs(session):
        win_timestamps = _collect_win_timestamps(tab)
        for i in range(1, _table_len(tab) + 1):
            row = _get(tab, i)
            if row is None:
                continue
            log_type = _as_int(_get(row, 1))
            if log_type not in LOOT_CHARGE_TYPES:
                continue
            action = _get(row, 3)
            info = extract_item_info(action)
            if not info:
                continue
            item_id, item_name, item_link = info
            amounts = _row_amounts(row)
            dkp_spent = _as_int(amounts.get(2))
            if dkp_spent is None or dkp_spent <= 0:
                continue
            charged_at = _as_float(_get(row, 2))
            if charged_at is None:
                continue
            won_at = _nearest_win_time(win_timestamps.get(item_id), charged_at)
            event_id = (
                f"{session_key}|{player_name}|{format_timestamp(charged_at)}|{item_id}"
            )
            loot_wins.append(
                {
                    "event_id": event_id,
                    "session_key": session_key,
                    "raid_name": raid_name,
                    "raid_start_ts": raid_start_ts,
                    "master": master,
                    "player": player_name,
                    "player_main": resolve_main(alts, player_name),
                    "item_id": item_id,
                    "item_name": item_name,
                    "item_link": item_link,
                    "dkp_spent": dkp_spent,
                    "won_at": won_at,
                    "charged_at": charged_at,
                }
            )
    return loot_wins


def _clean_reason(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("none", "nil"):
        return None
    return text[:200]


def _session_meta(session_key, session):
    name = _get(session, "_NAME")
    if name is None and session_key == GENERAL_SESSION_KEY:
        name = GENERAL_SESSION_NAME
    raid_name = str(name) if name is not None else "Unknown"
    raid_start_ts = _as_float(_get(session, "_TSTA"))
    master = _get(session, "_KPR")
    master = str(master) if master is not None else None
    return raid_name, raid_start_ts, master


def _row_master(row, session_master):
    if session_master:
        return session_master
    creator = _get(row, LOG_FIELD_CREATOR)
    if creator is not None:
        return str(creator)
    return "Unknown"


def _is_extractable_session(session_key, session):
    if session_key == GENERAL_SESSION_KEY:
        return True
    if _get(session, "_TSTA") is None or _get(session, "_NAME") is None:
        return False
    return True


def _extract_session_gains(session_key, session, alts):
    raid_name, raid_start_ts, master = _session_meta(session_key, session)

    gains = []
    for player_name, tab in _iter_session_tabs(session):
        for i in range(1, _table_len(tab) + 1):
            row = _get(tab, i)
            if row is None:
                continue
            log_type = _as_int(_get(row, 1))
            if log_type not in LOOT_CHARGE_TYPES:
                continue
            amounts = _row_amounts(row)
            dkp_gain = _as_int(amounts.get(1))
            if dkp_gain is None or dkp_gain <= 0:
                continue
            if extract_item_info(_get(row, 3)) is not None:
                continue
            ts = _as_float(_get(row, 2))
            if ts is None:
                continue
            event_id = (
                f"{session_key}|{player_name}|{format_timestamp(ts)}|gain{dkp_gain}"
            )
            gains.append(
                {
                    "event_id": event_id,
                    "session_key": session_key,
                    "raid_name": raid_name,
                    "raid_start_ts": raid_start_ts,
                    "master": _row_master(row, master),
                    "player": player_name,
                    "player_main": resolve_main(alts, player_name),
                    "dkp_gain": dkp_gain,
                    "reason": _clean_reason(_get(row, 3)),
                    "ts": ts,
                }
            )
    return gains


def _extract_session_spends(session_key, session, alts):
    raid_name, raid_start_ts, master = _session_meta(session_key, session)

    spends = []
    for player_name, tab in _iter_session_tabs(session):
        for i in range(1, _table_len(tab) + 1):
            row = _get(tab, i)
            if row is None:
                continue
            log_type = _as_int(_get(row, 1))
            if log_type not in LOOT_CHARGE_TYPES:
                continue
            amounts = _row_amounts(row)
            dkp_spent = _as_int(amounts.get(2))
            if dkp_spent is None or dkp_spent <= 0:
                continue
            action = _get(row, 3)
            if extract_item_info(action) is not None:
                continue
            ts = _as_float(_get(row, 2))
            if ts is None:
                continue
            event_id = (
                f"{session_key}|{player_name}|{format_timestamp(ts)}|spend{dkp_spent}"
            )
            spends.append(
                {
                    "event_id": event_id,
                    "session_key": session_key,
                    "raid_name": raid_name,
                    "raid_start_ts": raid_start_ts,
                    "master": _row_master(row, master),
                    "player": player_name,
                    "player_main": resolve_main(alts, player_name),
                    "dkp_spent": dkp_spent,
                    "reason": _clean_reason(action),
                    "ts": ts,
                }
            )
    return spends


def extract_dkp_spends(guild_data, alts):
    logs = _get(guild_data, "log") or {}
    spends_by_event = {}
    try:
        session_keys = list(logs.keys())
    except Exception:
        return []
    for session_key in session_keys:
        key = str(session_key)
        session = _get(logs, session_key)
        if session is None:
            continue
        if not _is_extractable_session(key, session):
            continue
        try:
            spends = _extract_session_spends(key, session, alts)
        except Exception as exc:
            logger.debug("Skipping malformed session %s: %s", key, exc)
            continue
        for spend in spends:
            spends_by_event.setdefault(spend["event_id"], spend)

    result = list(spends_by_event.values())
    result.sort(key=lambda spend: (spend.get("ts") or 0.0, spend.get("event_id") or ""))
    return result


def extract_dkp_gains(guild_data, alts):
    logs = _get(guild_data, "log") or {}
    gains_by_event = {}
    try:
        session_keys = list(logs.keys())
    except Exception:
        return []
    for session_key in session_keys:
        key = str(session_key)
        session = _get(logs, session_key)
        if session is None:
            continue
        if not _is_extractable_session(key, session):
            continue
        try:
            gains = _extract_session_gains(key, session, alts)
        except Exception as exc:
            logger.debug("Skipping malformed session %s: %s", key, exc)
            continue
        for gain in gains:
            gains_by_event.setdefault(gain["event_id"], gain)

    result = list(gains_by_event.values())
    result.sort(key=lambda gain: (gain.get("ts") or 0.0, gain.get("event_id") or ""))
    return result


def extract_loot_wins(guild_data, alts):
    logs = _get(guild_data, "log") or {}
    loot_by_event = {}
    try:
        session_keys = list(logs.keys())
    except Exception:
        return []
    for session_key in session_keys:
        key = str(session_key)
        if key == GENERAL_SESSION_KEY:
            continue
        session = _get(logs, session_key)
        if session is None:
            continue
        if _get(session, "_TSTA") is None or _get(session, "_NAME") is None:
            continue
        try:
            wins = _extract_session_loot(key, session, alts)
        except Exception as exc:
            logger.debug("Skipping malformed session %s: %s", key, exc)
            continue
        for win in wins:
            loot_by_event.setdefault(win["event_id"], win)

    loot = list(loot_by_event.values())
    loot.sort(key=lambda win: (win.get("charged_at") or 0.0, win.get("event_id") or ""))
    return loot


def extract_from_code(lua_code, server, guild):
    runtime, globals_table, data = parse_qdkp_data(lua_code)
    combined_key = f"{server}-{guild}"
    guild_data = _get(data, combined_key)
    if guild_data is None:
        available = [str(k) for k in data.keys()] if hasattr(data, "keys") else []
        raise LuaExtractionError(
            f"Guild key '{combined_key}' not found in QDKP2_Data (available: {available})"
        )

    notes = _extract_notes(guild_data)
    alts = _extract_alts(guild_data)
    loot_wins = extract_loot_wins(guild_data, alts)
    dkp_gains = extract_dkp_gains(guild_data, alts)
    dkp_spends = extract_dkp_spends(guild_data, alts)

    last_sync = _as_int(_get(globals_table, "QDKP2_DiscordLastSync"))
    last_sync_count = _as_int(_get(globals_table, "QDKP2_DiscordLastSyncCount"))

    return {
        "guild_key": combined_key,
        "notes": notes,
        "alts": alts,
        "loot_wins": loot_wins,
        "dkp_gains": dkp_gains,
        "dkp_spends": dkp_spends,
        "qdkp2_discord_last_sync": last_sync,
        "qdkp2_discord_last_sync_count": last_sync_count,
    }


def extract_file(path, server, guild):
    return extract_from_code(read_lua_file(path), server, guild)


def file_mtime_iso(path):
    try:
        return (
            datetime.fromtimestamp(os.path.getmtime(path))
            .astimezone()
            .isoformat(timespec="seconds")
        )
    except (OSError, ValueError, OverflowError):
        return None
