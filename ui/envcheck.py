"""Readable environment check: what is missing before zapret can work."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from core import maintenance
from ui.components import close_buttons, fit_window
from ui.theme import theme_colors


def _plural(count: int, one: str, few: str, many: str) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return one
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return few
    return many


class EnvironmentDialog(QDialog):
    """Run maintenance.environment_checks and show problems first."""

    def __init__(self, zapret_dir: str | Path, parent=None):
        super().__init__(parent)
        self._root = Path(zapret_dir)
        self._items: list[maintenance.CheckItem] = []
        self.setWindowTitle("Проверка окружения")
        fit_window(self, 820, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(10)

        self.summary = QLabel("Проверяю окружение…")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("Здесь появится список проверок.")
        layout.addWidget(self.text, 1)

        row = QHBoxLayout()
        self.run_button = QPushButton("Проверить снова")
        self.run_button.setObjectName("primary")
        self.run_button.clicked.connect(self._run)
        row.addWidget(self.run_button)
        copy_button = QPushButton("Скопировать отчёт")
        copy_button.clicked.connect(self._copy)
        row.addWidget(copy_button)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = close_buttons(self)
        layout.addWidget(buttons)

        QTimer.singleShot(0, self._run)

    # ------------------------------------------------------------- checking
    def _run(self) -> None:
        self.run_button.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._items = maintenance.environment_checks(self._root)
        except Exception as exc:  # noqa: BLE001 - the dialog must stay usable
            self._items = [
                maintenance.CheckItem(
                    "error",
                    "Не удалось выполнить проверку",
                    str(exc),
                    "Повторите попытку или посмотрите журнал приложения",
                )
            ]
        finally:
            QApplication.restoreOverrideCursor()
            self.run_button.setEnabled(True)
        self._render()

    # -------------------------------------------------------------- display
    def _render(self) -> None:
        theme = theme_colors()
        colors = {
            "ok": theme["success"],
            "warn": theme["warning"],
            "error": theme["error"],
            "info": theme["muted"],
        }
        marks = {"ok": "✓", "warn": "!", "error": "✕", "info": "·"}

        problems = [item for item in self._items if item.level in ("error", "warn")]
        passed = [item for item in self._items if item.level in ("ok", "info")]
        errors = sum(1 for item in problems if item.level == "error")
        warnings = len(problems) - errors

        if errors:
            headline = (
                f"Нашёл {errors} "
                + _plural(errors, "ошибку", "ошибки", "ошибок")
            )
            if warnings:
                headline += (
                    f" и {warnings} "
                    + _plural(warnings, "замечание", "замечания", "замечаний")
                )
            headline += ". Исправьте их, иначе zapret может не работать."
            color = theme["error"]
        elif warnings:
            headline = (
                f"Есть {warnings} "
                + _plural(warnings, "замечание", "замечания", "замечаний")
                + ". Zapret обычно работает, но лучше проверить."
            )
            color = theme["warning"]
        else:
            headline = f"Всё в порядке. Проверено пунктов: {len(self._items)}."
            color = theme["success"]
        self.summary.setText(headline)
        self.summary.setStyleSheet(f"color: {color}; font-weight: 600;")

        parts: list[str] = []
        if problems:
            parts.append("<h3 style='margin:0 0 6px 0'>Что не так</h3>")
            for item in problems:
                parts.append(
                    f"<p style='margin:8px 0 2px 0'>"
                    f"<span style='color:{colors[item.level]}'>"
                    f"{marks[item.level]}</span> <b>{html.escape(item.title)}</b></p>"
                )
                if item.detail:
                    parts.append(
                        f"<p style='margin:0 0 0 18px'>{html.escape(item.detail)}</p>"
                    )
                if item.action:
                    parts.append(
                        "<p style='margin:2px 0 0 18px;color:"
                        f"{theme['muted']}'>Что сделать: {html.escape(item.action)}</p>"
                    )
        if passed:
            parts.append("<h3 style='margin:16px 0 6px 0'>Остальное в порядке</h3>")
            for item in passed:
                detail = f" {html.escape(item.detail)}" if item.detail else ""
                parts.append(
                    f"<p style='margin:4px 0;color:{colors[item.level]}'>"
                    f"{marks[item.level]} {html.escape(item.title)}{detail}</p>"
                )
        self.text.setHtml("".join(parts))

    def report_text(self) -> str:
        lines = ["Проверка окружения Zapret Monitor", str(self._root), ""]
        marks = {"ok": "[ok]", "warn": "[!]", "error": "[x]", "info": "[i]"}
        for item in self._items:
            lines.append(f"{marks.get(item.level, '[?]')} {item.title}")
            if item.detail:
                lines.append(f"    {item.detail}")
            if item.action:
                lines.append(f"    Что сделать: {item.action}")
        return "\n".join(lines)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.report_text())
