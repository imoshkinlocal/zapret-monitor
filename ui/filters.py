"""Strategy toolbar independent of service/testing logic."""

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QWidget


class StrategyFilters(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Найти стратегию…")
        self.search.setAccessibleName("Поиск стратегии по названию")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search, 1)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Фильтр стратегий")
        for title, key in (
            ("Все стратегии", "all"), ("Текущая", "current"),
            ("Лучший результат", "best"), ("Устаревшие", "stale"),
            ("Не проверены", "untested"),
        ):
            self.mode.addItem(title, key)
        layout.addWidget(self.mode)
        self.count = QLabel()
        self.count.setObjectName("sub")
        layout.addWidget(self.count)
        self.search.textChanged.connect(self.changed)
        self.mode.currentIndexChanged.connect(self.changed)

    def apply(self, table):
        query = self.search.text().strip().casefold()
        mode = self.mode.currentData()
        visible = 0
        for row in range(table.rowCount()):
            name = table.item(row, 0)
            score = table.item(row, 1)
            status = table.item(row, 3)
            if name is None or score is None or status is None:
                continue
            statuses = status.data(Qt.ItemDataRole.UserRole) or []
            matches = {
                "all": True,
                "current": "Текущая" in statuses,
                "best": "Лучшая" in statuses,
                "stale": "Устарело" in statuses,
                "untested": score.data(Qt.ItemDataRole.UserRole) < 0,
            }
            show = query in name.text().casefold() and matches.get(mode, True)
            table.setRowHidden(row, not show)
            visible += int(show)
        self.count.setText(f"{visible} из {table.rowCount()}")
        return visible
