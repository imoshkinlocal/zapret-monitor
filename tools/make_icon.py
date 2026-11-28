"""Generate ``assets/app.ico`` — a neutral, brand-free application icon.

The icon is drawn as vector shapes at every size Windows asks for, so it stays
crisp in the title bar (16 px), taskbar (32 px) and Explorer (256 px).

Run from the project root::

    python tools/make_icon.py            # writes assets/app.ico
    python tools/make_icon.py --preview  # also writes build/icon-preview.png
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

ROOT = Path(__file__).resolve().parents[1]
ICON_PATH = ROOT / "assets" / "app.ico"
PREVIEW_PATH = ROOT / "build" / "icon-preview.png"

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
BACKGROUND_TOP = "#3C4657"
BACKGROUND_BOTTOM = "#161B23"
SHIELD = "#FFFFFF"
CHECK = "#2FBF71"


def _shield_path(size: float) -> QPainterPath:
    """Rounded shield outline in normalized coordinates."""
    path = QPainterPath()
    path.moveTo(QPointF(size * 0.50, size * 0.125))
    path.cubicTo(
        QPointF(size * 0.60, size * 0.18),
        QPointF(size * 0.70, size * 0.20),
        QPointF(size * 0.79, size * 0.235),
    )
    path.lineTo(QPointF(size * 0.79, size * 0.50))
    path.cubicTo(
        QPointF(size * 0.79, size * 0.68),
        QPointF(size * 0.65, size * 0.80),
        QPointF(size * 0.50, size * 0.875),
    )
    path.cubicTo(
        QPointF(size * 0.35, size * 0.80),
        QPointF(size * 0.21, size * 0.68),
        QPointF(size * 0.21, size * 0.50),
    )
    path.lineTo(QPointF(size * 0.21, size * 0.235))
    path.cubicTo(
        QPointF(size * 0.30, size * 0.20),
        QPointF(size * 0.40, size * 0.18),
        QPointF(size * 0.50, size * 0.125),
    )
    path.closeSubpath()
    return path


def _check_path(size: float) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(QPointF(size * 0.375, size * 0.495))
    path.lineTo(QPointF(size * 0.465, size * 0.585))
    path.lineTo(QPointF(size * 0.640, size * 0.395))
    return path


def render(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Rounded square with a soft top-to-bottom gradient.
    inset = size * 0.03
    body = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)
    gradient = QLinearGradient(body.topLeft(), body.bottomRight())
    gradient.setColorAt(0.0, QColor(BACKGROUND_TOP))
    gradient.setColorAt(1.0, QColor(BACKGROUND_BOTTOM))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(body, size * 0.23, size * 0.23)

    painter.setBrush(QColor(SHIELD))
    painter.drawPath(_shield_path(float(size)))

    # The tick is drawn slightly wider on tiny sizes so it stays readable.
    width = max(1.35, size * (0.105 if size < 32 else 0.085))
    pen = QPen(QColor(CHECK), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(_check_path(float(size)))
    painter.end()
    return image


def _to_pillow(image: QImage) -> Image.Image:
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    width, height = image.width(), image.height()
    buffer = image.constBits().tobytes()
    return Image.frombytes("RGBA", (width, height), buffer)


def write_icon(path: Path, sizes=SIZES) -> None:
    frames = [_to_pillow(render(size)) for size in sizes]
    path.parent.mkdir(parents=True, exist_ok=True)
    frames[-1].save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])


def write_preview(path: Path) -> None:
    frames = [render(size) for size in (16, 24, 32, 48, 128, 256)]
    scale = 4
    tiles = [_to_pillow(frame).resize((frame.width() * scale, frame.height() * scale), Image.NEAREST) for frame in frames]
    gap = 16
    width = sum(tile.width for tile in tiles) + gap * (len(tiles) + 1)
    height = max(tile.height for tile in tiles) + gap * 2
    preview = Image.new("RGBA", (width, height), (245, 246, 248, 255))
    x = gap
    for tile in tiles:
        preview.alpha_composite(tile, (x, gap + (height - gap * 2 - tile.height) // 2))
        x += tile.width + gap
    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="write build/icon-preview.png")
    parser.add_argument("--out", type=Path, default=ICON_PATH)
    args = parser.parse_args(argv)

    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    write_icon(args.out)
    print(f"icon written: {args.out} ({args.out.stat().st_size} bytes)")
    if args.preview:
        write_preview(PREVIEW_PATH)
        print(f"preview written: {PREVIEW_PATH}")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
