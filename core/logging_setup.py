"""Persistent application log and crash hooks."""

from __future__ import annotations

import logging
import os
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config

LOGGER_NAME = "zapret_monitor"
LOG_FILE = config.LOG_DIR / "app.log"
_logger: logging.Logger | None = None


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Create the rotating file logger once and return it."""
    global _logger
    if _logger is not None:
        return _logger
    config.ensure_dirs()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"
        )
        file_handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=2_000_000,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        if sys.stderr is not None:
            console = logging.StreamHandler()
            console.setFormatter(formatter)
            logger.addHandler(console)
    _logger = logger
    return logger


def get_logger() -> logging.Logger:
    return _logger or setup_logging()


def log_path() -> Path:
    return LOG_FILE


def tail(lines: int = 200) -> str:
    """Return the last lines of the log for diagnostics."""
    try:
        text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def open_log() -> Path:
    """Open the application log in the default text editor."""
    config.ensure_dirs()
    LOG_FILE.touch(exist_ok=True)
    if os.name != "nt":
        raise OSError("Открытие журнала поддерживается только в Windows")
    os.startfile(str(LOG_FILE))  # type: ignore[attr-defined]
    return LOG_FILE


def install_exception_hooks(notify=None) -> None:
    """Log uncaught exceptions and optionally show them to the user."""

    def handle(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        logger = get_logger()
        logger.error("Необработанное исключение:\n%s", text.rstrip())
        if notify is None:
            return
        try:
            notify(exc_type, exc, text)
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось показать сообщение об ошибке")

    sys.excepthook = handle

    def thread_hook(args) -> None:
        if args.exc_type is SystemExit:
            return
        handle(args.exc_type, args.exc_value, args.exc_traceback)

    threading.excepthook = thread_hook
