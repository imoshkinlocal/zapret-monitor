"""Lightweight table painting; no per-cell widget instances."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidgetItem,
)
from .theme import theme_colors


class SortableItem(QTableWidgetItem):
    """Use a numeric sort key rather than the formatted display text."""

    def __lt__(self, other):
        return self.data(Qt.ItemDataRole.UserRole) < other.data(Qt.ItemDataRole.UserRole)


def paint_background(painter, option, index, delegate):
    opt = QStyleOptionViewItem(option)
    delegate.initStyleOption(opt, index)
    opt.text = ""
    style = opt.widget.style() if opt.widget else QApplication.style()
    style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class ThemeItemDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole):
            option.backgroundBrush = QBrush(QColor(theme_colors()["current_row"]))


class ResultDelegate(ThemeItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        paint_background(painter, option, index, self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(10, 4, -10, -4)
        health = index.data(Qt.ItemDataRole.UserRole)
        colors = theme_colors()
        painter.setPen(QColor(colors["text"]))
        if health is None or health < 0:
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, "Не проверена")
        else:
            text_rect = rect.adjusted(0, 0, 0, -10)
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, index.data())
            track = QRectF(rect.left(), rect.bottom() - 5, rect.width(), 4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["track"]))
            painter.drawRoundedRect(track, 2, 2)
            color = colors["success" if health >= .85 else "warning" if health >= .65 else "error"]
            if index.data(Qt.ItemDataRole.UserRole + 1):
                color = colors["stale"]
            track.setWidth(track.width() * max(0, min(1, health)))
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(track, 2, 2)
        painter.restore()


class StatusDelegate(ThemeItemDelegate):
    COLORS = {
        "Текущая": "success",
        "Лучшая": "info",
        "Устарело": "warning",
    }

    def paint(self, painter, option, index):
        painter.save()
        paint_background(painter, option, index, self)
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = option.rect.left() + 10
        center_y = option.rect.center().y()
        colors = theme_colors()
        for label in index.data(Qt.ItemDataRole.UserRole) or []:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors[self.COLORS[label]]))
            painter.drawEllipse(QRectF(x, center_y - 3, 6, 6))
            x += 12
            painter.setPen(QColor(colors["text"]))
            width = option.fontMetrics.horizontalAdvance(label)
            painter.drawText(
                QRectF(x, option.rect.top(), width + 2, option.rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            x += width + 14
        painter.restore()
