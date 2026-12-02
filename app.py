"""Zapret Monitor entry point. The window and dialogs live in ``ui``."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

import core
from core import config, logging_setup, winutil
from ui.constants import APP_TITLE
from ui.theme import apply_theme
from ui.main_window import MainWindow


def main() -> int:
    logger = logging_setup.setup_logging()
    logger.info("Запуск Zapret Monitor %s", core.__version__)
    logging_setup.install_exception_hooks()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setQuitOnLastWindowClosed(False)
    settings = config.load_config()
    apply_theme(
        app,
        settings.get("theme", "dark"),
        settings.get("accent_color", ""),
        settings.get("ui_scale", 100),
        settings.get("tint_strength", 100),
    )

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

