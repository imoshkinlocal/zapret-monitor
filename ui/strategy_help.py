"""Reference for the strategy configs found in the zapret folder."""

from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
)

from core import strategies
from ui.components import close_buttons, fit_window


class StrategyHelpDialog(QDialog):
    """What each strategy does and which packets it substitutes."""
    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Справка по стратегиям")
        fit_window(self, 940, 560)
        self._root = Path(zapret_dir)
        self._paths = (
            strategies.list_strategies(self._root) if self._root.is_dir() else []
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        body = QSplitter(Qt.Orientation.Horizontal)

        self.list = QListWidget()
        self.list.setMinimumWidth(180)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        body.addWidget(self.list)
        body.addWidget(self.text)
        body.setSizes([260, 640])
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)

        hint = QLabel(
            "Описание строится из содержимого .bat: приёмы, маскировка и точки "
            "разреза. После обновления zapret справка обновится сама."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        layout.addWidget(close_buttons(self))

        for path in self._paths:
            item = QListWidgetItem(path.stem)
            item.setToolTip(strategies.describe_strategy(path))
            self.list.addItem(item)
        self.list.currentRowChanged.connect(self._render)
        if self._paths:
            self.list.setCurrentRow(0)
        else:
            self._render(-1)

    def _render(self, row: int) -> None:
        if row < 0 or row >= len(self._paths):
            self.text.setHtml(
                "<p>Стратегий не найдено. "
                "Проверьте папку zapret в настройках.</p>"
            )
            return
        path = self._paths[row]
        facts = strategies.strategy_facts(path)
        rows = [
            ("Приёмы", " + ".join(facts.technique_labels) or "—"),
            ("Подменяет", ", ".join(facts.substitutes) or "—"),
            ("Маскировка", ", ".join(facts.fooling_labels) or "—"),
        ]
        if facts.seqovl:
            rows.append(("Перекрытие", "/".join(facts.seqovl)))
        if facts.split_pos:
            rows.append(("Точка разреза", "/".join(facts.split_pos)))
        if facts.repeats:
            rows.append(("Повторов", str(facts.repeats)))
        if facts.fake_sni:
            rows.append(("Автогенерация SNI", "да"))
        table = "".join(
            "<tr>"
            f"<td style='padding:3px 16px 3px 0;font-weight:600'>{html.escape(key)}</td>"
            f"<td>{html.escape(value)}</td>"
            "</tr>"
            for key, value in rows
        )
        self.text.setHtml(
            f"<h2 style='margin:0 0 4px 0'>{html.escape(path.stem)}</h2>"
            f"<p style='margin:0 0 8px 0'>{html.escape(facts.title)}</p>"
            f"<p>{html.escape(facts.description)}</p>"
            f"<table cellspacing='0'>{table}</table>"
        )

