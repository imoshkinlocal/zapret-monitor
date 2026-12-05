"""Icon rendering and image conversion."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QImageWriter,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from ui.constants import DEFAULT_ICON_PATH, GREEN


def make_icon(color: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(8, 8, 48, 48)
    painter.end()
    return QIcon(pixmap)


def make_tray_icon(color: str, custom_path: Path | str | None = None) -> QIcon:
    """State-coloured tray icon, optionally with a user picture.

    A custom picture keeps its look and gets a small coloured badge in the
    corner, so the service state stays readable at tray size.
    """
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    custom = QIcon(str(custom_path)) if custom_path else QIcon()
    if not custom.isNull():
        scaled = custom.pixmap(64, 64)
        painter.drawPixmap(
            (64 - scaled.width()) // 2,
            (64 - scaled.height()) // 2,
            scaled,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(36, 36, 28, 28))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(40, 40, 20, 20))
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(3, 3, 58, 58))
        pen = QPen(QColor("#ffffff"), 7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        letter = QPainterPath()
        letter.moveTo(18, 18)
        letter.lineTo(46, 18)
        letter.lineTo(18, 46)
        letter.lineTo(46, 46)
        painter.drawPath(letter)
    painter.end()
    return QIcon(pixmap)


def make_gear_icon(color: str) -> QIcon:
    """Draw a small gear so the settings button needs no external asset."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(32, 32)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    for _ in range(8):
        painter.drawRoundedRect(QRectF(-5.5, -31, 11, 14), 3, 3)
        painter.rotate(45)
    painter.drawEllipse(QRectF(-18, -18, 36, 36))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.drawEllipse(QRectF(-7, -7, 14, 14))
    painter.end()
    return QIcon(pixmap)


def window_icon(path: Path | str | None = None) -> QIcon:
    icon_path = Path(path) if path else DEFAULT_ICON_PATH
    if icon_path.is_file():
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon
    return make_icon(GREEN)


def convert_to_ico(source: Path, destination: Path) -> Path:
    """Convert any image Qt can read into a 256x256 .ico for shortcuts."""
    if source.suffix.lower() == ".ico":
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
        return destination
    image = QImage(str(source))
    if image.isNull():
        raise ValueError(f"Не удалось прочитать изображение: {source.name}")
    side = min(image.width(), image.height())
    image = image.copy(
        (image.width() - side) // 2, (image.height() - side) // 2, side, side
    )
    image = image.scaled(
        256,
        256,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    writer = QImageWriter(str(destination), b"ico")
    if not writer.write(image):
        raise ValueError(writer.errorString())
    return destination
