import logging

from log_utils import AccountMaskFilter, mask_account_in_text

WINDOWS_PATH = (
    r"D:\WoW\world of warcraft 3.3.5a hd\WTF\Account\NDZL\SavedVariables\QDKP_V2.lua"
)


def test_mask_account_in_text_variants():
    masked = mask_account_in_text(WINDOWS_PATH)
    assert "NDZL" not in masked
    assert r"Account\***\SavedVariables" in masked

    forward = "D:/WoW/WTF/Account/NDZL/SavedVariables/QDKP_V2.lua"
    masked_forward = mask_account_in_text(forward)
    assert "NDZL" not in masked_forward
    assert "Account/***/SavedVariables" in masked_forward

    assert mask_account_in_text("C:/other/path") == "C:/other/path"
    assert mask_account_in_text(None) is None


def test_account_mask_filter_masks_record_message():
    record = logging.LogRecord(
        "qdkp_watcher",
        logging.INFO,
        __file__,
        1,
        "File changed: %s",
        (WINDOWS_PATH,),
        None,
    )

    AccountMaskFilter().filter(record)

    message = record.getMessage()
    assert "NDZL" not in message
    assert r"Account\***\SavedVariables" in message


def test_setup_logging_masks_account_in_log_file(tmp_path):
    import watcher

    log_file = tmp_path / "watcher.log"
    logger = logging.getLogger("qdkp_watcher")
    old_handlers = list(logger.handlers)
    old_level = logger.level
    try:
        watcher.setup_logging(str(log_file), console=False)
        logger.info("Checking Lua file: %s", WINDOWS_PATH)
        for handler in logger.handlers:
            handler.flush()
    finally:
        for handler in list(logger.handlers):
            if handler not in old_handlers:
                handler.close()
        logger.handlers[:] = old_handlers
        logger.setLevel(old_level)

    content = log_file.read_text(encoding="utf-8")
    assert "NDZL" not in content
    assert r"Account\***\SavedVariables" in content
