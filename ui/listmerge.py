"""Explicit review of list conflicts. Never changes files inside the dialog."""

from pathlib import Path
import difflib

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QTabWidget, QVBoxLayout,
)

from core import listmerge
from .components import fit_window


class ListChangesDialog(QDialog):
    def __init__(self, root, state, parent=None):
        super().__init__(parent)
        self.root = Path(root)
        self.state = state
        self.use_incoming = False
        self.setWindowTitle("Изменения списков — ваша версия сохранена")
        fit_window(self, 900, 650)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Автоматическое объединение этого файла небезопасно. Пока используется ваша версия.\n"
            "Сравните её с новой. «Оставить мою» подтверждает ваши отличия для будущих обновлений. "
            "«Принять из обновления» заменяет файл. Перед выбором будет создана резервная копия."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.choice = QComboBox()
        self.choice.addItems(sorted(rel for rel, entry in state["files"].items() if "pending" in entry))
        layout.addWidget(self.choice)
        self.reason = QLabel()
        self.reason.setWordWrap(True)
        layout.addWidget(self.reason)
        tabs = QTabWidget()
        self.local = QPlainTextEdit()
        self.incoming = QPlainTextEdit()
        self.diff = QPlainTextEdit()
        for name, widget in (("Ваша версия", self.local), ("Из обновления", self.incoming), ("Различия", self.diff)):
            widget.setReadOnly(True)
            tabs.addTab(widget, name)
        layout.addWidget(tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Решить позже")
        buttons.rejected.connect(self.reject)
        keep = buttons.addButton("Оставить мою", QDialogButtonBox.ButtonRole.ActionRole)
        use = buttons.addButton("Принять из обновления", QDialogButtonBox.ButtonRole.ActionRole)
        use.setObjectName("danger")
        keep.clicked.connect(lambda: self._choose(False))
        use.clicked.connect(lambda: self._choose(True))
        keep.setAutoDefault(False)
        use.setAutoDefault(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)
        self.choice.currentTextChanged.connect(self._refresh)
        self._refresh()

    def _choose(self, incoming):
        self.use_incoming = incoming
        self.accept()

    def _refresh(self, *_):
        rel = self.choice.currentText()
        entry = self.state["files"][rel]
        path = self.root / rel
        local = path.read_bytes() if path.is_file() else None
        incoming = listmerge.decode(entry["pending"])
        def text(data):
            return data.decode("utf-8-sig", errors="replace") if data is not None else "[Файл отсутствует / удалён]"
        ours, theirs = text(local), text(incoming)
        self.local.setPlainText(ours)
        self.incoming.setPlainText(theirs)
        self.diff.setPlainText("\n".join(difflib.unified_diff(
            ours.splitlines(), theirs.splitlines(), fromfile="Ваша версия", tofile="Из обновления", lineterm=""
        )))
        self.reason.setText(entry["reason"])
