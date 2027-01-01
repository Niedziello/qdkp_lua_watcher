import logging
import os
import threading
import time
import uuid

from api_client import ApiClient, ApiClientError
from file_watcher import file_signature, sha256_file, wait_for_stable
from log_utils import mask_account_in_text
from lua_extractor import (
    GENERAL_SESSION_PREFIX,
    LuaExtractionError,
    extract_file,
    file_mtime_iso,
)
from state_store import (
    StateStore,
    compute_dkp_updates,
    now_iso,
    prune_seen_event_ids,
    select_new_gains,
    select_new_loot,
    select_new_spends,
)

logger = logging.getLogger("qdkp_watcher.core")


class WatcherCore:
    def __init__(
        self,
        config,
        api_client=None,
        state_store=None,
        logger=None,
        sleep=None,
    ):
        self.config = config
        self.logger = logger or logging.getLogger("qdkp_watcher")
        self._sleep = sleep or time.sleep
        self.api_client = api_client or ApiClient(
            config.api_url,
            config.api_token,
            timeout=config.http_timeout_seconds,
            max_retries=config.max_retries,
        )
        self.state_store = state_store or StateStore(
            config.state_file, config.watcher_id
        )

        self._stop_event = threading.Event()
        self._thread = None
        self._last_signature = None
        self._missing_logged = False
        self._next_outbox_retry = 0.0

        self.status = "idle"
        self.last_error = None
        self.last_file_change = None
        self.last_sync = None

    # ---------- validation / connection ----------

    def validate_settings(self):
        errors = []
        if not (self.config.watcher_id or "").strip():
            errors.append("Watcher ID is required.")
        if not (self.config.api_url or "").strip():
            errors.append("API URL is required.")
        elif not self.config.api_url.strip().lower().startswith(("http://", "https://")):
            errors.append("API URL must start with http:// or https://.")
        if not (self.config.api_token or "").strip():
            errors.append("API token is required.")
        if not (self.config.server or "").strip():
            errors.append("Server is required.")
        if not (self.config.guild or "").strip():
            errors.append("Guild is required.")
        if not (self.config.lua_path or "").strip():
            errors.append("Lua file path is required.")
        return errors

    def validate_lua_path(self, path=None):
        path = path or self.config.lua_path
        if not path:
            return False, "Lua file path is not configured."
        if not os.path.exists(path):
            return False, f"File not found: {mask_account_in_text(path)}"
        if os.path.isdir(path):
            return False, f"Path is a directory, not a .lua file: {mask_account_in_text(path)}"
        try:
            extracted = extract_file(path, self.config.server, self.config.guild)
        except LuaExtractionError as exc:
            return False, f"Cannot parse Lua file: {mask_account_in_text(exc)}"
        except OSError as exc:
            return False, f"Cannot read Lua file: {mask_account_in_text(exc)}"
        return (
            True,
            "Lua file OK - guild '{}', {} loot wins, {} players.".format(
                extracted["guild_key"],
                len(extracted["loot_wins"]),
                len(extracted["notes"]),
            ),
        )

    def test_connection(self):
        handler = getattr(self.api_client, "test_connection", None)
        if handler is None:
            return False, "API client does not support connection tests."
        try:
            return handler()
        except Exception as exc:
            return False, f"Connection test failed: {exc}"

    # ---------- one-shot processing ----------

    def run_once(self, dry_run=False, baseline=False, path=None):
        path = path or self.config.lua_path
        if not path or not os.path.isfile(path):
            message = f"Lua file not found: {mask_account_in_text(path)}"
            self.logger.warning(message)
            return {"status": "error", "message": message}

        state = self.state_store.load()

        if baseline:
            return self._run_baseline(state, path)

        if dry_run:
            return self._run_dry_run(state, path)

        if state.get("outbox"):
            result = self._send_outbox(state)
            if result["status"] != "sent":
                return result
            state = self.state_store.load()
            try:
                current_hash = "sha256:" + sha256_file(path)
            except OSError:
                current_hash = None
            if current_hash == state.get("last_file_hash"):
                return result

        try:
            file_hash = "sha256:" + sha256_file(path)
        except OSError as exc:
            message = f"Cannot read Lua file: {mask_account_in_text(exc)}"
            self.logger.warning(message)
            return {"status": "error", "message": message}

        if state.get("last_file_hash") == file_hash and state.get("initialized"):
            self.logger.info(
                "File unchanged since last sync (hash matches) - nothing to do."
            )
            return {"status": "no_change"}

        try:
            extracted = extract_file(path, self.config.server, self.config.guild)
        except LuaExtractionError as exc:
            message = f"Cannot parse Lua file: {mask_account_in_text(exc)}"
            self.logger.warning(message)
            self.last_error = message
            return {"status": "error", "message": message}

        sig = file_signature(path)

        if not state.get("initialized") and self.config.bootstrap_mode != "send":
            self._save_baseline(state, extracted, file_hash, sig[0])
            self.logger.info(
                "Initial baseline saved (nothing sent): %d loot wins, %d players.",
                len(extracted["loot_wins"]),
                len(extracted["notes"]),
            )
            return {
                "status": "baseline",
                "loot_wins": len(extracted["loot_wins"]),
                "players": len(extracted["notes"]),
            }

        new_loot = select_new_loot(
            extracted["loot_wins"], state.get("seen_event_ids")
        )
        seen_gain_ids = state.get("seen_gain_ids")
        if seen_gain_ids is None and state.get("initialized"):
            # State created by an older watcher version: treat existing gain
            # rows as already processed so historical data is not posted.
            seen_gain_ids = [
                gain["event_id"] for gain in extracted.get("dkp_gains") or []
            ]
            state["seen_gain_ids"] = prune_seen_event_ids(seen_gain_ids)
            self.logger.info(
                "Migrated watcher state: marked %d existing DKP gain(s) as already processed.",
                len(state["seen_gain_ids"]),
            )
            self.state_store.save(state)
        seen_spend_ids = state.get("seen_spend_ids")
        if seen_spend_ids is None and state.get("initialized"):
            seen_spend_ids = [
                spend["event_id"] for spend in extracted.get("dkp_spends") or []
            ]
            state["seen_spend_ids"] = prune_seen_event_ids(seen_spend_ids)
            self.logger.info(
                "Migrated watcher state: marked %d existing DKP spend(s) as already processed.",
                len(state["seen_spend_ids"]),
            )
            self.state_store.save(state)
        if state.get("initialized") and not state.get("general_session_baselined"):
            # Older watcher versions ignored the addon's "General" session (no
            # raid running): mark its existing entries as processed so history
            # is not posted after the upgrade.
            self._baseline_general_session(state, extracted)
        new_gains = select_new_gains(
            extracted.get("dkp_gains") or [], state.get("seen_gain_ids")
        )
        new_spends = select_new_spends(
            extracted.get("dkp_spends") or [], state.get("seen_spend_ids")
        )
        dkp_updates = compute_dkp_updates(
            extracted["notes"],
            state.get("notes_snapshot"),
            extracted["alts"],
        )

        if not new_loot and not dkp_updates and not new_gains and not new_spends:
            state["last_file_hash"] = file_hash
            state["last_mtime_ns"] = sig[0]
            state["notes_snapshot"] = extracted["notes"]
            state["alts_snapshot"] = extracted["alts"]
            state["initialized"] = True
            self.state_store.save(state)
            self.logger.info(
                "No new loot wins or DKP changes - nothing to send."
            )
            return {"status": "up_to_date"}

        sync_id = str(uuid.uuid4())
        payload = self._build_payload(
            path=path,
            extracted=extracted,
            file_hash=file_hash,
            new_loot=new_loot,
            dkp_updates=dkp_updates,
            new_gains=new_gains,
            new_spends=new_spends,
            sync_id=sync_id,
        )
        meta = {
            "file_hash": file_hash,
            "file_mtime_ns": sig[0],
            "notes_snapshot": extracted["notes"],
            "alts_snapshot": extracted["alts"],
            "new_event_ids": [win["event_id"] for win in new_loot],
            "new_gain_ids": [gain["event_id"] for gain in new_gains],
            "new_spend_ids": [spend["event_id"] for spend in new_spends],
        }
        state["outbox"] = {
            "sync_id": sync_id,
            "payload": payload,
            "meta": meta,
            "attempts": 0,
            "created_at": now_iso(),
        }
        self.state_store.save(state)

        self.logger.info(
            "Sending batch: %d loot win(s), %d DKP update(s), %d DKP gain(s), %d DKP spend(s) (sync_id=%s)",
            len(new_loot),
            len(dkp_updates),
            len(new_gains),
            len(new_spends),
            sync_id,
        )
        result = self._send_outbox(state)
        if result["status"] == "sent":
            result["loot_wins"] = len(new_loot)
            result["dkp_updates"] = len(dkp_updates)
            result["dkp_gains"] = len(new_gains)
            result["dkp_spends"] = len(new_spends)
        return result

    def retry_outbox(self):
        state = self.state_store.load()
        if not state.get("outbox"):
            return {"status": "no_outbox"}
        result = self._send_outbox(state)
        if result["status"] == "sent":
            self._last_signature = None
        return result

    def _run_baseline(self, state, path):
        try:
            extracted = extract_file(path, self.config.server, self.config.guild)
            file_hash = "sha256:" + sha256_file(path)
            sig = file_signature(path)
        except (LuaExtractionError, OSError) as exc:
            message = f"Cannot prepare baseline: {mask_account_in_text(exc)}"
            self.logger.warning(message)
            return {"status": "error", "message": message}

        self._save_baseline(state, extracted, file_hash, sig[0])
        self.logger.info(
            "Baseline saved (nothing sent): %d loot wins, %d players.",
            len(extracted["loot_wins"]),
            len(extracted["notes"]),
        )
        return {
            "status": "baseline",
            "loot_wins": len(extracted["loot_wins"]),
            "players": len(extracted["notes"]),
        }

    def _run_dry_run(self, state, path):
        try:
            extracted = extract_file(path, self.config.server, self.config.guild)
            file_hash = "sha256:" + sha256_file(path)
        except (LuaExtractionError, OSError) as exc:
            message = f"Cannot prepare dry run: {mask_account_in_text(exc)}"
            self.logger.warning(message)
            return {"status": "error", "message": message}

        new_loot = select_new_loot(
            extracted["loot_wins"], state.get("seen_event_ids")
        )
        new_gains = select_new_gains(
            extracted.get("dkp_gains") or [], state.get("seen_gain_ids")
        )
        new_spends = select_new_spends(
            extracted.get("dkp_spends") or [], state.get("seen_spend_ids")
        )
        dkp_updates = compute_dkp_updates(
            extracted["notes"],
            state.get("notes_snapshot"),
            extracted["alts"],
        )
        payload = self._build_payload(
            path=path,
            extracted=extracted,
            file_hash=file_hash,
            new_loot=new_loot,
            dkp_updates=dkp_updates,
            new_gains=new_gains,
            new_spends=new_spends,
            sync_id=str(uuid.uuid4()),
        )
        self.logger.info(
            "Dry run: %d loot win(s), %d DKP update(s), %d DKP gain(s), %d DKP spend(s) would be sent (nothing sent, state unchanged).",
            len(new_loot),
            len(dkp_updates),
            len(new_gains),
            len(new_spends),
        )
        return {
            "status": "dry_run",
            "loot_wins": len(new_loot),
            "dkp_updates": len(dkp_updates),
            "dkp_gains": len(new_gains),
            "dkp_spends": len(new_spends),
            "payload": payload,
        }

    def _baseline_general_session(self, state, extracted):
        gain_ids = [
            gain["event_id"]
            for gain in extracted.get("dkp_gains") or []
            if str(gain.get("event_id") or "").startswith(GENERAL_SESSION_PREFIX)
        ]
        spend_ids = [
            spend["event_id"]
            for spend in extracted.get("dkp_spends") or []
            if str(spend.get("event_id") or "").startswith(GENERAL_SESSION_PREFIX)
        ]
        state["seen_gain_ids"] = prune_seen_event_ids(
            list(state.get("seen_gain_ids") or []) + gain_ids
        )
        state["seen_spend_ids"] = prune_seen_event_ids(
            list(state.get("seen_spend_ids") or []) + spend_ids
        )
        state["general_session_baselined"] = True
        self.state_store.save(state)
        self.logger.info(
            "Migrated watcher state: marked %d existing 'no session' DKP entr(ies) as already processed.",
            len(gain_ids) + len(spend_ids),
        )

    def _save_baseline(self, state, extracted, file_hash, mtime_ns):
        state["last_file_hash"] = file_hash
        state["last_mtime_ns"] = mtime_ns
        state["notes_snapshot"] = extracted["notes"]
        state["alts_snapshot"] = extracted["alts"]
        state["seen_event_ids"] = prune_seen_event_ids(
            list(state.get("seen_event_ids") or [])
            + [win["event_id"] for win in extracted["loot_wins"]]
        )
        state["seen_gain_ids"] = prune_seen_event_ids(
            list(state.get("seen_gain_ids") or [])
            + [gain["event_id"] for gain in extracted.get("dkp_gains") or []]
        )
        state["seen_spend_ids"] = prune_seen_event_ids(
            list(state.get("seen_spend_ids") or [])
            + [spend["event_id"] for spend in extracted.get("dkp_spends") or []]
        )
        state["general_session_baselined"] = True
        state["initialized"] = True
        self.state_store.save(state)

    def _build_payload(
        self,
        path,
        extracted,
        file_hash,
        new_loot,
        dkp_updates,
        sync_id,
        new_gains=None,
        new_spends=None,
    ):
        return {
            "schema_version": 1,
            "sync_id": sync_id,
            "watcher": {
                "id": self.config.watcher_id,
                "account": self.config.account or None,
            },
            "guild": {
                "server": self.config.server,
                "guild": self.config.guild,
            },
            "source": {
                "file": os.path.basename(path),
                "file_hash": file_hash,
                "file_mtime": file_mtime_iso(path),
                "detected_at": now_iso(),
                "qdkp2_discord_last_sync": extracted.get(
                    "qdkp2_discord_last_sync"
                ),
                "qdkp2_discord_last_sync_count": extracted.get(
                    "qdkp2_discord_last_sync_count"
                ),
            },
            "loot_wins": new_loot,
            "dkp_updates": dkp_updates,
            "dkp_gains": new_gains or [],
            "dkp_spends": new_spends or [],
        }

    def _send_outbox(self, state):
        outbox = state.get("outbox")
        if not outbox:
            return {"status": "no_outbox"}

        try:
            response = self.api_client.post_sync(outbox["payload"])
        except ApiClientError as exc:
            return self._mark_outbox_failed(state, outbox, str(exc))
        except Exception as exc:
            return self._mark_outbox_failed(state, outbox, f"{type(exc).__name__}: {exc}")

        meta = outbox.get("meta") or {}
        state["last_file_hash"] = meta.get("file_hash")
        state["last_mtime_ns"] = meta.get("file_mtime_ns")
        state["notes_snapshot"] = meta.get("notes_snapshot") or {}
        state["alts_snapshot"] = meta.get("alts_snapshot") or {}
        state["seen_event_ids"] = prune_seen_event_ids(
            list(state.get("seen_event_ids") or [])
            + list(meta.get("new_event_ids") or [])
        )
        state["seen_gain_ids"] = prune_seen_event_ids(
            list(state.get("seen_gain_ids") or [])
            + list(meta.get("new_gain_ids") or [])
        )
        state["seen_spend_ids"] = prune_seen_event_ids(
            list(state.get("seen_spend_ids") or [])
            + list(meta.get("new_spend_ids") or [])
        )
        state["outbox"] = None
        state["initialized"] = True
        state["last_successful_sync"] = now_iso()
        self.state_store.save(state)

        self.last_sync = state["last_successful_sync"]
        self.last_error = None
        self.logger.info(
            "Sync accepted: sync_id=%s status=%s loot=%s dkp=%s gains=%s spends=%s",
            outbox.get("sync_id"),
            (response or {}).get("status", "accepted")
            if isinstance(response, dict)
            else "accepted",
            len(outbox["payload"].get("loot_wins") or []),
            len(outbox["payload"].get("dkp_updates") or []),
            len(outbox["payload"].get("dkp_gains") or []),
            len(outbox["payload"].get("dkp_spends") or []),
        )
        return {
            "status": "sent",
            "sync_id": outbox.get("sync_id"),
            "response": response,
            "loot_wins": len(outbox["payload"].get("loot_wins") or []),
            "dkp_updates": len(outbox["payload"].get("dkp_updates") or []),
            "dkp_gains": len(outbox["payload"].get("dkp_gains") or []),
            "dkp_spends": len(outbox["payload"].get("dkp_spends") or []),
        }

    def _mark_outbox_failed(self, state, outbox, error_message):
        outbox["attempts"] = int(outbox.get("attempts") or 0) + 1
        outbox["last_error"] = error_message
        state["outbox"] = outbox
        self.state_store.save(state)
        self.last_error = error_message
        self.logger.warning(
            "Sync failed (attempt %d), will retry: %s",
            outbox["attempts"],
            error_message,
        )
        return {
            "status": "retry_pending",
            "attempts": outbox["attempts"],
            "error": error_message,
        }

    # ---------- continuous loop ----------

    @property
    def is_running(self):
        return bool(self._thread and self._thread.is_alive())

    def start(self):
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="qdkp-lua-watcher", daemon=True
        )
        self._thread.start()

    def stop(self, timeout=5.0):
        self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout)
        self._thread = None
        self.status = "idle"

    def _set_status(self, status):
        self.status = status

    def _run_loop(self):
        self.logger.info("Watcher started - watching %s", self.config.lua_path)
        self._set_status("watching")
        self._last_signature = None
        self._missing_logged = False
        self._next_outbox_retry = 0.0

        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception:
                self.logger.exception("Unexpected watcher error")
                self._set_status("error")
            self._stop_event.wait(self.config.poll_interval_seconds)

        self.logger.info("Watcher stopped")
        self._set_status("idle")

    def _tick(self):
        path = self.config.lua_path
        if not path or not os.path.isfile(path):
            if not self._missing_logged:
                self.logger.warning("Waiting for Lua file: %s", path)
                self._missing_logged = True
            self._set_status("waiting for file")
            return
        self._missing_logged = False

        try:
            signature = file_signature(path)
        except OSError:
            return

        if signature != self._last_signature:
            first_check = self._last_signature is None
            self._last_signature = wait_for_stable(
                path, self.config.debounce_seconds
            )
            self.last_file_change = now_iso()
            if first_check:
                self.logger.info(
                    "Checking Lua file: %s (%d bytes)",
                    path,
                    self._last_signature[1],
                )
            else:
                self.logger.info(
                    "File changed: %s (%d bytes) - processing",
                    path,
                    self._last_signature[1],
                )
            self._handle_result(self.run_once())
            return

        state = self.state_store.load()
        if state.get("outbox") and time.monotonic() >= self._next_outbox_retry:
            attempts = int(state["outbox"].get("attempts") or 0)
            delay = min(60.0, 2.0 ** min(attempts, 5))
            self._next_outbox_retry = time.monotonic() + delay
            self._handle_result(self.retry_outbox())

    def _handle_result(self, result):
        status = result.get("status")
        if status == "sent":
            self.last_error = None
            self._set_status("watching")
        elif status == "retry_pending":
            self._set_status("retrying")
        elif status == "error":
            self.last_error = result.get("message")
            self._set_status("error")
        elif status in ("baseline", "up_to_date", "no_change", "dry_run"):
            self._set_status("watching")
