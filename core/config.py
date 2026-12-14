"""Persistent settings and test history for Zapret Monitor."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

APP_NAME = "ZapretMonitor"

# Local application data, not the zapret folder: survives updates and re-installs.
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME
ASSETS_DIR = DATA_DIR / "assets"
LOG_DIR = DATA_DIR / "logs"
CONFIG_FILE = DATA_DIR / "config.json"
HISTORY_FILE = DATA_DIR / "history.json"

DEFAULTS: dict[str, Any] = {
    "zapret_dir": r"C:\zapret",
    "custom_icon": "",
    "custom_tray_icon": "",
    "custom_gif": "",
    "theme": "dark",
    "accent_color": "",
    "ui_scale": 100,
    "tint_strength": 100,
    "ui_state": {},
    "check_interval_hours": 6,
    # Lightweight service/winws polling; separate from real strategy checks.
    "watch_service": True,
    "watch_service_seconds": 15,
    "auto_restart_service": True,
    "auto_update": True,
    "full_check_after_update": True,
    "refresh_network_lists": True,
    "confirm_switch": True,
    "minimize_to_tray": True,
    "verify_after_switch": False,
    "start_with_windows": False,
    # Scheduled checks: quick check of the installed strategy every N hours,
    # full check of every strategy every N days at a fixed time.
    "schedule_enabled": True,
    "quick_check_hours": 12,
    "full_check_days": 7,
    "full_check_time": "04:00",
    "catch_up_missed": True,
    "ask_before_scheduled": True,
    "last_quick_ok_iso": "",
    "last_full_ok_iso": "",
    "full_check_anchor_iso": "",
    "snooze_quick_until_iso": "",
    "snooze_full_until_iso": "",
    "last_strategy": "",
    "last_version": "",
    "last_check_iso": "",
    "notified_version": "",
    # GitHub release tag installed by the monitor. Needed because upstream
    # pre-releases do not bump LOCAL_VERSION in service.bat.
    "installed_release_tag": "",
    # LOCAL_VERSION left in service.bat by that install. A different value now
    # means the files were replaced by hand, so the tag must not hide them.
    "installed_release_file_version": "",
    "last_update_iso": "",
    "monitor_notified_version": "",
}


def ensure_dirs() -> None:
    for directory in (DATA_DIR, ASSETS_DIR, LOG_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return fallback


def _write_json(path: Path, payload: Any) -> None:
    ensure_dirs()
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def load_config() -> dict[str, Any]:
    config = dict(DEFAULTS)
    raw = _read_json(CONFIG_FILE, {})
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in config:
                config[key] = value
    return config


def save_config(config: dict[str, Any]) -> None:
    _write_json(CONFIG_FILE, config)


def load_history() -> list[dict[str, Any]]:
    raw = _read_json(HISTORY_FILE, [])
    return raw if isinstance(raw, list) else []


def append_history(entry: dict[str, Any], limit: int = 300) -> None:
    history = load_history()
    history.append(entry)
    _write_json(HISTORY_FILE, history[-limit:])
