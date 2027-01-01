# QDKP Lua Watcher

Watches the World of Warcraft SavedVariables file `QDKP_V2.lua`, extracts new loot wins and DKP changes, and sends them to the QDKP-Helper HTTP API (`POST /api/v1/dkp/sync`). Includes a simple desktop UI (Tkinter) for non-technical users.

## Requirements

- Python 3.10+ (on Windows, Tkinter is included with the standard installer)
- `pip install -r requirements.txt` (`lupa`, `python-dotenv`)

## Releases (exe)

Tagged versions are built automatically by GitHub Actions and published as a GitHub Release with a standalone `QDKP_lua_watcher.exe` attached (no Python installation needed on the target PC):

```powershell
git tag v1.0.0
git push origin v1.0.0
```

- Workflow: `.github/workflows/release.yml` — runs tests, builds the exe with PyInstaller (`QDKP_lua_watcher.spec`), smoke-tests it, then creates the release and uploads the exe.
- Manual run: GitHub repo → **Actions** → **Build release exe** → *Run workflow* → enter the tag (e.g. `v1.0.0`).
- Local build: `scripts\build_exe.bat` → creates `dist\QDKP_lua_watcher.exe` (same spec).

The exe behaves exactly like `python watcher.py`: config, state and logs are stored in `%APPDATA%\QDKP_lua_watcher\`.

## Quick start (GUI)

```bat
python watcher.py
```

(Or double-click `run_watcher.bat`, or `scripts\start_watcher.bat`.)

Other scripts in `scripts\`:

- `start_watcher.bat` – launch the GUI (uses project `.venv` if present, else system Python)
- `start_watcher_headless.bat` – run the watcher loop without GUI
- `watcher_dry_run.bat` – print the payload without sending or changing state
- `watcher_baseline.bat` – save the current file as baseline without sending
- `build_exe.bat` – build `dist\QDKP_lua_watcher.exe` with PyInstaller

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
- **Loot wins**: charge rows (log type `2` confirmed or type `4` unuploaded) with an item link and `amounts[2]` DKP spent, paired with the closest `Wins the bidding for …` row (type `13`). Manual DKP adjustments without an item link are ignored.
- **DKP gains**: award rows (type `2`/`4` with `amounts[1]` DKP gained) — the entry text (e.g. "Iron Man Bonus") is sent as the gain `reason`, so Discord can show what the DKP was given for.
- **DKP changes**: differences in `note[player] = {total, spent, hours}` vs the previous snapshot.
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
