"""System tray (notification area) icon for the QDKP WoW Launcher.

pystray is only imported when the tray is actually used, so a missing
optional dependency degrades to "no tray" instead of breaking the launcher.
The icon's menu callbacks run on the pystray thread; callers must marshal
them back to their own UI thread (the launcher posts them with ``root.after``).
"""

import logging
import os

logger = logging.getLogger("qdkp_watcher.tray")

DEFAULT_TITLE = "QDKP WoW Launcher"
ICON_SIZE = 64


def _load_icon_image(icon_path):
    from PIL import Image, ImageDraw

    if icon_path and os.path.isfile(icon_path):
        with Image.open(icon_path) as source:
            image = source.convert("RGBA")
            image.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
            return image.copy()

    image = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        (2, 2, ICON_SIZE - 2, ICON_SIZE - 2), fill=(19, 26, 44, 255), outline=(245, 185, 66, 255), width=4
    )
    draw.ellipse((22, 22, 42, 42), fill=(245, 185, 66, 255))
    return image


class TrayController:
    """Tray icon with a Show / Launch WoW / Exit menu."""

    def __init__(
        self,
        on_show=None,
        on_launch=None,
        on_exit=None,
        icon_path=None,
        title=DEFAULT_TITLE,
    ):
        self._on_show = on_show
        self._on_launch = on_launch
        self._on_exit = on_exit
        self._icon_path = icon_path
        self._title = title
        self._icon = None

    @property
    def started(self):
        return self._icon is not None

    def start(self):
        if self._icon is not None:
            return True
        try:
            import pystray
        except Exception as exc:
            logger.warning("Tray icon unavailable (pystray is not installed): %s", exc)
            return False

        try:
            image = _load_icon_image(self._icon_path)
            items = [
                pystray.MenuItem(
                    "Show launcher", lambda: self._invoke(self._on_show), default=True
                )
            ]
            if self._on_launch is not None:
                items.append(
                    pystray.MenuItem("Launch WoW", lambda: self._invoke(self._on_launch))
                )
            items.append(pystray.Menu.SEPARATOR)
            items.append(
                pystray.MenuItem("Exit", lambda: self._invoke(self._on_exit))
            )
            icon = pystray.Icon(
                "qdkp_wow_launcher", image, self._title, menu=pystray.Menu(*items)
            )
            icon.run_detached()
        except Exception as exc:
            logger.warning("Could not create the tray icon: %s", exc)
            return False

        self._icon = icon
        return True

    def set_title(self, title):
        if not title or title == self._title:
            return
        self._title = title
        icon = self._icon
        if icon is None:
            return
        try:
            icon.title = title
        except Exception:
            pass

    def notify(self, message, title=None):
        icon = self._icon
        if icon is None:
            return
        try:
            icon.notify(message, title or self._title)
        except Exception:
            pass

    def stop(self):
        icon, self._icon = self._icon, None
        if icon is None:
            return
        try:
            icon.stop()
        except Exception:
            pass

    @staticmethod
    def _invoke(callback):
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("Tray action failed")
