"""QDKP WoW Launcher - starts World of Warcraft and the QDKP Lua Watcher together.

The launcher asks for the WoW.exe path once, remembers it, derives the
QDKP_V2.lua SavedVariables file from the WoW folder and starts the watcher
(using the regular watcher settings) right before the game starts.
"""

import argparse
import glob
import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from dataclasses import asdict, dataclass, fields, replace
from tkinter import filedialog, messagebox

from account_watcher import ACTIVE_STATUSES, AccountWatcherGroup, account_from_lua_path
from config import get_app_data_dir, get_config_path, load_config, save_config
from core import WatcherCore
from ui import QueueLogHandler
from watcher import setup_logging

logger = logging.getLogger("qdkp_watcher.launcher")

LAUNCHER_CONFIG_FILENAME = "launcher.json"
WOW_EXE_NAME = "Wow.exe"
QDKP_SAVED_VARIABLES_FILE = "QDKP_V2.lua"
WATCHER_EXE_NAME = "QDKP_lua_watcher.exe"
WATCHER_SCRIPT_NAME = "watcher.py"
EXIT_GRACE_SECONDS = 30.0

# ---------------------------------------------------------------- palette

BG = "#0b0f1a"
CARD = "#131a2c"
CARD_BORDER = "#232d4a"
FIELD_BG = "#0d1424"
TEXT = "#e8edf7"
MUTED = "#8d98b3"
GOLD = "#f5b942"
GOLD_HOVER = "#ffd070"
GOLD_TEXT = "#1c1405"
BLUE = "#24365f"
BLUE_HOVER = "#33508f"
GREEN = "#3ddc84"
AMBER = "#f5b942"
RED = "#ff5c68"
GREY = "#5c6785"
DISABLED_FILL = "#171e31"
DISABLED_TEXT = "#515b76"

FONT_LABEL = ("Segoe UI", 10)
FONT_HINT = ("Segoe UI", 9)
FONT_BUTTON = ("Segoe UI Semibold", 10)
FONT_LAUNCH = ("Segoe UI Semibold", 13, "bold")
FONT_CARD_TITLE = ("Segoe UI Semibold", 8, "bold")
FONT_HEADER_TITLE = ("Segoe UI Semibold", 22, "bold")
FONT_HEADER_SUBTITLE = ("Segoe UI", 10)
FONT_LOG = ("Consolas", 9)

WATCHER_STATUS_TEXT = {
    "idle": "Stopped",
    "watching": "Watching",
    "waiting for file": "Waiting for file...",
    "retrying": "Retrying send...",
    "error": "Error",
    "partial": "Partial",
    "no data": "No QDKP data",
}

WATCHER_STATUS_COLOR = {
    "idle": GREY,
    "watching": GREEN,
    "waiting for file": AMBER,
    "retrying": AMBER,
    "error": RED,
    "partial": AMBER,
    "no data": AMBER,
}


# ---------------------------------------------------------------- launcher settings


@dataclass
class LauncherConfig:
    wow_exe: str = ""
    lua_source: str = ""
    lua_path: str = ""
    auto_start_watcher: bool = True
    stop_watcher_after_exit: bool = True
    watch_all_accounts: bool = True
    minimize_to_tray: bool = True

    def to_dict(self):
        return asdict(self)


def get_launcher_config_path():
    override = os.getenv("QDKP_LAUNCHER_CONFIG")
    if override and override.strip():
        return override.strip()
    return os.path.join(get_app_data_dir(), LAUNCHER_CONFIG_FILENAME)


def load_launcher_config(path=None):
    path = path or get_launcher_config_path()
    raw = {}
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                raw = json.load(f) or {}
        except (OSError, ValueError):
            raw = {}

    valid_keys = {f.name for f in fields(LauncherConfig)}
    values = {}
    for key in valid_keys:
        if key not in raw:
            continue
        value = raw[key]
        if key in (
            "auto_start_watcher",
            "stop_watcher_after_exit",
            "watch_all_accounts",
            "minimize_to_tray",
        ):
            values[key] = bool(value)
        else:
            values[key] = str(value or "").strip()
    return LauncherConfig(**values)


def save_launcher_config(config, path=None):
    path = path or get_launcher_config_path()
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="launcher_", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config.to_dict(), f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return path


# ---------------------------------------------------------------- WoW discovery


def _local_drives():
    """Drive roots of local fixed disks (empty on non-Windows)."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        bitmask = kernel32.GetLogicalDrives()
    except Exception:
        return []
    drives = []
    for index in range(26):
        if not bitmask & (1 << index):
            continue
        root = f"{chr(65 + index)}:\\"
        try:
            if kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                drives.append(root)
        except Exception:
            continue
    return drives


def _registry_wow_paths():
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except ImportError:
        return []
    keys = [
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft",
        ),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Blizzard Entertainment\World of Warcraft",
        ),
        (
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Blizzard Entertainment\World of Warcraft",
        ),
    ]
    paths = []
    for hive, subkey in keys:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "InstallPath")
        except OSError:
            continue
        if value:
            paths.append(str(value))
    return paths


def find_wow_exe(path):
    """Return the Wow.exe path for a file or folder hint, or None."""
    if not path:
        return None
    path = path.strip().strip('"')
    if not path:
        return None
    if path.lower().endswith(".exe"):
        return path if os.path.isfile(path) else None

    directories = [path]
    if os.path.isdir(path):
        try:
            directories += sorted(
                os.path.join(path, name)
                for name in os.listdir(path)
                if name.startswith("_") and os.path.isdir(os.path.join(path, name))
            )
        except OSError:
            pass

    # Prefer the standard _retail_ folder over the legacy root layout.
    directories.sort(key=lambda item: os.path.basename(item).lower() != "_retail_")
    for directory in directories:
        candidate = os.path.join(directory, WOW_EXE_NAME)
        if os.path.isfile(candidate):
            return candidate
    return None


def detect_wow_installations():
    """Best-effort list of Wow.exe paths found on this machine."""
    candidates = list(_registry_wow_paths())
    for drive in _local_drives():
        candidates.append(os.path.join(drive, "World of Warcraft"))
        candidates.append(os.path.join(drive, "Games", "World of Warcraft"))
        candidates.append(os.path.join(drive, "Blizzard", "World of Warcraft"))
        candidates.append(os.path.join(drive, "Program Files", "World of Warcraft"))
        candidates.append(
            os.path.join(drive, "Program Files (x86)", "World of Warcraft")
        )

    found = []
    seen = set()
    for candidate in candidates:
        exe = find_wow_exe(candidate)
        if not exe:
            continue
        key = os.path.normcase(os.path.abspath(exe))
        if key not in seen:
            seen.add(key)
            found.append(exe)
    return found


def find_lua_files(wow_path):
    """Find QDKP_V2.lua files for a Wow.exe, WoW folder, WTF folder or .lua file."""
    if not wow_path:
        return []
    wow_path = wow_path.strip().strip('"')
    if not wow_path or not os.path.exists(wow_path):
        return []

    if os.path.isfile(wow_path):
        if os.path.basename(wow_path).lower() == QDKP_SAVED_VARIABLES_FILE.lower():
            return [os.path.abspath(wow_path)]
        base = os.path.dirname(os.path.abspath(wow_path))
    else:
        base = os.path.abspath(wow_path)

    found = []
    seen = set()

    def add(paths):
        for path in sorted(paths):
            absolute = os.path.abspath(path)
            key = os.path.normcase(absolute)
            if key not in seen:
                seen.add(key)
                found.append(absolute)

    name = os.path.basename(base).lower()
    if name == "wtf":
        add(
            glob.glob(
                os.path.join(
                    base, "Account", "*", "SavedVariables", QDKP_SAVED_VARIABLES_FILE
                )
            )
        )
        return found
    if name == "savedvariables":
        add(glob.glob(os.path.join(base, QDKP_SAVED_VARIABLES_FILE)))
        return found

    roots = [base]
    try:
        for entry in sorted(os.listdir(base)):
            sub = os.path.join(base, entry)
            if entry.startswith("_") and os.path.isdir(sub):
                roots.append(sub)
    except OSError:
        pass

    for root in roots:
        add(
            glob.glob(
                os.path.join(
                    root, "WTF", "Account", "*", "SavedVariables", QDKP_SAVED_VARIABLES_FILE
                )
            )
        )
    return found


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", None) or app_dir()
    return os.path.join(base, *parts)


def find_watcher_exe(directory=None):
    directory = directory or app_dir()
    candidate = os.path.join(directory, WATCHER_EXE_NAME)
    return candidate if os.path.isfile(candidate) else None


def find_watcher_script(directory=None):
    directory = directory or app_dir()
    candidate = os.path.join(directory, WATCHER_SCRIPT_NAME)
    return candidate if os.path.isfile(candidate) else None


# ---------------------------------------------------------------- launching


def launch_wow(wow_exe):
    wow_exe = os.path.abspath(wow_exe)
    return subprocess.Popen([wow_exe], cwd=os.path.dirname(wow_exe))


def format_duration(seconds):
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


# ---------------------------------------------------------------- widgets


def _round_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
    radius = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + radius, y1,
        x2 - radius, y1,
        x2, y1,
        x2, y1 + radius,
        x2, y2 - radius,
        x2, y2,
        x2 - radius, y2,
        x1 + radius, y2,
        x1, y2,
        x1, y2 - radius,
        x1, y1 + radius,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


def _blend(color, other, ratio):
    def channels(value):
        value = value.lstrip("#")
        return [int(value[i : i + 2], 16) for i in (0, 2, 4)]

    first, second = channels(color), channels(other)
    mixed = [round(a + (b - a) * ratio) for a, b in zip(first, second)]
    return "#%02x%02x%02x" % tuple(mixed)


class GradientHeader(tk.Canvas):
    def __init__(self, parent, height=96, title="", subtitle=""):
        super().__init__(parent, height=height, highlightthickness=0, bd=0, bg=BG)
        self._height = height
        self._title = title
        self._subtitle = subtitle
        self.bind("<Configure>", lambda _event: self._redraw())

    def _redraw(self):
        width = max(self.winfo_width(), 1)
        height = self._height
        self.delete("all")

        top, bottom = "#202a4d", BG
        for y in range(height):
            ratio = y / max(height - 1, 1)
            self.create_line(0, y, width, y, fill=_blend(top, bottom, ratio))
        self.create_line(0, height - 1, width, height - 1, fill=CARD_BORDER)

        if width > 420:
            cx, cy = width - 78, height / 2
            for radius, color in ((48, "#1c2542"), (35, "#243156"), (22, "#2b3b68")):
                self.create_oval(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    outline=color, width=2,
                )
            self.create_polygon(
                cx, cy - 9, cx + 9, cy, cx, cy + 9, cx - 9, cy,
                fill="#6b5420", outline=GOLD, width=1,
            )

        self.create_text(
            22, 36, text=self._title, anchor="w", fill=GOLD, font=FONT_HEADER_TITLE
        )
        self.create_text(
            24, 68, text=self._subtitle, anchor="w", fill="#9aa6c4",
            font=FONT_HEADER_SUBTITLE,
        )


class FancyButton(tk.Canvas):
    def __init__(
        self,
        parent,
        text,
        command=None,
        *,
        width=120,
        height=34,
        bg=CARD,
        fill=BLUE,
        fill_hover=BLUE_HOVER,
        fg=TEXT,
        hover_fg=None,
        radius=9,
        font=FONT_BUTTON,
    ):
        super().__init__(
            parent, width=width, height=height, bg=bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self._command = command
        self._fill = fill
        self._fill_hover = fill_hover
        self._fg = fg
        self._hover_fg = hover_fg or fg
        self._radius = radius
        self._font = font
        self._text = text
        self._hovered = False
        self._enabled = True
        self.bind("<Configure>", lambda _event: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _draw(self):
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1 or height <= 1:
            width, height = int(self["width"]), int(self["height"])
        self.delete("all")
        if not self._enabled:
            fill, fg = DISABLED_FILL, DISABLED_TEXT
        elif self._hovered:
            fill, fg = self._fill_hover, self._hover_fg
        else:
            fill, fg = self._fill, self._fg
        _round_rect(self, 1, 1, width - 1, height - 1, self._radius, fill=fill, outline="")
        self.create_text(width / 2, height / 2, text=self._text, fill=fg, font=self._font)

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def set_text(self, text):
        if text == self._text:
            return
        self._text = text
        self._draw()

    def _on_enter(self, _event):
        self._hovered = True
        self._draw()

    def _on_leave(self, _event):
        self._hovered = False
        self._draw()

    def _on_release(self, event):
        if not self._enabled or not self._command:
            return
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        if inside:
            self._command()


class StatusLight(tk.Canvas):
    def __init__(self, parent, size=14, bg=CARD):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._color = GREY
        self._pulse = False
        self._phase = False
        self._oval = self.create_oval(
            2, 2, size - 2, size - 2, fill=self._color, outline=""
        )
        self.after(500, self._tick)

    def set_color(self, color, pulse=False):
        self._color = color
        self._pulse = pulse
        self._phase = False
        self.itemconfigure(self._oval, fill=color)

    def _tick(self):
        try:
            if self._pulse:
                self._phase = not self._phase
                fill = _blend(self._color, BG, 0.5) if self._phase else self._color
            else:
                fill = self._color
            self.itemconfigure(self._oval, fill=fill)
            self.after(500, self._tick)
        except tk.TclError:
            pass


def _card(parent, title):
    outer = tk.Frame(parent, bg=CARD, highlightbackground=CARD_BORDER, highlightthickness=1)
    header = tk.Frame(outer, bg=CARD)
    header.pack(fill="x", padx=14, pady=(10, 0))
    tk.Label(header, text=title.upper(), bg=CARD, fg=GOLD, font=FONT_CARD_TITLE).pack(side="left")
    body = tk.Frame(outer, bg=CARD)
    body.pack(fill="both", expand=True, padx=14, pady=(6, 12))
    return outer, body


def _entry(parent, textvariable):
    return tk.Entry(
        parent,
        textvariable=textvariable,
        bg=FIELD_BG,
        fg=TEXT,
        insertbackground=GOLD,
        relief="flat",
        highlightthickness=1,
        highlightbackground=CARD_BORDER,
        highlightcolor=GOLD,
        disabledbackground=FIELD_BG,
        disabledforeground=MUTED,
        font=FONT_LABEL,
    )


def _checkbox(parent, text, variable, bg=CARD, textvariable=None, command=None):
    return tk.Checkbutton(
        parent,
        text=text,
        variable=variable,
        textvariable=textvariable,
        command=command,
        bg=bg,
        fg=TEXT,
        activebackground=bg,
        activeforeground=TEXT,
        selectcolor=FIELD_BG,
        highlightthickness=0,
        bd=0,
        font=FONT_LABEL,
        cursor="hand2",
    )


# ---------------------------------------------------------------- application


class LauncherApp:
    def __init__(
        self,
        root,
        launcher_config=None,
        launcher_config_path=None,
        watcher_config_path=None,
        tray_factory=None,
    ):
        self.root = root
        self.launcher_config_path = launcher_config_path or get_launcher_config_path()
        self.watcher_config_path = watcher_config_path or get_config_path()
        self.launcher_config = launcher_config or load_launcher_config(
            self.launcher_config_path
        )
        self.watcher_config = load_config(self.watcher_config_path)

        self.log_queue = queue.Queue()
        self.log_handler = None
        self._logging_path = None

        self.core = None
        self.wow_process = None
        self._wow_started = None
        self._wow_exit_text = ""
        self._exit_grace_job = None
        self._exit_grace_deadline = 0.0
        self._lua_cache = ("", [])
        self._closed = False
        self._tray_factory = tray_factory
        self._tray = None
        self._hidden_in_tray = False

        initial_lua = self.launcher_config.lua_path or self.watcher_config.lua_path
        if not initial_lua:
            initial_lua = self._first_lua_for_wow(
                self.launcher_config.lua_source or self.launcher_config.wow_exe
            )

        self.wow_path_var = tk.StringVar(value=self.launcher_config.wow_exe)
        self.lua_source_var = tk.StringVar(value=self.launcher_config.lua_source)
        self.lua_path_var = tk.StringVar(value=initial_lua)
        self.lua_summary_var = tk.StringVar(value="")
        self.lua_paths_var = tk.StringVar(value="")
        self.watch_all_var = tk.BooleanVar(value=self.launcher_config.watch_all_accounts)
        self.watch_all_text_var = tk.StringVar(value="")
        self._advanced_visible = False
        self.auto_start_var = tk.BooleanVar(value=self.launcher_config.auto_start_watcher)
        self.stop_after_exit_var = tk.BooleanVar(
            value=self.launcher_config.stop_watcher_after_exit
        )
        self.minimize_to_tray_var = tk.BooleanVar(
            value=self.launcher_config.minimize_to_tray
        )
        self.wow_status_var = tk.StringVar(value="Not running")
        self.watcher_status_var = tk.StringVar(value="Stopped")
        self.watcher_details_var = tk.StringVar(value="")

        self._build_ui()
        self._attach_logging(self.watcher_config.log_file)
        self._apply_lua_mode()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Unmap>", self._on_window_unmap, add="+")
        self.root.after(150, self._drain_log_queue)
        self.root.after(500, self._poll)

    # ---------- UI construction ----------

    def _build_ui(self):
        self.root.title("QDKP WoW Launcher")
        self.root.configure(bg=BG)
        self.root.geometry("880x920")
        self.root.minsize(820, 850)

        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True)

        GradientHeader(
            main,
            height=96,
            title="QDKP WoW Launcher",
            subtitle="One click \u2014 starts World of Warcraft and the DKP Lua Watcher",
        ).pack(fill="x")

        content = tk.Frame(main, bg=BG)
        content.pack(fill="both", expand=True, padx=16, pady=(12, 14))
        content.columnconfigure(0, weight=1)
        content.rowconfigure(4, weight=1)

        wow_card, wow_body = _card(content, "World of Warcraft")
        wow_card.grid(row=0, column=0, sticky="ew")
        wow_body.columnconfigure(1, weight=1)

        tk.Label(wow_body, text="Wow.exe:", bg=CARD, fg=TEXT, font=FONT_LABEL).grid(
            row=0, column=0, sticky="w", padx=(0, 10), pady=4
        )
        wow_entry = _entry(wow_body, self.wow_path_var)
        wow_entry.grid(row=0, column=1, sticky="ew", pady=4)
        FancyButton(wow_body, "Browse...", self._browse_wow, width=96).grid(
            row=0, column=2, padx=(8, 0), pady=4
        )
        FancyButton(wow_body, "Auto-detect", self._auto_detect_wow, width=110).grid(
            row=0, column=3, padx=(8, 0), pady=4
        )
        tk.Label(
            wow_body,
            text=r"Usually: ...\World of Warcraft\_retail_\Wow.exe",
            bg=CARD,
            fg=MUTED,
            font=FONT_HINT,
        ).grid(row=1, column=1, columnspan=3, sticky="w")

        watcher_card, watcher_body = _card(content, "DKP Lua Watcher")
        watcher_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        watcher_body.columnconfigure(1, weight=1)

        tk.Label(watcher_body, text="Accounts:", bg=CARD, fg=TEXT, font=FONT_LABEL).grid(
            row=0, column=0, sticky="w", padx=(0, 10), pady=4
        )
        self.lua_summary_label = tk.Label(
            watcher_body,
            textvariable=self.lua_summary_var,
            bg=CARD,
            fg=MUTED,
            font=FONT_LABEL,
            justify="left",
            anchor="w",
            wraplength=640,
        )
        self.lua_summary_label.grid(row=0, column=1, columnspan=3, sticky="w", pady=4)
        self.lua_paths_label = tk.Label(
            watcher_body,
            textvariable=self.lua_paths_var,
            bg=CARD,
            fg=MUTED,
            font=FONT_HINT,
            justify="left",
            anchor="w",
            wraplength=700,
        )
        self.lua_paths_label.grid(
            row=1, column=1, columnspan=3, sticky="w", pady=(0, 4)
        )

        self.watch_all_check = _checkbox(
            watcher_body,
            "",
            self.watch_all_var,
            textvariable=self.watch_all_text_var,
            command=self._on_watch_all_toggled,
        )
        self.watch_all_check.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))
        _checkbox(
            watcher_body,
            "Start the watcher automatically when WoW launches",
            self.auto_start_var,
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        _checkbox(
            watcher_body,
            f"Stop the watcher {int(EXIT_GRACE_SECONDS)} s after WoW exits "
            "(gives the final SavedVariables write time to sync)",
            self.stop_after_exit_var,
        ).grid(row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.minimize_to_tray_check = _checkbox(
            watcher_body,
            "Minimize to the system tray (keep running in the background)",
            self.minimize_to_tray_var,
            command=self._on_minimize_to_tray_toggled,
        )
        self.minimize_to_tray_check.grid(
            row=5, column=0, columnspan=4, sticky="w", pady=(4, 0)
        )

        self.advanced_button = FancyButton(
            watcher_body,
            "Advanced \u25be",
            self._toggle_advanced,
            width=124,
            height=28,
            bg=CARD,
            fill=CARD,
            fill_hover=BLUE,
            fg=MUTED,
            hover_fg=TEXT,
            radius=8,
            font=FONT_HINT,
        )
        self.advanced_button.grid(row=6, column=0, columnspan=4, sticky="w", pady=(8, 0))

        self.advanced_frame = tk.Frame(watcher_body, bg=CARD)
        self.advanced_frame.columnconfigure(1, weight=1)
        tk.Label(
            self.advanced_frame, text="WTF folder:", bg=CARD, fg=TEXT, font=FONT_LABEL
        ).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        _entry(self.advanced_frame, self.lua_source_var).grid(
            row=0, column=1, sticky="ew", pady=4
        )
        FancyButton(
            self.advanced_frame, "Browse...", self._browse_wtf, width=96
        ).grid(row=0, column=2, padx=(8, 0), pady=4)
        FancyButton(
            self.advanced_frame, "Clear", self._clear_wtf_source, width=70
        ).grid(row=0, column=3, padx=(8, 0), pady=4)
        tk.Label(
            self.advanced_frame,
            text=r"Optional. Point at ...\World of Warcraft\_retail_\WTF when the automatic detection fails.",
            bg=CARD,
            fg=MUTED,
            font=FONT_HINT,
        ).grid(row=1, column=1, columnspan=3, sticky="w")

        tk.Label(
            self.advanced_frame, text="Single lua file:", bg=CARD, fg=TEXT, font=FONT_LABEL
        ).grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        self.lua_entry = _entry(self.advanced_frame, self.lua_path_var)
        self.lua_entry.grid(row=2, column=1, sticky="ew", pady=4)
        self.lua_browse_button = FancyButton(
            self.advanced_frame, "Browse...", self._browse_lua, width=96
        )
        self.lua_browse_button.grid(row=2, column=2, padx=(8, 0), pady=4)
        self.lua_detect_button = FancyButton(
            self.advanced_frame, "Detect", self._detect_lua, width=70
        )
        self.lua_detect_button.grid(row=2, column=3, padx=(8, 0), pady=4)
        tk.Label(
            self.advanced_frame,
            text="Used only when 'Watch all accounts automatically' is unchecked.",
            bg=CARD,
            fg=MUTED,
            font=FONT_HINT,
        ).grid(row=3, column=1, columnspan=3, sticky="w")

        action_row = tk.Frame(content, bg=BG)
        action_row.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        self.launch_button = FancyButton(
            action_row,
            "\u25b6  LAUNCH WOW",
            self._launch,
            width=250,
            height=52,
            bg=BG,
            fill=GOLD,
            fill_hover=GOLD_HOVER,
            fg=GOLD_TEXT,
            hover_fg=GOLD_TEXT,
            radius=14,
            font=FONT_LAUNCH,
        )
        self.launch_button.pack(side="left")

        secondary = tk.Frame(action_row, bg=BG)
        secondary.pack(side="left", padx=(16, 0))
        self.start_watcher_button = FancyButton(
            secondary, "Start watcher", self._on_start_watcher_clicked, width=124, bg=BG
        )
        self.start_watcher_button.pack(side="left", padx=(0, 8))
        self.stop_watcher_button = FancyButton(
            secondary, "Stop watcher", self._stop_watcher, width=124, bg=BG
        )
        self.stop_watcher_button.pack(side="left", padx=(0, 8))
        FancyButton(
            secondary, "Watcher settings", self._open_watcher_settings, width=136, bg=BG
        ).pack(side="left", padx=(0, 8))
        FancyButton(
            secondary, "Log folder", self._open_log_folder, width=104, bg=BG
        ).pack(side="left")

        status_card, status_body = _card(content, "Live status")
        status_card.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        status_body.columnconfigure(2, weight=1)

        self.wow_light = StatusLight(status_body, bg=CARD)
        self.wow_light.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
        tk.Label(
            status_body, text="World of Warcraft", bg=CARD, fg=MUTED,
            font=FONT_LABEL, width=18, anchor="w",
        ).grid(row=0, column=1, sticky="w")
        tk.Label(
            status_body, textvariable=self.wow_status_var, bg=CARD, fg=TEXT,
            font=FONT_LABEL, anchor="w",
        ).grid(row=0, column=2, sticky="w")

        self.watcher_light = StatusLight(status_body, bg=CARD)
        self.watcher_light.grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
        tk.Label(
            status_body, text="DKP Lua Watcher", bg=CARD, fg=MUTED,
            font=FONT_LABEL, width=18, anchor="w",
        ).grid(row=1, column=1, sticky="w")
        tk.Label(
            status_body, textvariable=self.watcher_status_var, bg=CARD, fg=TEXT,
            font=FONT_LABEL, anchor="w",
        ).grid(row=1, column=2, sticky="w")
        tk.Label(
            status_body,
            textvariable=self.watcher_details_var,
            bg=CARD,
            fg=MUTED,
            font=FONT_HINT,
            justify="left",
            anchor="w",
            wraplength=720,
        ).grid(row=2, column=1, columnspan=2, sticky="w", pady=(4, 0))

        log_card, log_body = _card(content, "Activity log")
        log_card.grid(row=4, column=0, sticky="nsew", pady=(12, 0))
        log_body.rowconfigure(0, weight=1)
        log_body.columnconfigure(0, weight=1)

        self.log_text = tk.Text(
            log_body,
            height=7,
            bg="#0a0f1c",
            fg="#c9d3e6",
            insertbackground="#c9d3e6",
            selectbackground=BLUE_HOVER,
            relief="flat",
            bd=0,
            wrap="word",
            font=FONT_LOG,
            state="disabled",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(
            log_body,
            command=self.log_text.yview,
            bg="#1a2136",
            troughcolor="#0a0f1c",
            activebackground=BLUE_HOVER,
            relief="flat",
            bd=0,
            width=12,
            highlightthickness=0,
        )
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.tag_config("INFO", foreground="#6fb3ff")
        self.log_text.tag_config("WARNING", foreground=GOLD)
        self.log_text.tag_config("ERROR", foreground=RED)
        self.log_text.tag_config("CRITICAL", foreground=RED)
        self.log_text.tag_config("DEBUG", foreground="#6b7794")

    # ---------- logging ----------

    def _attach_logging(self, log_file):
        if not log_file:
            return
        setup_logging(log_file, console=False)
        self.log_handler = QueueLogHandler(self.log_queue)
        logging.getLogger("qdkp_watcher").addHandler(self.log_handler)
        self._logging_path = log_file

    def _drain_log_queue(self):
        if self._closed:
            return
        try:
            while True:
                level, line = self.log_queue.get_nowait()
                self._append_log(level, line)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.root.after(150, self._drain_log_queue)

    def _append_log(self, level, line):
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line + "\n", level)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except tk.TclError:
            pass

    # ---------- paths / detection ----------

    def _first_lua_for_wow(self, wow_path):
        files = find_lua_files(wow_path)
        return files[0] if files else ""

    def _lua_candidates(self):
        """QDKP_V2.lua files to watch - the WTF override wins over Wow.exe detection."""
        source = self.lua_source_var.get().strip().strip('"')
        key = source or self.wow_path_var.get().strip().strip('"')
        cached_key, cached_files = self._lua_cache
        if cached_key == key and cached_files:
            return cached_files
        files = find_lua_files(key)
        self._lua_cache = (key, files)
        return files

    def _apply_lua_mode(self):
        """Enable/disable the single-file widgets and refresh the summary."""
        watch_all = bool(self.watch_all_var.get())
        self.lua_entry.configure(state="disabled" if watch_all else "normal")
        self.lua_browse_button.set_enabled(not watch_all)
        self.lua_detect_button.set_enabled(not watch_all)
        self._update_lua_summary()

    def _on_watch_all_toggled(self):
        self._apply_lua_mode()
        self._save_launcher_config()

    def _set_summary_color(self, color):
        self.lua_summary_label.configure(fg=color)

    def _update_watch_all_text(self, files):
        text = "Watch all accounts automatically"
        if len(files) > 1:
            text += f" ({len(files)} QDKP_V2.lua files)"
        self.watch_all_text_var.set(text)

    def _update_lua_summary(self):
        files = self._lua_candidates()
        self._update_watch_all_text(files)
        source = self.lua_source_var.get().strip()
        has_hint = bool(source or self.wow_path_var.get().strip().strip('"'))
        if not files:
            self.lua_paths_var.set("")
            if has_hint:
                self.lua_summary_var.set(
                    "No QDKP_V2.lua found - open Advanced and point at your WoW WTF folder."
                )
                self._set_summary_color(AMBER)
            else:
                self.lua_summary_var.set(
                    "Select Wow.exe first - your accounts are then detected automatically."
                )
                self._set_summary_color(MUTED)
            return

        accounts = [
            account_from_lua_path(path) or os.path.basename(path) for path in files
        ]
        if self.watch_all_var.get():
            if len(files) > 1:
                text = (
                    f"{len(files)} accounts found: "
                    + ", ".join(accounts)
                    + " - all watched automatically."
                )
            else:
                text = f"Account {accounts[0]} found - watched automatically."
        else:
            current = self.lua_path_var.get().strip()
            chosen = (
                account_from_lua_path(current) or os.path.basename(current)
                if current
                else accounts[0]
            )
            text = f"Watching a single file: {chosen}"
        self.lua_summary_var.set(text)
        self._set_summary_color(GREEN)
        self.lua_paths_var.set(
            "\n".join(
                f"{account}  \u00b7  {path}"
                for account, path in zip(accounts, files)
            )
        )

    def _toggle_advanced(self):
        self._advanced_visible = not self._advanced_visible
        if self._advanced_visible:
            self.advanced_frame.grid(
                row=7, column=0, columnspan=4, sticky="ew", pady=(6, 0)
            )
            self.advanced_button.set_text("Hide advanced \u25b4")
            self.root.update_idletasks()
            needed = self.root.winfo_reqheight()
            if self.root.winfo_height() < needed:
                self.root.geometry(f"{self.root.winfo_width()}x{needed}")
        else:
            self.advanced_frame.grid_remove()
            self.advanced_button.set_text("Advanced \u25be")

    def _browse_wtf(self):
        current = self.lua_source_var.get().strip()
        initialdir = (
            current
            if current and os.path.isdir(current)
            else os.path.dirname(self.wow_path_var.get().strip())
        )
        if not initialdir or not os.path.isdir(initialdir):
            initialdir = os.path.expanduser("~")
        path = filedialog.askdirectory(
            parent=self.root, title="Select the WoW WTF folder", initialdir=initialdir
        )
        if not path:
            return
        self.lua_source_var.set(path)
        self._lua_cache = ("", [])
        files = self._lua_candidates()
        if files:
            logger.info("Using WTF folder %s - found %d QDKP_V2.lua file(s).", path, len(files))
        else:
            logger.warning("No QDKP_V2.lua found under %s", path)
        self._autofill_lua_from_wow()

    def _clear_wtf_source(self):
        self.lua_source_var.set("")
        self._lua_cache = ("", [])
        self._autofill_lua_from_wow()

    def _browse_wow(self):
        current = self.wow_path_var.get().strip()
        initialdir = (
            os.path.dirname(current)
            if current and os.path.isdir(os.path.dirname(current))
            else os.path.expanduser("~")
        )
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Select Wow.exe",
            initialdir=initialdir,
            filetypes=[("World of Warcraft", WOW_EXE_NAME), ("All files", "*.*")],
        )
        if not path:
            return
        self.wow_path_var.set(path)
        self._lua_cache = ("", [])
        self._autofill_lua_from_wow()

    def _auto_detect_wow(self):
        found = detect_wow_installations()
        if not found:
            logger.warning("No World of Warcraft installation found automatically.")
            messagebox.showinfo(
                "Auto-detect",
                "No World of Warcraft installation was found automatically.\n"
                "Use Browse... to select Wow.exe.",
                parent=self.root,
            )
            return
        self.wow_path_var.set(found[0])
        self._lua_cache = ("", [])
        logger.info("Detected World of Warcraft installation: %s", found[0])
        self._autofill_lua_from_wow()

    def _autofill_lua_from_wow(self):
        files = self._lua_candidates()
        current = self.lua_path_var.get().strip()
        if files and (not current or not os.path.isfile(current)):
            self.lua_path_var.set(files[0])
        if len(files) > 1:
            logger.info(
                "Detected %d QDKP_V2.lua files: %s", len(files), ", ".join(files)
            )
        elif files:
            logger.info("Detected QDKP_V2.lua: %s", files[0])
        self._update_lua_summary()
        self._save_launcher_config()

    def _browse_lua(self):
        current = self.lua_path_var.get().strip()
        initialdir = (
            os.path.dirname(current)
            if current and os.path.isdir(os.path.dirname(current))
            else os.path.expanduser("~")
        )
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Select QDKP_V2.lua",
            initialdir=initialdir,
            filetypes=[("QDKP Lua file", "*.lua"), ("All files", "*.*")],
        )
        if not path:
            return
        self.lua_path_var.set(path)
        self._update_lua_summary()
        self._save_launcher_config()

    def _detect_lua(self):
        files = self._lua_candidates()
        if not files:
            self.lua_summary_var.set("No QDKP_V2.lua found - check the WTF folder in Advanced.")
            self._set_summary_color(AMBER)
            return False
        current = self.lua_path_var.get().strip()
        index = -1
        for position, path in enumerate(files):
            if os.path.normcase(path) == os.path.normcase(current):
                index = position
                break
        chosen = files[(index + 1) % len(files)]
        self.lua_path_var.set(chosen)
        self._update_lua_summary()
        self._save_launcher_config()
        return True

    # ---------- settings persistence ----------

    def _save_launcher_config(self):
        config = LauncherConfig(
            wow_exe=self.wow_path_var.get().strip().strip('"'),
            lua_source=self.lua_source_var.get().strip().strip('"'),
            lua_path=self.lua_path_var.get().strip(),
            auto_start_watcher=bool(self.auto_start_var.get()),
            stop_watcher_after_exit=bool(self.stop_after_exit_var.get()),
            watch_all_accounts=bool(self.watch_all_var.get()),
            minimize_to_tray=bool(self.minimize_to_tray_var.get()),
        )
        self.launcher_config = config
        try:
            save_launcher_config(config, self.launcher_config_path)
        except OSError as exc:
            logger.warning("Could not save launcher settings: %s", exc)

    # ---------- watcher control ----------

    def _watcher_running(self):
        return self.core is not None and self.core.is_running

    def _watched_lua_paths(self):
        if self.watch_all_var.get():
            files = self._lua_candidates()
            if files:
                return files
        lua_path = self.lua_path_var.get().strip()
        return [lua_path] if lua_path else []

    def _start_watcher(self):
        """Start the watcher loop(s). Returns a list of configuration errors."""
        if self._watcher_running():
            return []

        config = load_config(self.watcher_config_path)
        paths = self._watched_lua_paths()
        if not paths:
            message = "Lua file path is required."
            logger.warning("Watcher cannot start: %s", message)
            return [message]

        single = len(paths) == 1
        changed = False
        if single:
            if config.lua_path != paths[0]:
                config.lua_path = paths[0]
                changed = True
            if not config.account:
                account = account_from_lua_path(paths[0])
                if account:
                    config.account = account
                    changed = True

        probe = config if single else replace(config, lua_path=paths[0])
        errors = WatcherCore(probe).validate_settings()
        if errors:
            logger.warning("Watcher cannot start: %s", "; ".join(errors))
            return errors

        if changed:
            try:
                save_config(config, self.watcher_config_path)
            except OSError as exc:
                logger.warning("Could not save watcher settings: %s", exc)

        self.watcher_config = config
        self._attach_logging(config.log_file)
        self.core = AccountWatcherGroup(config, paths)
        self.watcher_details_var.set("")
        self.core.start()
        self._update_watcher_status()
        return []

    def _stop_watcher(self):
        self._cancel_exit_grace()
        core = self.core
        if core is not None and core.is_running:
            core.stop()
            logger.info("Watcher stopped.")
        self.core = None
        self.watcher_details_var.set("Watcher stopped.")
        self._update_watcher_status()

    def _on_start_watcher_clicked(self):
        errors = self._start_watcher()
        if errors:
            messagebox.showerror(
                "Watcher",
                "The watcher cannot start yet:\n\n"
                + "\n".join(f"- {error}" for error in errors)
                + "\n\nUse 'Watcher settings' to configure the API URL and token.",
                parent=self.root,
            )

    def _open_watcher_settings(self):
        try:
            exe = find_watcher_exe()
            if exe:
                subprocess.Popen([exe], cwd=os.path.dirname(exe))
                return
            script = find_watcher_script()
            if script:
                subprocess.Popen([sys.executable, script], cwd=os.path.dirname(script))
                return
        except OSError as exc:
            logger.error("Could not open watcher settings: %s", exc)
        messagebox.showinfo(
            "Watcher settings",
            f"{WATCHER_EXE_NAME} was not found next to the launcher.\n"
            "Start the watcher separately to edit the API URL and token.",
            parent=self.root,
        )

    def _open_log_folder(self):
        folder = os.path.dirname(os.path.abspath(self.watcher_config.log_file))
        os.makedirs(folder, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except OSError as exc:
            messagebox.showerror(
                "Log folder", f"Cannot open folder: {exc}", parent=self.root
            )

    # ---------- launching WoW ----------

    def _wow_is_running(self):
        proc = self.wow_process
        return proc is not None and proc.poll() is None

    def _validated_wow_path(self):
        wow_exe = self.wow_path_var.get().strip().strip('"')
        if not wow_exe:
            messagebox.showwarning(
                "Launch", "Select the WoW.exe file first.", parent=self.root
            )
            return ""
        if not os.path.isfile(wow_exe):
            messagebox.showerror(
                "Launch", f"WoW.exe was not found:\n{wow_exe}", parent=self.root
            )
            return ""
        return wow_exe

    def _launch(self):
        if self._closed:
            return
        wow_exe = self._validated_wow_path()
        if not wow_exe:
            return
        self._save_launcher_config()

        if self._wow_is_running():
            messagebox.showinfo(
                "Launch", "World of Warcraft is already running.", parent=self.root
            )
            if self.auto_start_var.get() and not self._watcher_running():
                self._on_start_watcher_clicked()
            return

        if self.auto_start_var.get() and not self._watcher_running():
            errors = self._start_watcher()
            if errors:
                proceed = messagebox.askyesno(
                    "Launch",
                    "The DKP Lua Watcher is not configured yet:\n\n"
                    + "\n".join(f"- {error}" for error in errors)
                    + "\n\nLaunch World of Warcraft anyway?",
                    parent=self.root,
                )
                if not proceed:
                    return

        try:
            self.wow_process = launch_wow(wow_exe)
        except OSError as exc:
            logger.error("Could not launch World of Warcraft: %s", exc)
            messagebox.showerror(
                "Launch",
                f"Could not start World of Warcraft:\n{exc}",
                parent=self.root,
            )
            return

        self._wow_started = time.monotonic()
        self._wow_exit_text = ""
        self._cancel_exit_grace()
        logger.info("Launched World of Warcraft: %s", wow_exe)
        threading.Thread(
            target=self._wait_for_wow_exit,
            args=(self.wow_process,),
            name="qdkp-wow-exit-watch",
            daemon=True,
        ).start()
        self._update_wow_status()

    def _wait_for_wow_exit(self, proc):
        try:
            proc.wait()
        except Exception:
            pass
        try:
            self.root.after(0, lambda: self._on_wow_exit(proc))
        except (tk.TclError, RuntimeError):
            pass

    def _on_wow_exit(self, proc):
        if self._closed or self.wow_process is not proc:
            return
        self._wow_started = None
        self._wow_exit_text = f"Exited at {time.strftime('%H:%M:%S')}"
        logger.info("World of Warcraft exited.")
        if self.stop_after_exit_var.get() and self._watcher_running():
            self._exit_grace_deadline = time.monotonic() + EXIT_GRACE_SECONDS
            logger.info(
                "Watcher will stop in %d s to catch the final SavedVariables write.",
                int(EXIT_GRACE_SECONDS),
            )
            self._exit_grace_job = self.root.after(
                int(EXIT_GRACE_SECONDS * 1000), self._stop_after_grace
            )
        self._update_wow_status()

    def _stop_after_grace(self):
        self._exit_grace_job = None
        self._exit_grace_deadline = 0.0
        if self._closed:
            return
        if self._watcher_running() and not self._wow_is_running():
            self._stop_watcher()

    def _cancel_exit_grace(self):
        self._exit_grace_deadline = 0.0
        if self._exit_grace_job is not None:
            try:
                self.root.after_cancel(self._exit_grace_job)
            except tk.TclError:
                pass
            self._exit_grace_job = None

    # ---------- status ----------

    def _update_wow_status(self):
        if self._wow_is_running():
            elapsed = time.monotonic() - (self._wow_started or time.monotonic())
            self.wow_status_var.set(f"Running for {format_duration(elapsed)}")
            self.wow_light.set_color(GREEN, pulse=True)
        elif self._wow_exit_text:
            self.wow_status_var.set(self._wow_exit_text)
            self.wow_light.set_color(GREY)
        else:
            self.wow_status_var.set("Not running")
            self.wow_light.set_color(GREY)

    def _update_watcher_status(self):
        core = self.core
        if core is not None and core.is_running:
            status = core.status
            members = core.member_statuses() if hasattr(core, "member_statuses") else []
            label = WATCHER_STATUS_TEXT.get(status, status)
            if len(members) > 1:
                active = sum(
                    1 for _account, member_status in members
                    if member_status in ACTIVE_STATUSES
                )
                if 0 < active < len(members):
                    label += f" ({active} of {len(members)} accounts)"
                else:
                    label += f" ({len(members)} accounts)"
            self.watcher_status_var.set(label)
            self.watcher_light.set_color(
                WATCHER_STATUS_COLOR.get(status, AMBER), pulse=status == "watching"
            )
            parts = []
            if len(members) > 1:
                parts.append(
                    "   ".join(
                        f"{account}: {WATCHER_STATUS_TEXT.get(member_status, member_status)}"
                        for account, member_status in members
                    )
                )
            skipped = getattr(core, "skipped_accounts", None) or []
            if skipped:
                parts.append(
                    "Skipped (no QDKP data for this guild): " + ", ".join(skipped)
                )
            if core.last_file_change:
                parts.append(f"Last file change: {core.last_file_change}")
            if core.last_sync:
                parts.append(f"Last sync: {core.last_sync}")
            if core.last_error:
                parts.append(f"Error: {core.last_error}")
            if self._exit_grace_deadline:
                remaining = max(0.0, self._exit_grace_deadline - time.monotonic())
                parts.append(f"Stopping in {int(remaining)} s")
            self.watcher_details_var.set(
                "   |   ".join(parts) if parts else "Starting..."
            )
        else:
            self.watcher_status_var.set(WATCHER_STATUS_TEXT["idle"])
            self.watcher_light.set_color(GREY)

    def _sync_buttons(self):
        running = self._watcher_running()
        self.start_watcher_button.set_enabled(not running)
        self.stop_watcher_button.set_enabled(running)

    def _poll(self):
        if self._closed:
            return
        self._update_wow_status()
        self._update_watcher_status()
        self._sync_buttons()
        self._update_tray_title()
        self.root.after(500, self._poll)

    # ---------- system tray ----------

    def _tray_title(self):
        title = "QDKP WoW Launcher"
        if self._watcher_running():
            title += " \u2014 " + self.watcher_status_var.get()
        return title

    def _update_tray_title(self):
        tray = self._tray
        if tray is None:
            return
        set_title = getattr(tray, "set_title", None)
        if set_title is not None:
            set_title(self._tray_title())

    def _post_to_ui(self, callback):
        """Run a tray callback on the Tk thread."""
        try:
            self.root.after(0, callback)
        except (tk.TclError, RuntimeError):
            pass

    def _resolve_tray_factory(self):
        if self._tray_factory is not None:
            return self._tray_factory
        try:
            from tray import TrayController
        except Exception as exc:
            logger.warning("Tray support is unavailable: %s", exc)
            return None
        self._tray_factory = TrayController
        return self._tray_factory

    def _ensure_tray(self):
        if self._tray is not None:
            return True
        factory = self._resolve_tray_factory()
        if factory is None:
            return False
        try:
            tray = factory(
                on_show=lambda: self._post_to_ui(self._show_from_tray),
                on_launch=lambda: self._post_to_ui(self._launch_from_tray),
                on_exit=lambda: self._post_to_ui(self._exit_from_tray),
                icon_path=resource_path("assets", "QDKP_wow_launcher.ico"),
                title=self._tray_title(),
            )
            started = tray.start()
        except Exception as exc:
            logger.warning("Could not create the tray icon: %s", exc)
            return False
        if not started:
            return False
        self._tray = tray
        return True

    def _stop_tray(self):
        tray, self._tray = self._tray, None
        if tray is None:
            return
        try:
            tray.stop()
        except Exception:
            pass

    def start_tray_if_enabled(self):
        if not self.minimize_to_tray_var.get():
            return False
        return self._ensure_tray()

    def _on_minimize_to_tray_toggled(self):
        self._save_launcher_config()
        if self.minimize_to_tray_var.get():
            self._ensure_tray()
        else:
            self._stop_tray()

    def _on_window_unmap(self, event):
        if self._closed or self._hidden_in_tray:
            return
        if event.widget is not self.root:
            return
        try:
            if self.root.state() != "iconic":
                return
        except tk.TclError:
            return
        if not self.minimize_to_tray_var.get():
            return
        self.root.after_idle(self._hide_to_tray)

    def _hide_to_tray(self):
        if self._closed or self._hidden_in_tray:
            return
        if not self.minimize_to_tray_var.get():
            return
        if not self._ensure_tray():
            logger.warning("Tray icon is not available - keeping a normal taskbar window.")
            return
        self._hidden_in_tray = True
        try:
            self.root.withdraw()
        except tk.TclError:
            self._hidden_in_tray = False
            return
        logger.info("Minimized to the tray - the launcher keeps running in the background.")
        notify = getattr(self._tray, "notify", None)
        if notify is not None:
            notify(
                "The launcher is still running and watching DKP files. "
                "Click the tray icon to bring the window back.",
                "QDKP WoW Launcher",
            )

    def _show_from_tray(self):
        if self._closed:
            return
        self._hidden_in_tray = False
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass
        logger.info("Launcher restored from the tray.")

    def _launch_from_tray(self):
        self._show_from_tray()
        self._launch()

    def _exit_from_tray(self):
        self._show_from_tray()
        self._on_close()

    # ---------- shutdown ----------

    def _on_close(self):
        if self._watcher_running():
            if self._wow_is_running():
                question = (
                    "World of Warcraft is still running.\n"
                    "Closing the launcher stops the DKP Lua Watcher.\n\n"
                    "Stop the watcher and exit?"
                )
            else:
                question = "The watcher is still running.\nStop it and exit?"
            if not messagebox.askokcancel("Exit", question, parent=self.root):
                return
            self.core.stop()
        self._stop_tray()
        self._cancel_exit_grace()
        self._save_launcher_config()
        self._closed = True
        self.root.destroy()


def _apply_window_icon(root):
    icon = resource_path("assets", "QDKP_wow_launcher.ico")
    if os.path.isfile(icon):
        try:
            root.iconbitmap(icon)
        except tk.TclError:
            pass


def run_launcher(launcher_config_path=None, watcher_config_path=None):
    if sys.platform == "win32":
        try:
            from ctypes import windll

            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    _apply_window_icon(root)
    app = LauncherApp(
        root,
        launcher_config_path=launcher_config_path,
        watcher_config_path=watcher_config_path,
    )
    app.start_tray_if_enabled()
    root.mainloop()
    return 0


def self_check(launcher_config_path=None, watcher_config_path=None):
    """Create and destroy the launcher window without launching anything."""
    root = tk.Tk()
    root.withdraw()
    try:
        app = LauncherApp(
            root,
            launcher_config_path=launcher_config_path,
            watcher_config_path=watcher_config_path,
        )
        app._stop_tray()
        app._closed = True
        return 0
    except Exception as exc:  # pragma: no cover - diagnostics only
        logger.exception("Launcher self-check failed")
        try:
            sys.stderr.write(f"self-check failed: {exc}\n")
        except Exception:
            pass
        return 1
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="QDKP WoW Launcher")
    parser.add_argument("--config", help="Path to launcher.json")
    parser.add_argument("--watcher-config", help="Path to the watcher config.json")
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="Open the window, verify it builds and exit",
    )
    args = parser.parse_args(argv)

    if args.self_check:
        return self_check(args.config, args.watcher_config)
    return run_launcher(args.config, args.watcher_config)


if __name__ == "__main__":
    sys.exit(main())
