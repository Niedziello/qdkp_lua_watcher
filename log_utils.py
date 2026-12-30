import logging
import re

_ACCOUNT_SEGMENT_RE = re.compile(r"(Account[\\/])([^\\/]+)([\\/])", re.IGNORECASE)


def mask_account_in_text(text):
    if text is None:
        return text
    return _ACCOUNT_SEGMENT_RE.sub(r"\1***\3", str(text))


class AccountMaskFilter(logging.Filter):
    r"""Masks WoW account folder names (WTF\Account\<account>\) in log records."""

    def filter(self, record):
        try:
            message = record.getMessage()
            masked = mask_account_in_text(message)
            if masked != message:
                record.msg = masked
                record.args = ()
        except Exception:
            pass
        return True


def attach_account_mask(handler):
    if handler is not None:
        handler.addFilter(AccountMaskFilter())
    return handler
