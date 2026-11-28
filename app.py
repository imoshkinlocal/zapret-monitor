"""Zapret Monitor entry point. The window and dialogs live in ``ui``."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

import core
from core import (
    appupdate,
    config,
    logging_setup,
    maintenance,
    listmerge,
    results,
    safeupdate,
    strategies,
    testrunner,
    versions,
    winutil,
)
from ui.constants import APP_TITLE
from ui.icons import convert_to_ico, make_gear_icon, make_icon, window_icon
from ui.timeutil import fmt_date, human_delta, iso_now, parse_hhmm, parse_iso
from ui.theme import apply_theme
from ui.usage import UsageDialog
from ui.listmerge import ListChangesDialog
from ui.worker import Worker
from ui.main_window import MainWindow
from ui.settings_dialog import SettingsDialog
from ui.strategy_help import StrategyHelpDialog
from ui.lists_dialog import ListsDialog
from ui.maintenance_dialog import MaintenanceDialog


def main() -> int:
    logger = logging_setup.setup_logging()
    logger.info("Запуск Zapret Monitor %s", core.__version__)
    logging_setup.install_exception_hooks()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app, config.load_config().get("theme", "dark"))

    if not winutil.is_admin():
        if winutil.relaunch_as_admin(Path(__file__).resolve(), sys.argv[1:]):
            return 0

    if not winutil.acquire_single_instance():
        QMessageBox.information(
            None,
            APP_TITLE,
            "Zapret Monitor уже запущен.\n"
            "Иконка приложения находится в области уведомлений (трей).",
        )
        return 0

    start_hidden = any(arg in ("--tray", "--minimized") for arg in sys.argv[1:])
    window = MainWindow(admin=winutil.is_admin())

    def show_crash(exc_type, exc, text: str) -> None:
        short = text.splitlines()[-1] if text else str(exc)
        QMessageBox.critical(
            window,
            "Ошибка Zapret Monitor",
            f"Приложение столкнулось с необработанной ошибкой.\n\n"
            f"{short}\n\nПодробности записаны в журнал:\n"
            f"{logging_setup.log_path()}",
        )

    logging_setup.install_exception_hooks(show_crash)
    logger.info("Окно создано, права администратора: %s", window.admin)
    if start_hidden:
        window.hide()
        QTimer.singleShot(
            1500,
            lambda: window._notify(APP_TITLE, "Zapret Monitor запущен в трее."),
        )
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
