import json
import os
import tempfile
from datetime import datetime, timezone

from lua_extractor import resolve_main

STATE_VERSION = 1
MAX_SEEN_EVENT_IDS = 10000


def default_state(watcher_id):
    return {
        "version": STATE_VERSION,
        "watcher_id": watcher_id,
        "initialized": False,
        "last_file_hash": None,
        "last_mtime_ns": None,
        "last_successful_sync": None,
        "seen_event_ids": [],
        "notes_snapshot": {},
        "alts_snapshot": {},
        "outbox": None,
    }


class StateStore:
    def __init__(self, path, watcher_id):
        self.path = path
        self.watcher_id = watcher_id

    def load(self):
        if not self.path or not os.path.isfile(self.path):
            return default_state(self.watcher_id)
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
        except Exception:
            return default_state(self.watcher_id)

        state = default_state(self.watcher_id)
        state.update(raw)
        state["watcher_id"] = self.watcher_id
        if not isinstance(state.get("seen_event_ids"), list):
            state["seen_event_ids"] = []
        if "seen_gain_ids" in state and not isinstance(state.get("seen_gain_ids"), list):
            state["seen_gain_ids"] = []
        if "seen_spend_ids" in state and not isinstance(state.get("seen_spend_ids"), list):
            state["seen_spend_ids"] = []
        if not isinstance(state.get("notes_snapshot"), dict):
            state["notes_snapshot"] = {}
        if not isinstance(state.get("alts_snapshot"), dict):
            state["alts_snapshot"] = {}
        return state

    def save(self, state):
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix="state_", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False, default=str)
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return self.path


def select_new_loot(loot_wins, seen_event_ids):
    seen = set(seen_event_ids or [])
    return [win for win in (loot_wins or []) if win.get("event_id") not in seen]


def select_new_gains(dkp_gains, seen_gain_ids):
    seen = set(seen_gain_ids or [])
    return [gain for gain in (dkp_gains or []) if gain.get("event_id") not in seen]


def select_new_spends(dkp_spends, seen_spend_ids):
    seen = set(seen_spend_ids or [])
    return [spend for spend in (dkp_spends or []) if spend.get("event_id") not in seen]


def prune_seen_event_ids(seen_event_ids):
    ids = list(dict.fromkeys(seen_event_ids or []))
    if len(ids) > MAX_SEEN_EVENT_IDS:
        ids = ids[-MAX_SEEN_EVENT_IDS:]
    return ids


def compute_dkp_updates(notes, notes_snapshot, alts):
    updates = []
    snapshot = notes_snapshot or {}
    alts = alts or {}

    for player in sorted(notes or {}):
        data = notes[player] or {}
        prev = snapshot.get(player) or {}
        total = int(data.get("total") or 0)
        spent = int(data.get("spent") or 0)
        hours = float(data.get("hours") or 0.0)

        prev_total = int(prev.get("total") or 0)
        prev_spent = int(prev.get("spent") or 0)
        prev_hours = float(prev.get("hours") or 0.0)

        delta_total = total - prev_total
        delta_spent = spent - prev_spent
        delta_hours = round(hours - prev_hours, 3)

        if delta_total == 0 and delta_spent == 0 and delta_hours == 0:
            continue

        updates.append(
            {
                "player": player,
                "player_main": resolve_main(alts, player),
                "total": total,
                "spent": spent,
                "hours": hours,
                "net": total - spent,
                "delta_total": delta_total,
                "delta_spent": delta_spent,
                "delta_hours": delta_hours,
            }
        )
    return updates


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
