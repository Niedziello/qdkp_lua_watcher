"""Watch several account SavedVariables files at once.

WoW writes QDKP_V2.lua only for the account that is logged in, so a single-file
watcher silently misses every other account. AccountWatcherGroup starts one
WatcherCore per discovered QDKP_V2.lua, each with its own state file and
account name, so whichever account is played is picked up.
"""

import logging
import os
from dataclasses import replace

from core import WatcherCore

logger = logging.getLogger("qdkp_watcher.accounts")

# Highest priority first - a group reports the "worst" member status.
STATUS_ORDER = ("error", "retrying", "watching", "waiting for file", "idle")


def account_from_lua_path(lua_path):
    """Extract the account folder name from ...\\WTF\\Account\\<account>\\..."""
    if not lua_path:
        return ""
    parts = os.path.normpath(lua_path).split(os.sep)
    for index in range(len(parts) - 1):
        if parts[index].lower() == "account" and parts[index + 1]:
            return parts[index + 1]
    return ""


def _safe_file_label(text):
    cleaned = "".join(
        char if char.isalnum() or char in "-_." else "_" for char in text.strip()
    )
    return cleaned or "account"


def per_account_state_file(state_file, label):
    """.../watcher_host.json -> .../watcher_host__NDZL.json"""
    if not state_file:
        return state_file
    base, ext = os.path.splitext(state_file)
    return f"{base}__{_safe_file_label(label)}{ext}"


class AccountWatcherGroup:
    """One WatcherCore per QDKP_V2.lua so every account is covered."""

    def __init__(self, config, lua_paths, core_factory=None):
        self.base_config = config
        self.lua_paths = [path for path in lua_paths if path]
        self._core_factory = core_factory or WatcherCore
        self._members = self._build_members()

    def _config_for(self, path):
        account = account_from_lua_path(path)
        if len(self.lua_paths) > 1:
            label = account or os.path.splitext(os.path.basename(path))[0]
            return replace(
                self.base_config,
                lua_path=path,
                account=account,
                state_file=per_account_state_file(self.base_config.state_file, label),
            )
        return replace(
            self.base_config,
            lua_path=path,
            account=self.base_config.account or account,
        )

    def _build_members(self):
        members = []
        for path in self.lua_paths:
            config = self._config_for(path)
            label = (
                config.account
                or account_from_lua_path(path)
                or os.path.basename(path)
            )
            members.append((label, self._core_factory(config)))
        return members

    @property
    def members(self):
        return list(self._members)

    def member_statuses(self):
        return [(label, core.status) for label, core in self._members]

    @property
    def is_running(self):
        return any(core.is_running for _, core in self._members)

    def start(self):
        if len(self._members) > 1:
            logger.info(
                "Watching %d account files: %s",
                len(self._members),
                ", ".join(config_account(core) for _, core in self._members),
            )
        for _, core in self._members:
            core.start()

    def stop(self, timeout=5.0):
        for _, core in self._members:
            core.stop(timeout)

    @property
    def status(self):
        statuses = {core.status for _, core in self._members}
        for candidate in STATUS_ORDER:
            if candidate in statuses:
                return candidate
        return "idle"

    def _latest(self, attribute):
        values = [
            getattr(core, attribute)
            for _, core in self._members
            if getattr(core, attribute)
        ]
        return max(values) if values else None

    @property
    def last_file_change(self):
        return self._latest("last_file_change")

    @property
    def last_sync(self):
        return self._latest("last_sync")

    @property
    def last_error(self):
        errors = []
        for label, core in self._members:
            if not core.last_error:
                continue
            text = core.last_error if len(self._members) == 1 else f"{label}: {core.last_error}"
            if text not in errors:
                errors.append(text)
        return "; ".join(errors) or None


def config_account(core):
    """Account label of a member core (for logging)."""
    return core.config.account or account_from_lua_path(core.config.lua_path)
