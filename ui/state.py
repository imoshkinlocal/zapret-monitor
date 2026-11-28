"""Versioned JSON-friendly layout state; no service settings or Qt registries."""

import base64
import binascii

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QApplication


def encode(value):
    return base64.b64encode(bytes(value)).decode("ascii")


def decode(value):
    if not isinstance(value, str) or len(value) > 100000:
        return QByteArray()
    try:
        return QByteArray(base64.b64decode(value, validate=True))
    except (ValueError, binascii.Error):
        return QByteArray()


def capture(window):
    return {
        "version": 1,
        "geometry": encode(window.saveGeometry()),
        "strategies_header": encode(window.strat_table.horizontalHeader().saveState()),
        "history_header": encode(window.table.horizontalHeader().saveState()),
        "activity_splitter": encode(window.activity_splitter.saveState()),
        "tab": window.tabs.currentIndex(),
        "filter": window.strategy_filter.currentData(),
    }


def restore(window, state):
    if not isinstance(state, dict) or state.get("version") != 1:
        return
    geometry = decode(state.get("geometry"))
    if not geometry.isEmpty():
        window.restoreGeometry(geometry)
        # A monitor may have been disconnected or its scale changed.
        frame = window.frameGeometry()
        screens = QApplication.screens()
        if not any(screen.availableGeometry().contains(frame.center()) for screen in screens):
            available = window.screen().availableGeometry()
            window.move(available.topLeft())
        available = window.screen().availableGeometry()
        window.resize(min(window.width(), available.width()), min(window.height(), available.height()))
    for widget, key in (
        (window.strat_table.horizontalHeader(), "strategies_header"),
        (window.table.horizontalHeader(), "history_header"),
        (window.activity_splitter, "activity_splitter"),
    ):
        data = decode(state.get(key))
        if not data.isEmpty():
            widget.restoreState(data)
    index = state.get("tab")
    if type(index) is int and 0 <= index < window.tabs.count():
        window.tabs.setCurrentIndex(index)
    index = window.strategy_filter.findData(state.get("filter"))
    if index >= 0:
        window.strategy_filter.setCurrentIndex(index)
