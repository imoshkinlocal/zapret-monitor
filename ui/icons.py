"""Icon rendering and image conversion."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageWriter, QPainter, QPixmap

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
