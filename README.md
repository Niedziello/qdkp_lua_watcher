# QDKP Lua Watcher

Watches the World of Warcraft SavedVariables file `QDKP_V2.lua`, extracts new loot wins and DKP changes, and sends them to the QDKP-Helper HTTP API (`POST /api/v1/dkp/sync`). Includes a simple desktop UI (Tkinter) for non-technical users.

## Requirements

- Python 3.10+ (on Windows, Tkinter is included with the standard installer)
- `pip install -r requirements.txt` (`lupa`, `python-dotenv`)

## Releases (exe)

Tagged versions are built automatically by GitHub Actions and published as a GitHub Release with two standalone exes attached (no Python installation needed on the target PC):

- `QDKP_lua_watcher.exe` – the watcher GUI.
- `QDKP_wow_launcher.exe` – one-click WoW launcher that starts the game and the watcher together (see below).

```powershell
git tag v1.0.0
git push origin v1.0.0
```

- Workflow: `.github/workflows/release.yml` — runs tests, builds both exes with PyInstaller (`QDKP_lua_watcher.spec`, `QDKP_wow_launcher.spec`), smoke-tests them, then creates the release and uploads both exes.
- Manual run: GitHub repo → **Actions** → **Build release exe** → *Run workflow* → enter the tag (e.g. `v1.0.0`).
- Local build: `scripts\build_exe.bat` → creates `dist\QDKP_lua_watcher.exe` and `dist\QDKP_wow_launcher.exe`.

The exes behave exactly like `python watcher.py` / `python launcher.py`: config, state and logs are stored in `%APPDATA%\QDKP_lua_watcher\`.

## WoW Launcher (`QDKP_wow_launcher.exe`)

A small desktop launcher that starts **World of Warcraft** and the **DKP Lua Watcher** with a single click.

1. Point it at your `Wow.exe` (e.g. `...\World of Warcraft\_retail_\Wow.exe`) with **Browse...** or **Auto-detect** (registry + common install folders).
2. All `QDKP_V2.lua` files under `...\WTF\Account\<account>\SavedVariables\` are discovered from that path and the **Accounts** line shows what was found (`2 accounts found: Altbank, NDZL - all watched automatically`). With **Watch all accounts automatically** (default on), every account is watched at the same time – whichever account you log in, its DKP is synced without changing any setting.
3. Press **LAUNCH WOW** – the watcher starts first, then `Wow.exe`. The live status panel shows the game uptime and the watcher state (`Watching`, `Waiting for file...`, `Retrying send...`, `Error`), and the activity log streams the watcher log.

No paths are shown by default. If the accounts cannot be found automatically, open **Advanced ▾** in the DKP Lua Watcher card:

- **WTF folder** – point at `...\World of Warcraft\_retail_\WTF` (a `SavedVariables` folder or a `QDKP_V2.lua` file is accepted too). **Clear** returns to detection from `Wow.exe`.
- **Single lua file** – used only when *Watch all accounts automatically* is unchecked; **Browse...** / **Detect** pick one file, and the launcher writes it into the watcher's `lua_path` (plus `account`, when empty).

Behaviour of the launcher:

- Uses the regular watcher settings (`config.json`): API URL, token, server and guild. If the watcher is not configured yet, the launcher tells you which settings are missing and offers **Watcher settings** (opens `QDKP_lua_watcher.exe` next to the launcher, or `watcher.py` when run from source).
- In watch-all mode one watcher runs per account: each account keeps its own state file (`watcher_<id>__<account>.json`) and sends its own `account` in the payload, so accounts never mix baselines, loot history or retry queues. The status panel lists each account (`NDZL: Watching   Altbank: Watching`).
- `Start the watcher automatically when WoW launches` (default on) starts the watcher together with the game; **Start watcher** / **Stop watcher** control it manually.
- `Stop the watcher 30 s after WoW exits` (default on) keeps the watcher alive briefly after the game closes, so the final SavedVariables write at logout is still synced.
- `Minimize to the system tray` (default on): minimizing the window hides it and keeps the launcher (and its watchers) running in the notification area. The tray icon's menu offers **Show launcher**, **Launch WoW** and **Exit**; a left click restores the window, and the tooltip shows the current watcher status. Uncheck the box to keep the classic taskbar behaviour (no tray icon). Needs `pystray` + `pillow` (see `requirements.txt`); without them the launcher simply falls back to a normal window.
- Launcher settings are stored in `%APPDATA%\QDKP_lua_watcher\launcher.json` (`--config <path>` overrides it, `--watcher-config <path>` points to another watcher `config.json`).
- `QDKP_wow_launcher.exe --self-check` builds the window and exits – used by the release workflow as a smoke test.

## Quick start (GUI)

```bat
python watcher.py
```

(Or double-click `run_watcher.bat`, or `scripts\start_watcher.bat`.)

The WoW launcher can be started the same way:

```bat
python launcher.py
```

(Or double-click `run_launcher.bat`, or `scripts\start_launcher.bat`.)

Other scripts in `scripts\`:

- `start_watcher.bat` – launch the watcher GUI (uses project `.venv` if present, else system Python)
- `start_launcher.bat` – launch the WoW launcher GUI
- `start_watcher_headless.bat` – run the watcher loop without GUI
- `watcher_dry_run.bat` – print the payload without sending or changing state
- `watcher_baseline.bat` – save the current file as baseline without sending
- `build_exe.bat` – build both exes with PyInstaller (`dist\QDKP_lua_watcher.exe`, `dist\QDKP_wow_launcher.exe`)
- `make_icon.py` – regenerate `assets\QDKP_wow_launcher.ico` (pure standard library)

1. **QDKP_V2.lua file** – click `Browse...` and select
   `...\WTF\Account\<account>\SavedVariables\QDKP_V2.lua`.
   The path is validated immediately (file readable, Lua parses, guild found).
2. **API URL** – e.g. `https://dkp.example.com` (or `http://127.0.0.1:21341` for local testing).
3. **API token** – the same value as `API_AUTH_TOKEN` configured in QDKP-Helper.
4. **Watcher ID / Server / Guild** – pre-filled with `Icecrown` / `Wyszczekani`; change if needed.
5. Click **Test connection**, then **Save settings** and **Start**.

The status bar shows `Watching` / `Waiting for file...` / `Retrying send...` / `Error`, plus last file change and last successful sync time. The **Log console** shows live activity (also written to the log file).

Settings are stored in `%APPDATA%\QDKP_lua_watcher\config.json` and logs in `%APPDATA%\QDKP_lua_watcher\logs\watcher_<WATCHER_ID>.log`.

## Headless / CLI

```bat
python watcher.py --headless            :: run loop without GUI
python watcher.py --once                :: process the file once and exit
python watcher.py --dry-run             :: print the payload JSON, do not send, do not change state
python watcher.py --baseline            :: save current file as baseline, do not send
python watcher.py --config C:\path\config.json
```

Configuration for headless mode comes from `config.json` and/or environment variables (`.env` is loaded from the working folder or next to `watcher.py`). Environment variables override `config.json`.

| Variable | Default | Purpose |
|----------|---------|---------|
| `WATCHER_ID` | hostname | unique watcher id (sent in payload) |
| `QDKP_LUA_PATH` | — (required) | path to `QDKP_V2.lua` |
| `QDKP_API_URL` | — | QDKP-Helper base URL |
| `QDKP_API_TOKEN` | — | Bearer token |
| `QDKP_SERVER` | `Icecrown` | guild table prefix (`QDKP2_Data["<Server>-<Guild>"]`) |
| `QDKP_GUILD` | `Wyszczekani` | guild table suffix |
| `QDKP_ACCOUNT` | — | optional account name, sent in payload |
| `POLL_INTERVAL_SECONDS` | `2` | stat polling interval |
| `DEBOUNCE_SECONDS` | `1.5` | wait for file writes to settle |
| `BOOTSTRAP_MODE` | `skip` | first run: `skip` = baseline only; `send` = send current snapshot |
| `HTTP_TIMEOUT_SECONDS` | `10` | API request timeout |
| `MAX_RETRIES` | `5` | retries per request on transient errors |

## How it works

- The file is polled by `mtime_ns`/size. On change the watcher waits for the file to stop changing, hashes it (SHA-256), parses it with `lupa`, and diffs against saved state (`state/watcher_<WATCHER_ID>.json`).
- **Loot wins**: charge rows (log type `2` confirmed or type `4` unuploaded) with an item link and `amounts[2]` DKP spent, paired with the closest `Wins the bidding for …` row (type `13`).
- **DKP spends (non-item)**: charge rows (type `2`/`4` with `amounts[2]` spent) **without** an item link — manual charges; the entry text (e.g. "Bo lamisz") is sent as the spend `reason`, so Discord can show what the DKP was spent for.
- **DKP gains**: award rows (type `2`/`4` with `amounts[1]` DKP gained) — the entry text (e.g. "Iron Man Bonus") is sent as the gain `reason`, so Discord can show what the DKP was given for.
- **DKP changes**: differences in `note[player] = {total, spent, hours}` vs the previous snapshot.
- **No session running**: manual DKP edits made while no raid session is active are stored by the addon in the *General* session (`log["0"]`, no `_NAME`/`_TSTA`/`_KPR`). They are extracted too, with `raid_name: "General"`, no `raid_start_ts`, and the entry's creator as `master`. On the first run after upgrading from a version that skipped that session, its existing entries are marked as processed so old history is not posted.
- New data is POSTed as one batch (`sync_id` idempotency). If sending fails, the batch is kept in the state outbox and retried; the state is only advanced after a `2xx` response.
- First run with `BOOTSTRAP_MODE=skip` records the current file as a baseline and sends nothing (avoids spamming historical loot).

## Development

```bat
pip install -r requirements-dev.txt
python -m pytest
```

## Notes

- WoW only writes SavedVariables on `/reload`, logout, exit, or when the DKP master presses the addon's **sync - dkp discord bot** button (`/qdkpsync`).
- The watcher never modifies the Lua file.
- Log output (log console and log files) masks the WoW account folder name: `WTF\Account\<account>\` is logged as `WTF\Account\***\`.
