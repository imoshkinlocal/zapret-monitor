"""Shared imports for the extracted UI modules."""

from __future__ import annotations

import html
import re
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QThread, QTime, QTimer, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QImage,
    QImageWriter,
    QMovie,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core import (
    config,
    maintenance,
    listmerge,
    safeupdate,
    results,
    strategies,
    testrunner,
    versions,
    winutil,
)
from ui.theme import apply_theme, set_tone, theme_colors
from ui.delegates import ResultDelegate, SortableItem, StatusDelegate, ThemeItemDelegate
from ui.components import NoticeBar, close_buttons, fit_window, scroll_page
from ui.filters import StrategyFilters
from ui.usage import UsageDialog
from ui.listmerge import ListChangesDialog
from ui import state as ui_state
from ui.constants import (
    APP_TITLE,
    GREEN,
    AMBER,
    RED,
    GRAY,
    APP_DIR,
    DEFAULT_ICON_PATH,
    DEFAULT_GIF_PATH,
    GIF_SIZE,
    SNOOZE_HOURS,
)
from ui.timeutil import fmt_date, parse_iso, iso_now, parse_hhmm, human_delta
from ui.icons import make_icon, make_gear_icon, window_icon, convert_to_ico
from ui.worker import Worker


class ListsDialog(QDialog):
    """Editor for the txt files in ``<zapret>\\lists``."""

    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Изменение листов")
        fit_window(self, 900, 560)
        self._folder = maintenance.lists_dir(zapret_dir)
        self._current: Path | None = None
        self._current_row = -1
        self._dirty = False
        self._loading = False


        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        path_label = QLabel(f"Папка: {self._folder}")
        path_label.setObjectName("sub")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(path_label)

        self.notice = NoticeBar()
        layout.addWidget(self.notice)
        body = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setMinimumWidth(180)
        self.editor = QPlainTextEdit()
        self.editor.setTabStopDistance(28)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setPlaceholderText("Выберите файл списка слева.")
        body.addWidget(self.list)
        body.addWidget(self.editor)
        body.setSizes([260, 580])
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)

        footer = QHBoxLayout()
        self.status = QLabel("—")
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        open_button = QPushButton("Открыть папку")
        open_button.clicked.connect(self._open_folder)
        footer.addWidget(open_button)
        reload_button = QPushButton("Отменить правки")
        reload_button.clicked.connect(self._reload)
        footer.addWidget(reload_button)
        self.save_button = QPushButton("Сохранить")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self._save_clicked)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        layout.addWidget(close_buttons(self, self._close_clicked))

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.editor.textChanged.connect(self._on_text_changed)
        self._populate()
        if self.list.count():
            self.list.setCurrentRow(0)

    def _populate(self) -> None:
        self._loading = True
        self.list.clear()
        files: list[Path] = []
        if self._folder.is_dir():
            files = sorted(
                self._folder.glob("*.txt"),
                key=lambda item: (
                    not item.name.endswith("-user.txt"),
                    item.name.lower(),
                ),
            )
        for path in files:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.list.addItem(item)
        self._loading = False

    def _load(self, row: int) -> None:
        item = self.list.item(row)
        if item is None:
            self._current = None
            self.editor.setPlainText("")
            self.status.setText("—")
            self.save_button.setEnabled(False)
            return
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, "Листы", f"Не удалось прочитать {path}:\n{exc}")
            text = ""
        self._loading = True
        self.editor.setPlainText(text)
        self._loading = False
        self._current = path
        self._dirty = False
        self.save_button.setEnabled(False)
        self._update_status()

    def _update_status(self) -> None:
        if self._current is None:
            self.status.setText("—")
            return
        text = self.editor.toPlainText()
        lines = text.count("\n")
        if text and not text.endswith("\n"):
            lines += 1
        extra = " · изменения не сохранены" if self._dirty else ""
        self.status.setText(f"{self._current.name}: строк {lines}{extra}")

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        self._dirty = True
        self.save_button.setEnabled(True)
        self._update_status()

    def _on_row_changed(self, row: int) -> None:
        if self._loading:
            return
        if not self._maybe_save():
            self._loading = True
            self.list.setCurrentRow(self._current_row)
            self._loading = False
            return
        self._current_row = row
        self._load(row)

    def _maybe_save(self) -> bool:
        if not self._dirty or self._current is None:
            return True
        answer = QMessageBox.question(
            self,
            "Несохранённые изменения",
            f"Сохранить изменения в {self._current.name}?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._save()
        if answer == QMessageBox.StandardButton.Discard:
            return True
        return False

    def _save(self) -> bool:
        if self._current is None:
            return True
        try:
            text = self.editor.toPlainText()
            if text and not text.endswith("\n"):
                text += "\n"
            self._current.write_text(text, encoding="utf-8", newline="\n")
        except OSError as exc:
            QMessageBox.warning(self, "Листы", f"Не удалось сохранить:\n{exc}")
            return False
        self._dirty = False
        self.save_button.setEnabled(False)
        self._update_status()
        return True

    def _save_clicked(self) -> None:
        if self._save():
            if self._current is not None:
                self.status.setText(f"{self._current.name}: сохранено")
                self.notice.show_message("Списки", f"Файл {self._current.name} сохранён.")

    def _reload(self) -> None:
        if self._current_row >= 0:
            self._load(self._current_row)

    def _open_folder(self) -> None:
        try:
            winutil.open_folder(self._folder)
        except OSError as exc:
            QMessageBox.warning(self, "Листы", str(exc))

    def _close_clicked(self) -> None:
        if self._maybe_save():
            self.accept()

    def reject(self) -> None:
        if self._maybe_save():
            super().reject()
