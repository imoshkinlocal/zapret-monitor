"""Background worker used for checks and update operations."""

from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QThread, Signal


class Worker(QThread):
    log = Signal(str)
    ok = Signal(object)
    fail = Signal(str)

    def __init__(self, func, parent=None):
        super().__init__(parent)
        self._func = func
        self.cancel = threading.Event()

    def run(self) -> None:
        try:
            result = self._func(self.log.emit, self.cancel)
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"[ERROR] {exc}")
            self.log.emit(traceback.format_exc().strip())
            self.fail.emit(str(exc))
        else:
            self.ok.emit(result)
