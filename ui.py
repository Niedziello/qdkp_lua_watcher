import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from api_client import ApiClient
from config import WatcherConfig, default_log_file, default_state_file, save_config
from core import WatcherCore
from log_utils import mask_account_in_text
from lua_extractor import LuaExtractionError, extract_file
from state_store import StateStore

LOG_MAX_LINES = 2000

STATUS_TEXT = {
    "idle": "Idle",
    "watching": "Watching",
    "waiting for file": "Waiting for file...",
    "retrying": "Retrying send...",
    "error": "Error",
}

STATUS_COLOR = {
    "idle": "#888888",
    "watching": "#1a9e4b",
    "waiting for file": "#b26b00",
    "retrying": "#b26b00",
    "error": "#c01c28",
}


class QueueLogHandler(logging.Handler):
    def __init__(self, log_queue):
        super().__init__()
        self.log_queue = log_queue
        self.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-8s %(message)s", "%H:%M:%S")
        )

    def emit(self, record):
        try:
            line = mask_account_in_text(self.format(record))
            self.log_queue.put_nowait((record.levelname, line))
        except Exception:
            pass


class WatcherApp:
    def __init__(self, root, config, config_path=None):
        self.root = root
        self.config = config
        self.config_path = config_path
        self.core = None
        self.log_queue = queue.Queue()
        self.log_handler = None
        self._logging_path = config.log_file
        self._input_widgets = []

        self.lua_path_var = tk.StringVar(value=config.lua_path)
        self.api_url_var = tk.StringVar(value=config.api_url)
        self.api_token_var = tk.StringVar(value=config.api_token)
        self.show_token_var = tk.BooleanVar(value=False)
        self.watcher_id_var = tk.StringVar(value=config.watcher_id)
        self.server_var = tk.StringVar(value=config.server)
        self.guild_var = tk.StringVar(value=config.guild)
        self.account_var = tk.StringVar(value=config.account)
        self.path_status_var = tk.StringVar(value="")
        self.status_text_var = tk.StringVar(value="Idle")
        self.details_var = tk.StringVar(value="Last file change: -   |   Last sync: -")
        self.autoscroll_var = tk.BooleanVar(value=True)

        self._build_ui()
        self._attach_logging(config.log_file)
        self._load_initial_status()
        self._validate_path_field(silent=True)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._drain_log_queue)
        self.root.after(500, self._refresh_status)

    # ---------- UI construction ----------

    def _build_ui(self):
        self.root.title("QDKP Lua Watcher")
        self.root.geometry("860x640")
        self.root.minsize(760, 540)

        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)

        settings = ttk.LabelFrame(main, text="Settings", padding=10)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)

        ttk.Label(settings, text="QDKP_V2.lua file:").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=3
        )
        lua_entry = ttk.Entry(settings, textvariable=self.lua_path_var)
        lua_entry.grid(row=0, column=1, sticky="ew", pady=3)
        self._input_widgets.append(lua_entry)
        self.browse_button = ttk.Button(
            settings, text="Browse...", command=self._browse_lua_file
        )
        self.browse_button.grid(row=0, column=2, padx=(6, 0), pady=3)

        ttk.Label(
            settings,
            text="Hint: WTF\\Account\\<account>\\SavedVariables\\QDKP_V2.lua inside your WoW folder",
            foreground="#666666",
        ).grid(row=1, column=1, columnspan=2, sticky="w")

        self.path_status_label = ttk.Label(settings, textvariable=self.path_status_var)
        self.path_status_label.grid(
            row=2, column=1, columnspan=2, sticky="w", pady=(0, 4)
        )

        ttk.Label(settings, text="API URL:").grid(
            row=3, column=0, sticky="w", padx=(0, 6), pady=3
        )
        api_entry = ttk.Entry(settings, textvariable=self.api_url_var)
        api_entry.grid(row=3, column=1, columnspan=2, sticky="ew", pady=3)
        self._input_widgets.append(api_entry)

        ttk.Label(settings, text="API token:").grid(
            row=4, column=0, sticky="w", padx=(0, 6), pady=3
        )
        token_row = ttk.Frame(settings)
        token_row.grid(row=4, column=1, columnspan=2, sticky="ew", pady=3)
        token_row.columnconfigure(0, weight=1)
        self.token_entry = ttk.Entry(
            token_row, textvariable=self.api_token_var, show="*"
        )
        self.token_entry.grid(row=0, column=0, sticky="ew")
        self._input_widgets.append(self.token_entry)
        ttk.Checkbutton(
            token_row,
            text="Show",
            variable=self.show_token_var,
            command=self._toggle_token_visibility,
        ).grid(row=0, column=1, padx=(6, 0))

        identity = ttk.Frame(settings)
        identity.grid(row=5, column=0, columnspan=3, sticky="ew", pady=3)
        ttk.Label(identity, text="Watcher ID:").grid(row=0, column=0, sticky="w")
        wid_entry = ttk.Entry(identity, textvariable=self.watcher_id_var, width=18)
        wid_entry.grid(row=0, column=1, sticky="w", padx=(4, 14))
        ttk.Label(identity, text="Server:").grid(row=0, column=2, sticky="w")
        server_entry = ttk.Entry(identity, textvariable=self.server_var, width=14)
        server_entry.grid(row=0, column=3, sticky="w", padx=(4, 14))
        ttk.Label(identity, text="Guild:").grid(row=0, column=4, sticky="w")
        guild_entry = ttk.Entry(identity, textvariable=self.guild_var, width=16)
        guild_entry.grid(row=0, column=5, sticky="w", padx=(4, 0))
        self._input_widgets.extend([wid_entry, server_entry, guild_entry])

        button_row = ttk.Frame(settings)
        button_row.grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.save_button = ttk.Button(
            button_row, text="Save settings", command=self._save_settings
        )
        self.save_button.pack(side="left", padx=(0, 6))
        self.start_button = ttk.Button(
            button_row, text="Start", command=self._start_watching
        )
        self.start_button.pack(side="left", padx=(0, 6))
        self.stop_button = ttk.Button(
            button_row, text="Stop", command=self._stop_watching, state="disabled"
        )
        self.stop_button.pack(side="left", padx=(0, 6))
        self.test_button = ttk.Button(
            button_row, text="Test connection", command=self._test_connection
        )
        self.test_button.pack(side="left", padx=(0, 6))
        ttk.Button(
            button_row, text="Open log folder", command=self._open_log_folder
        ).pack(side="left")

        status_frame = ttk.LabelFrame(main, text="Status", padding=10)
        status_frame.pack(fill="x", pady=(8, 0))
        self.status_dot = tk.Label(
            status_frame, text="\u25cf", foreground="#888888", font=("Segoe UI", 14)
        )
        self.status_dot.pack(side="left")
        ttk.Label(
            status_frame,
            textvariable=self.status_text_var,
            font=("Segoe UI", 10, "bold"),
        ).pack(side="left", padx=(6, 12))
        ttk.Label(status_frame, textvariable=self.details_var).pack(side="left")

        log_frame = ttk.LabelFrame(main, text="Log console", padding=6)
        log_frame.pack(fill="both", expand=True, pady=(8, 0))
        toolbar = ttk.Frame(log_frame)
        toolbar.pack(fill="x")
        ttk.Checkbutton(
            toolbar, text="Auto-scroll", variable=self.autoscroll_var
        ).pack(side="left")
        ttk.Button(toolbar, text="Clear", command=self._clear_log).pack(
            side="right"
        )

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            height=12,
            state="disabled",
            wrap="word",
            font=("Consolas", 9),
        )
        self.log_text.pack(fill="both", expand=True, pady=(4, 0))
        self.log_text.tag_config("INFO", foreground="#1a5fb4")
        self.log_text.tag_config("WARNING", foreground="#b26b00")
        self.log_text.tag_config("ERROR", foreground="#c01c28")
        self.log_text.tag_config("CRITICAL", foreground="#c01c28")
        self.log_text.tag_config("DEBUG", foreground="#777777")

    # ---------- logging ----------

    def _attach_logging(self, log_file):
        from watcher import setup_logging

        setup_logging(log_file, console=False)
        self.log_handler = QueueLogHandler(self.log_queue)
        logging.getLogger("qdkp_watcher").addHandler(self.log_handler)
        self._logging_path = log_file

    def _drain_log_queue(self):
        try:
            while True:
                level, line = self.log_queue.get_nowait()
                self._append_log(level, line)
        except queue.Empty:
            pass
        self.root.after(150, self._drain_log_queue)

    def _append_log(self, level, line):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n", level)
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > LOG_MAX_LINES:
            self.log_text.delete("1.0", f"{line_count - LOG_MAX_LINES}.0")
        self.log_text.configure(state="disabled")
        if self.autoscroll_var.get():
            self.log_text.see("end")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ---------- settings helpers ----------

    def _toggle_token_visibility(self):
        self.token_entry.configure(
            show="" if self.show_token_var.get() else "*"
        )

    def _browse_lua_file(self):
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
        self._validate_path_field()

    def _form_config(self):
        old_id = self.config.watcher_id
        new_id = self.watcher_id_var.get().strip()
        base = self.config.to_dict(include_token=True)
        if old_id and new_id and new_id != old_id:
            if os.path.basename(base.get("state_file") or "") == f"watcher_{old_id}.json":
                base["state_file"] = default_state_file(new_id)
            if os.path.basename(base.get("log_file") or "") == f"watcher_{old_id}.log":
                base["log_file"] = default_log_file(new_id)
        base.update(
            {
                "watcher_id": new_id,
                "lua_path": self.lua_path_var.get().strip(),
                "api_url": self.api_url_var.get().strip(),
                "api_token": self.api_token_var.get().strip(),
                "server": self.server_var.get().strip(),
                "guild": self.guild_var.get().strip(),
                "account": self.account_var.get().strip(),
            }
        )
        return WatcherConfig(**base)

    def _validate_path_field(self, silent=False):
        path = self.lua_path_var.get().strip()
        server = self.server_var.get().strip() or self.config.server
        guild = self.guild_var.get().strip() or self.config.guild

        if not path:
            ok, message = False, "Select the QDKP_V2.lua file."
        elif not os.path.exists(path):
            ok, message = False, f"File not found: {mask_account_in_text(path)}"
        else:
            try:
                extracted = extract_file(path, server, guild)
                ok = True
                message = "Lua file OK - guild '{}', {} loot wins, {} players.".format(
                    extracted["guild_key"],
                    len(extracted["loot_wins"]),
                    len(extracted["notes"]),
                )
            except LuaExtractionError as exc:
                ok, message = False, f"Cannot parse Lua file: {mask_account_in_text(exc)}"
            except OSError as exc:
                ok, message = False, f"Cannot read Lua file: {mask_account_in_text(exc)}"

        self.path_status_var.set(message)
        self.path_status_label.configure(foreground="#1a9e4b" if ok else "#c01c28")
        if not silent and not ok:
            logging.getLogger("qdkp_watcher").warning(message)
        return ok, message

    def _apply_and_validate(self, save=False):
        config = self._form_config()
        core = WatcherCore(config)
        errors = core.validate_settings()
        path_ok, path_message = self._validate_path_field()
        if not path_ok and "Lua file path is required" not in " ".join(errors):
            errors.append(path_message)
        if errors:
            for error in errors:
                logging.getLogger("qdkp_watcher").error(error)
            messagebox.showerror(
                "Invalid settings",
                "\n".join(f"- {error}" for error in errors),
                parent=self.root,
            )
            return None

        if save:
            save_config(config, self.config_path)
            self.config = config
            if config.log_file != self._logging_path:
                self._attach_logging(config.log_file)
            logging.getLogger("qdkp_watcher").info(
                "Settings saved to %s", self.config_path or "config.json"
            )
        return config

    def _save_settings(self):
        config = self._apply_and_validate(save=True)
        if config is not None:
            messagebox.showinfo("Settings", "Settings saved.", parent=self.root)

    # ---------- watcher control ----------

    def _start_watching(self):
        if self.core is not None and self.core.is_running:
            return
        config = self._apply_and_validate(save=True)
        if config is None:
            return
        self._attach_logging(config.log_file)
        self.core = WatcherCore(config)
        self.core.start()
        self._set_running_state(True)
        logging.getLogger("qdkp_watcher").info(
            "Watcher started. Watching: %s", config.lua_path
        )

    def _stop_watching(self):
        if self.core is not None:
            self.core.stop()
            logging.getLogger("qdkp_watcher").info("Watcher stopped.")
        self._set_running_state(False)

    def _test_connection(self):
        config = self._form_config()
        if not config.api_url.strip():
            messagebox.showerror(
                "Test connection", "API URL is required.", parent=self.root
            )
            return
        self.status_text_var.set("Testing connection...")
        self.status_dot.configure(foreground="#b26b00")

        def worker():
            client = ApiClient(
                config.api_url,
                config.api_token,
                timeout=config.http_timeout_seconds,
                max_retries=1,
            )
            ok, message = client.test_connection()
            self.root.after(0, lambda: self._after_connection_test(ok, message))

        threading.Thread(target=worker, daemon=True).start()

    def _after_connection_test(self, ok, message):
        logger = logging.getLogger("qdkp_watcher")
        if ok:
            logger.info("Connection test: %s", message)
            messagebox.showinfo("Test connection", message, parent=self.root)
        else:
            logger.warning("Connection test: %s", message)
            messagebox.showerror("Test connection", message, parent=self.root)
        self._refresh_status()

    def _open_log_folder(self):
        folder = os.path.dirname(os.path.abspath(self.config.log_file))
        os.makedirs(folder, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showerror(
                "Open log folder", f"Cannot open folder: {exc}", parent=self.root
            )

    def _set_running_state(self, running):
        state = "disabled" if running else "normal"
        for widget in self._input_widgets:
            widget.configure(state=state)
        self.browse_button.configure(state=state)
        self.save_button.configure(state=state)
        self.test_button.configure(state=state)
        self.start_button.configure(state="disabled" if running else "normal")
        self.stop_button.configure(state="normal" if running else "disabled")

    # ---------- status ----------

    def _load_initial_status(self):
        try:
            store = StateStore(self.config.state_file, self.config.watcher_id)
            state = store.load()
            last_sync = state.get("last_successful_sync") or "-"
        except Exception:
            last_sync = "-"
        self.details_var.set(f"Last file change: -   |   Last sync: {last_sync}")

    def _refresh_status(self):
        core = self.core
        if core is not None and core.is_running:
            status = core.status
            self.status_text_var.set(STATUS_TEXT.get(status, status))
            self.status_dot.configure(foreground=STATUS_COLOR.get(status, "#b26b00"))
            last_change = core.last_file_change or "-"
            last_sync = core.last_sync or "-"
            details = f"Last file change: {last_change}   |   Last sync: {last_sync}"
            if core.last_error:
                details += f"   |   Error: {core.last_error}"
            self.details_var.set(details)
        elif core is not None:
            self.status_text_var.set("Idle")
            self.status_dot.configure(foreground=STATUS_COLOR["idle"])
        else:
            self.status_text_var.set("Idle")
            self.status_dot.configure(foreground=STATUS_COLOR["idle"])
        self.root.after(500, self._refresh_status)

    def _on_close(self):
        if self.core is not None and self.core.is_running:
            confirmed = messagebox.askokcancel(
                "Exit",
                "Watcher is still running. Stop it and exit?",
                parent=self.root,
            )
            if not confirmed:
                return
            self.core.stop()
        self.root.destroy()


def run_ui(config, config_path=None):
    if sys.platform == "win32":
        try:
            from ctypes import windll

            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    WatcherApp(root, config, config_path=config_path)
    root.mainloop()
    return 0
