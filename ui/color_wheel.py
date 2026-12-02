"""Circular hue and saturation picker for the accent color."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QPainter,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from .theme import theme_colors

_MIN_SATURATION = 0.18
_SWATCH_COLORS = (
    "#c22633", "#e0a100", "#2fbf71", "#0f9b9b", "#2563bf", "#7a5cff", "#d63384",
)
_SWATCH_STEP = 28
_SWATCH_RADIUS = 10.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class ColorWheel(QWidget):
    colorChanged = Signal(QColor)

    def __init__(self, color: str = "#c22633", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        if not self._color.isValid():
            self._color = QColor("#c22633")
        self.setMinimumSize(140, 140)
        self.setMaximumSize(176, 176)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Круг выбора акцентного цвета")
        self.setAccessibleDescription(
            "Стрелки меняют оттенок и насыщенность, цвет применяется сразу"
        )

    def sizeHint(self) -> QSize:
        return QSize(148, 148)

    def color(self) -> QColor:
        return QColor(self._color)

    def set_color(self, color, emit: bool = False) -> None:
        value = QColor(color)
        if not value.isValid():
            return
        self._color = value
        self.update()
        if emit:
            self.colorChanged.emit(self.color())

    def _geometry(self) -> tuple[QPointF, float]:
        side = max(24.0, min(self.width(), self.height()) - 12.0)
        return QPointF(self.width() / 2.0, self.height() / 2.0), side / 2.0

    def _pick(self, position: QPointF) -> None:
        center, radius = self._geometry()
        delta_x = position.x() - center.x()
        delta_y = center.y() - position.y()
        distance = math.hypot(delta_x, delta_y)
        hue = math.atan2(delta_y, delta_x) / (2.0 * math.pi) % 1.0
        saturation = _clamp(distance / radius, _MIN_SATURATION, 1.0)
        self.set_color(QColor.fromHsvF(hue, saturation, 1.0), emit=True)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center, radius = self._geometry()
        rect = QRectF(
            center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0
        )

        hues = QConicalGradient(center, 0.0)
        for step in range(13):
            position = min(step / 12.0, 0.9999)
            hues.setColorAt(position, QColor.fromHsvF(position, 1.0, 1.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(hues)
        painter.drawEllipse(rect)

        light = QRadialGradient(center, radius)
        light.setColorAt(0.0, QColor(255, 255, 255, 255))
        light.setColorAt(0.55, QColor(255, 255, 255, 120))
        light.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(light)
        painter.drawEllipse(rect)

        colors = theme_colors()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(colors["border"]), 1.0))
        painter.drawEllipse(rect)

        hue, saturation, _value, _alpha = self._color.getHsvF()
        if hue < 0:
            hue = 0.0
        angle = hue * 2.0 * math.pi
        marker = QPointF(
            center.x() + math.cos(angle) * saturation * radius,
            center.y() - math.sin(angle) * saturation * radius,
        )
        painter.setPen(QPen(QColor(0, 0, 0, 200), 3.0))
        painter.drawEllipse(marker, 7.0, 7.0)
        painter.setPen(QPen(QColor(255, 255, 255, 255), 1.5))
        painter.drawEllipse(marker, 7.0, 7.0)

        if self.hasFocus():
            painter.setPen(QPen(QColor(colors["focus"]), 2.0))
            painter.drawEllipse(rect.adjusted(-3.0, -3.0, 3.0, 3.0))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._pick(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._pick(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event) -> None:
        hue, saturation, _value, _alpha = self._color.getHsvF()
        if hue < 0:
            hue = 0.0
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = 1.0 / 72.0 if key == Qt.Key.Key_Right else -1.0 / 72.0
            hue = (hue + step) % 1.0
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 0.05 if key == Qt.Key.Key_Up else -0.05
            saturation = _clamp(saturation + step, _MIN_SATURATION, 1.0)
        else:
            super().keyPressEvent(event)
            return
        self.set_color(QColor.fromHsvF(hue, saturation, 1.0), emit=True)
        event.accept()

    def focusInEvent(self, event) -> None:
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self.update()
        super().focusOutEvent(event)


class AccentSwatches(QWidget):
    """Row of ready accent colors; the wheel handles everything custom."""

    colorPicked = Signal(str)

    def __init__(self, current: str = "", parent=None):
        super().__init__(parent)
        self._index = self._match(current)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Готовые акцентные цвета")
        self.setAccessibleDescription(
            "Стрелки выбирают цвет, Enter применяет; точная настройка на круге"
        )
        self.setFixedSize(_SWATCH_STEP * len(_SWATCH_COLORS), 26)

    @staticmethod
    def _match(value: str) -> int:
        color = QColor(value)
        if not color.isValid():
            return -1
        name = color.name()
        return _SWATCH_COLORS.index(name) if name in _SWATCH_COLORS else -1

    def set_current(self, value: str) -> None:
        index = self._match(value)
        if index != self._index:
            self._index = index
            self.update()

    def current_index(self) -> int:
        return self._index

    def _center(self, index: int) -> QPointF:
        return QPointF(index * _SWATCH_STEP + _SWATCH_STEP / 2.0, 13.0)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for index, name in enumerate(_SWATCH_COLORS):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(name))
            painter.drawEllipse(self._center(index), _SWATCH_RADIUS, _SWATCH_RADIUS)
        border = QColor(theme_colors()["text"])
        border.setAlpha(70)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index in range(len(_SWATCH_COLORS)):
            painter.drawEllipse(
                self._center(index), _SWATCH_RADIUS, _SWATCH_RADIUS
            )
        if self._index >= 0:
            center = self._center(self._index)
            painter.setPen(QPen(QColor(0, 0, 0, 200), 2.5))
            painter.drawEllipse(center, _SWATCH_RADIUS + 2.0, _SWATCH_RADIUS + 2.0)
            painter.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
            painter.drawEllipse(center, _SWATCH_RADIUS + 2.0, _SWATCH_RADIUS + 2.0)
        if self.hasFocus():
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(QColor(theme_colors()["focus"]), 1.5))
            painter.drawRect(rect)

    def _index_at(self, position) -> int:
        index = round(position.x() / _SWATCH_STEP - 0.5)
        return index if 0 <= index < len(_SWATCH_COLORS) else -1

    def mousePressEvent(self, event) -> None:
        index = self._index_at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and index >= 0:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._index = index
            self.update()
            self.colorPicked.emit(_SWATCH_COLORS[index])
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            shift = -1 if key == Qt.Key.Key_Left else 1
            self._index = _clamp(self._index + shift, 0, len(_SWATCH_COLORS) - 1)
            self.update()
            event.accept()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self._index >= 0:
                self.colorPicked.emit(_SWATCH_COLORS[self._index])
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self.update()
        super().focusOutEvent(event)
