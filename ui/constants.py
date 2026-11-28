"""Application title, palette accents and default asset paths."""

from pathlib import Path

from core import winutil

APP_TITLE = "Zapret Monitor"
GREEN = "#2ecc71"
AMBER = "#f1c40f"
RED = "#e74c3c"
GRAY = "#8f7a80"
APP_DIR = winutil.resource_dir()
DEFAULT_ICON_PATH = APP_DIR / "assets" / "app.ico"
DEFAULT_GIF_PATH = APP_DIR / "assets" / "gzpad.gif"
GIF_SIZE = 44
SNOOZE_HOURS = 6
