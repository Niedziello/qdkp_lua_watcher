import argparse
import json
import logging
import logging.handlers
import os
import sys

from config import get_config_path, load_config
from core import WatcherCore
from log_utils import attach_account_mask

LOG_FORMAT = "%(asctime)s %(levelname)-8s %(message)s"
LOG_DATE_FORMAT = "%H:%M:%S"


def setup_logging(log_file=None, console=True, level=logging.INFO):
    root_logger = logging.getLogger("qdkp_watcher")
    root_logger.setLevel(level)
    root_logger.propagate = False
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    if log_file:
        directory = os.path.dirname(os.path.abspath(log_file))
        if directory:
            os.makedirs(directory, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
        )
        root_logger.addHandler(attach_account_mask(file_handler))

    if console and sys.stdout is not None:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT))
        root_logger.addHandler(attach_account_mask(stream_handler))
    return root_logger


def _print_result(result):
    if sys.stdout is None:
        return
    payload = result.get("payload") if result.get("status") == "dry_run" else None
    printable = {k: v for k, v in result.items() if k != "payload"}
    print(json.dumps(printable, indent=2, ensure_ascii=False))
    if payload is not None:
        print(json.dumps(payload, indent=2, ensure_ascii=False))


def run_headless_loop(config):
    logger = logging.getLogger("qdkp_watcher")
    core = WatcherCore(config)
    errors = core.validate_settings()
    if errors:
        for error in errors:
            logger.error("Configuration error: %s", error)
        return 1

    ok, message = core.validate_lua_path()
    if not ok:
        logger.warning(message)

    core.start()
    try:
        while True:
            core._stop_event.wait(1.0)
    except KeyboardInterrupt:
        logger.info("Stopping watcher...")
    finally:
        core.stop()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="QDKP Lua Watcher")
    parser.add_argument("--headless", action="store_true", help="Run without GUI")
    parser.add_argument(
        "--once", action="store_true", help="Process the file once and exit"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print payload without sending (implies --once)",
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Save current file as baseline without sending (implies --once)",
    )
    parser.add_argument("--config", help="Path to config.json")
    args = parser.parse_args(argv)

    config_path = args.config or get_config_path()
    config = load_config(config_path)
    setup_logging(config.log_file, console=True)

    one_shot = args.once or args.dry_run or args.baseline
    if one_shot:
        core = WatcherCore(config)
        if args.dry_run:
            result = core.run_once(dry_run=True)
        elif args.baseline:
            result = core.run_once(baseline=True)
        else:
            result = core.run_once()
        _print_result(result)
        return 0 if result.get("status") not in ("error", "retry_pending") else 1

    if args.headless:
        return run_headless_loop(config)

    from ui import run_ui

    return run_ui(config, config_path=config_path)


if __name__ == "__main__":
    sys.exit(main())
