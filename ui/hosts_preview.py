"""Preview of the exact hosts change before anything is written."""

from __future__ import annotations

import difflib

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
)

from core import maintenance
from ui.components import fit_window


class HostsPreviewDialog(QDialog):
    """Show the current file, the result and a unified diff."""

    def __init__(
        self,
        current: str,
        proposed: str,
        *,
        title: str = "Изменения hosts",
        accept_label: str = "Записать в hosts",
        note: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        fit_window(self, 940, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(10)

        path = QLabel(f"Файл: {maintenance.HOSTS_PATH}")
        path.setWordWrap(True)
        path.setObjectName("sub")
        layout.addWidget(path)

        hint = QLabel(
            note
            or "Проверьте, что изменится в hosts. Остальные записи остаются на месте. "
            "Вкладка «Различия» показывает только изменённые строки."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        tabs = QTabWidget()
        self.before = QPlainTextEdit()
        self.after = QPlainTextEdit()
        self.diff = QPlainTextEdit()
        for name, widget in (
            ("Сейчас", self.before),
            ("После", self.after),
            ("Различия", self.diff),
        ):
            widget.setReadOnly(True)
            widget.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            tabs.addTab(widget, name)
        layout.addWidget(tabs, 1)

        self.before.setPlainText(current)
        self.after.setPlainText(proposed)
        diff = list(
            difflib.unified_diff(
                current.splitlines(),
                proposed.splitlines(),
                fromfile="hosts сейчас",
                tofile="hosts после",
                lineterm="",
            )
        )
        self.diff.setPlainText("\n".join(diff) if diff else "Изменений нет.")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.rejected.connect(self.reject)
        accept = buttons.addButton(accept_label, QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setAutoDefault(False)
        accept.clicked.connect(self.accept)
        self.accept_button = accept
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)
