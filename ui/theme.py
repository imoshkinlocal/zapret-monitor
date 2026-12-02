"""Shared light/dark tokens, native palette and live system-theme tracking."""

import colorsys
import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

FONT_FAMILY = "Segoe UI"


COLORS = {
    "dark": {
        "bg": "#0c090a", "text": "#f1e6e8", "base": "#130e10",
        "alternate": "#191215", "card": "#171012", "border": "#3b2429",
        "muted": "#b39aa0", "heading": "#fff4f6", "button": "#23171b",
        "button_border": "#4a2b32", "hover": "#332127", "edge": "#8b525e",
        "pressed": "#1a1114", "focus": "#ff6172", "disabled": "#8d787e",
        "disabled_bg": "#1a1215", "accent": "#c22633", "accent_text": "#ffffff",
        "accent_edge": "#e84657", "accent_hover": "#da3040", "accent_pressed": "#a01c28",
        "accent_disabled": "#3b1f25", "accent_disabled_edge": "#552a32",
        "accent_disabled_text": "#b08d94", "selection": "#5c1c26",
        "selection_text": "#ffffff", "header": "#23151a", "header_text": "#e7bcc2",
        "grid": "#2b1a1f", "track": "#3b242a", "input_border": "#4a2b32",
        "progress_bg": "#090607", "log": "#f0d9dd", "tooltip": "#241518",
        "success": "#4fd18b", "warning": "#f2c76a", "error": "#ff8080",
        "stale": "#a08c91", "current_row": "#371a21",
        "success_bg": "#163228", "info_bg": "#3a1820", "info": "#ffb9c0",
        "warning_bg": "#3d3019", "warning_border": "#725a2d",
        "danger_bg": "#3a1219", "danger_border": "#7f2c39", "danger_hover": "#4e1a23",
    },
    "light": {
        "bg": "#f3f5f9", "text": "#233044", "base": "#ffffff",
        "alternate": "#f6f8fc", "card": "#ffffff", "border": "#d3dce8",
        "muted": "#56657b", "heading": "#142238", "button": "#ffffff",
        "button_border": "#bcc9dc", "hover": "#e7eef8", "edge": "#7a8da9",
        "pressed": "#dce6f5", "focus": "#2563bf", "disabled": "#687991",
        "disabled_bg": "#e9eef5", "accent": "#2563bf", "accent_text": "#ffffff",
        "accent_edge": "#1f54a2", "accent_hover": "#1d56ab", "accent_pressed": "#164486",
        "accent_disabled": "#d8e4f5", "accent_disabled_edge": "#bdcde4",
        "accent_disabled_text": "#536b8d", "selection": "#dbe9ff",
        "selection_text": "#142238", "header": "#e9eef6", "header_text": "#455773",
        "grid": "#e1e7f0", "track": "#dce3ef", "input_border": "#bcc9dc",
        "progress_bg": "#e4eaf3", "log": "#334764", "tooltip": "#ffffff",
        "success": "#147448", "warning": "#8c5700", "error": "#bb2942",
        "stale": "#758198", "current_row": "#eef6fa",
        "success_bg": "#dcf2e6", "info_bg": "#dceaff", "info": "#25599a",
        "warning_bg": "#fff0d2", "warning_border": "#d9b677",
        "danger_bg": "#fff0f1", "danger_border": "#dca2ae", "danger_hover": "#ffe0e5",
    },
}


_TINT_TOKENS = (
    "bg", "text", "base", "alternate", "card", "border", "muted", "heading",
    "button", "button_border", "hover", "edge", "pressed", "disabled",
    "disabled_bg", "grid", "track", "input_border", "progress_bg", "log",
    "tooltip", "stale",
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _hex_to_rgb(value: str) -> tuple[float, float, float]:
    color = QColor(value)
    if not color.isValid():
        raise ValueError(value)
    return color.redF(), color.greenF(), color.blueF()


def _hls_to_hex(hue: float, lightness: float, saturation: float) -> str:
    red, green, blue = colorsys.hls_to_rgb(
        hue % 1.0, _clamp(lightness, 0.0, 1.0), _clamp(saturation, 0.0, 1.0)
    )
    return "#{:02x}{:02x}{:02x}".format(
        round(red * 255), round(green * 255), round(blue * 255)
    )


def _blend(start: str, end: str, end_portion: float) -> str:
    start_rgb = _hex_to_rgb(start)
    end_rgb = _hex_to_rgb(end)
    red, green, blue = (
        a + (b - a) * end_portion for a, b in zip(start_rgb, end_rgb)
    )
    return "#{:02x}{:02x}{:02x}".format(
        round(red * 255), round(green * 255), round(blue * 255)
    )


def _luminance(value: str) -> float:
    def channel(part: float) -> float:
        return part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4

    red, green, blue = _hex_to_rgb(value)
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def contrast_ratio(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def normalize_accent(value: str) -> str:
    if not value:
        return ""
    color = QColor(str(value).strip())
    return color.name() if color.isValid() else ""


# Button labels switch between these two; 4.5 is the AA ratio for body text.
_ACCENT_TEXT_LIGHT = "#ffffff"
_ACCENT_TEXT_DARK = "#161114"


def _accent_text(accent_hex: str) -> tuple[str, float]:
    light = contrast_ratio(accent_hex, _ACCENT_TEXT_LIGHT)
    dark = contrast_ratio(accent_hex, _ACCENT_TEXT_DARK)
    return (
        (_ACCENT_TEXT_LIGHT, light) if light >= dark else (_ACCENT_TEXT_DARK, dark)
    )


def _readable_accent(hue: float, lightness: float, saturation: float) -> str:
    """Nudge lightness just enough for the label on the accent to stay legible."""
    order = [0.0]
    for step in range(1, 26):
        order.extend((step * 0.01, -step * 0.01))
    for offset in order:
        value = _clamp(lightness + offset, 0.0, 1.0)
        candidate = _hls_to_hex(hue, value, saturation)
        if _accent_text(candidate)[1] >= 4.5:
            return candidate
    return _hls_to_hex(hue, lightness, saturation)


def build_colors(name: str, accent: str = "", tint: float = 1.0) -> dict[str, str]:
    base = COLORS.get(name, COLORS["dark"])
    color = QColor(accent) if accent else QColor()
    if not accent or not color.isValid():
        return base
    tint = _clamp(tint, 0.0, 1.0)
    hue, lightness, raw_saturation = colorsys.rgb_to_hls(*_hex_to_rgb(color.name()))
    dark = name == "dark"
    # Keep the chosen hue and saturation; clamp lightness so the chosen base
    # theme stays readable.
    lightness = _clamp(
        lightness, 0.36 if dark else 0.30, 0.58 if dark else 0.50
    )
    saturation = _clamp(raw_saturation, 0.18, 0.88)
    accent_hex = _readable_accent(hue, lightness, saturation)
    lightness = colorsys.rgb_to_hls(*_hex_to_rgb(accent_hex))[1]
    colors = dict(base)
    max_saturation = (0.16 if dark else 0.12) * tint
    for token in _TINT_TOKENS:
        original = colors[token]
        _, token_lightness, token_saturation = colorsys.rgb_to_hls(
            *_hex_to_rgb(original)
        )
        retinted = _hls_to_hex(
            hue, token_lightness, min(token_saturation, max_saturation)
        )
        colors[token] = _blend(original, retinted, tint)
    colors.update({
        "accent": accent_hex,
        "accent_text": _accent_text(accent_hex)[0],
        "accent_edge": _blend(
            base["accent_edge"],
            _hls_to_hex(
                hue, _clamp(lightness + (0.10 if dark else -0.10), 0.0, 1.0),
                saturation,
            ),
            tint,
        ),
        "accent_hover": _blend(
            base["accent_hover"],
            _hls_to_hex(
                hue, _clamp(lightness + (0.06 if dark else -0.05), 0.0, 1.0),
                saturation,
            ),
            tint,
        ),
        "accent_pressed": _blend(
            base["accent_pressed"],
            _hls_to_hex(hue, _clamp(lightness - 0.09, 0.0, 1.0), saturation),
            tint,
        ),
        "accent_disabled": _blend(accent_hex, base["bg"], 0.78),
        "accent_disabled_edge": _blend(accent_hex, base["bg"], 0.58),
        "accent_disabled_text": _blend(base["disabled"], base["bg"], 0.45),
        "focus": accent_hex,
        "selection": _blend(
            base["selection"],
            _blend(accent_hex, base["bg"], 0.60 if dark else 0.84),
            tint,
        ),
        "header": _blend(
            base["header"],
            _blend(accent_hex, base["bg"], 0.85 if dark else 0.93),
            tint,
        ),
        "header_text": _blend(
            base["header_text"],
            _blend(base["text"], accent_hex, 0.30 if dark else 0.25),
            tint,
        ),
        "current_row": _blend(
            base["current_row"],
            _blend(accent_hex, base["bg"], 0.82 if dark else 0.94),
            tint,
        ),
        "info_bg": _blend(
            base["info_bg"],
            _blend(accent_hex, base["bg"], 0.78 if dark else 0.88),
            tint,
        ),
        "info": _blend(
            base["info"],
            _blend(base["text"], accent_hex, 0.50 if dark else 0.40),
            tint,
        ),
    })
    colors["selection_text"] = base["selection_text"]
    return colors


def theme_colors() -> dict[str, str]:
    application = QApplication.instance()
    if application:
        colors = getattr(application, "_zapret_theme_colors", None)
        if isinstance(colors, dict) and colors:
            return colors
        name = application.property("zapretTheme")
        return COLORS.get(name, COLORS["dark"])
    return COLORS["dark"]


def set_tone(widget, tone: str = "") -> None:
    """Use semantic properties so an open widget follows later theme changes."""
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class ThemeManager(QObject):
    changed = Signal(str)

    def __init__(self, application):
        super().__init__(application)
        self.application = application
        self.mode = "dark"
        self.accent = ""
        self.scale = 100
        self.tint = 100
        self._colors = COLORS["dark"]
        self._scheme = application.styleHints().colorScheme()
        application.styleHints().colorSchemeChanged.connect(self._system_changed)

    @property
    def base_name(self) -> str:
        if self.mode == "system":
            return "light" if self._scheme == Qt.ColorScheme.Light else "dark"
        return self.mode

    @property
    def colors(self) -> dict[str, str]:
        return self._colors

    @property
    def default_accent(self) -> str:
        return COLORS[self.base_name]["accent"]

    def configure(
        self,
        mode: str | None = None,
        accent: str | None = None,
        scale: int | None = None,
        tint: int | None = None,
    ) -> None:
        if mode is not None:
            self.mode = mode if mode in ("dark", "light", "system") else "dark"
        if accent is not None:
            self.accent = normalize_accent(accent)
        if scale is not None:
            self.scale = _clamp(int(scale), 50, 200)
        if tint is not None:
            self.tint = _clamp(int(tint), 0, 100)
        self._apply()

    def set_mode(self, mode: str) -> None:
        self.configure(mode, self.accent)

    def set_accent(self, accent: str) -> None:
        self.configure(accent=accent)

    def _system_changed(self, scheme) -> None:
        self._scheme = scheme
        if self.mode == "system":
            self._apply()

    def _apply(self) -> None:
        name = self.base_name
        c = build_colors(name, self.accent, self.tint / 100.0)
        self._colors = c
        palette = QPalette()
        for role, token in (
            (QPalette.ColorRole.Window, "bg"), (QPalette.ColorRole.WindowText, "text"),
            (QPalette.ColorRole.Base, "base"), (QPalette.ColorRole.AlternateBase, "alternate"),
            (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.Button, "button"),
            (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.ToolTipBase, "tooltip"),
            (QPalette.ColorRole.ToolTipText, "text"), (QPalette.ColorRole.Highlight, "selection"),
            (QPalette.ColorRole.HighlightedText, "selection_text"),
            (QPalette.ColorRole.Light, "edge"), (QPalette.ColorRole.Mid, "input_border"),
            (QPalette.ColorRole.Dark, "progress_bg"),
        ):
            palette.setColor(role, QColor(c[token]))
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["disabled"]))
        self.application.setProperty("zapretTheme", name)
        self.application._zapret_theme_colors = c
        font = QFont(FONT_FAMILY)
        font.setPointSizeF(10.0 * self.scale / 100.0)
        self.application.setFont(font)
        self.application.setPalette(palette)
        icons = (Path(__file__).resolve().parents[1] / "assets" / "ui").as_posix()
        css = re.sub(r"@([a-z_]+)@", lambda match: c[match[1]], STYLE)
        css = css.replace("@ICONS@", icons).replace("@ARROW@", "-light" if name == "light" else "")
        self.application.setStyleSheet(_scale_css(css, self.scale / 100.0))
        self.changed.emit(name)


def apply_theme(
    application,
    mode: str = "dark",
    accent: str = "",
    scale: int | None = None,
    tint: int | None = None,
) -> ThemeManager:
    manager = getattr(application, "_zapret_theme_manager", None)
    if manager is None:
        application.setStyle("Fusion")
        manager = ThemeManager(application)
        application._zapret_theme_manager = manager
    manager.configure(mode, accent, scale, tint)
    return manager


def _scale_css(css: str, factor: float) -> str:
    if factor == 1.0:
        return css

    def replace(match: re.Match) -> str:
        value = max(1, round(float(match.group(1)) * factor))
        return f"{value}px"

    return re.sub(r"(\d+(?:\.\d+)?)px", replace, css)


STYLE = """
QWidget { color: @text@; font-family: "Segoe UI"; font-size: 14px; }
QMainWindow, QDialog { background: @bg@; }
QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget { background: @bg@; }
QLabel { background: transparent; }
QFrame#card { background: @card@; border: 1px solid @border@; border-radius: 12px; }
QLabel#title { font-size: 24px; font-weight: 600; color: @heading@; }
QLabel#heroValue { font-size: 28px; font-weight: 600; }
QLabel#path, QLabel#sub, QLabel#settingsHint { color: @muted@; font-size: 13px; }
QLabel#caption, QLabel#section, QLabel#settingsSection {
    color: @muted@; font-size: 13px; font-weight: 600;
}
QLabel#value { color: @heading@; font-size: 21px; font-weight: 600; }
QLabel#banner { background: @warning_bg@; color: @warning@; border: 1px solid @warning_border@;
    border-radius: 8px; padding: 12px; }
QPushButton { background: @button@; color: @text@; border: 1px solid @button_border@;
    border-radius: 7px; padding: 8px 14px; min-height: 18px; font-weight: 600; }
QPushButton:hover { background: @hover@; border-color: @edge@; }
QPushButton:pressed { background: @pressed@; }
QPushButton:focus, QLineEdit:focus, QSpinBox:focus, QTimeEdit:focus,
QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid @focus@; }
QPushButton:disabled { color: @disabled@; background: @disabled_bg@; border-color: @border@; }
QPushButton#primary { background: @accent@; border-color: @accent_edge@; color: @accent_text@; }
QPushButton#primary:hover { background: @accent_hover@; }
QPushButton#primary:pressed { background: @accent_pressed@; }
QPushButton#primary:disabled { background: @accent_disabled@; border-color: @accent_disabled_edge@; color: @accent_disabled_text@; }
QPushButton#danger { background: @danger_bg@; border-color: @danger_border@; color: @error@; }
QPushButton#danger:hover { background: @danger_hover@; }
QPushButton#iconButton { background: transparent; border: 1px solid transparent; padding: 4px; }
QPushButton#iconButton:hover { background: @hover@; }
QPushButton#iconButton:focus { border-color: @focus@; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; color: @muted@; border: none;
    border-bottom: 3px solid transparent; padding: 11px 15px; margin-right: 4px; }
QTabBar::tab:hover { color: @heading@; background: @card@; }
QTabBar::tab:selected { color: @heading@; border-bottom-color: @accent@; }
QPlainTextEdit, QTextEdit, QListWidget, QTableWidget {
    background: @base@; border: 1px solid @border@; border-radius: 8px;
    selection-background-color: @selection@; selection-color: @selection_text@;
}
QPlainTextEdit { color: @log@; font-family: "Consolas"; font-size: 13px; padding: 8px; }
QTableWidget { gridline-color: @grid@; alternate-background-color: @alternate@; }
QTableWidget::item { padding: 6px 10px; border-bottom: 1px solid @grid@; }
QTableWidget::item:selected { background: @selection@; color: @selection_text@; }
QHeaderView::section { background: @header@; color: @header_text@; border: none;
    padding: 10px; font-size: 13px; font-weight: 600; }
QTableCornerButton::section { background: @header@; border: none; }
QListWidget::item { padding: 8px; }
QListWidget::item:selected { background: @selection@; color: @selection_text@; }
QProgressBar { background: @progress_bg@; border: 1px solid @border@; border-radius: 6px;
    min-height: 8px; text-align: center; color: @text@; }
QProgressBar::chunk { background: @accent@; border-radius: 5px; }
QGroupBox { border: 1px solid @border@; border-radius: 8px; margin-top: 16px; padding: 12px 10px 10px 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: @header_text@; }
QLineEdit, QSpinBox, QTimeEdit, QComboBox { background: @base@;
    border: 1px solid @input_border@; border-radius: 6px; padding: 7px 9px;
    min-height: 18px; selection-background-color: @selection@; }
QComboBox::drop-down { width: 24px; border: none; }
QComboBox::down-arrow { image: url("@ICONS@/chevron-down@ARROW@.svg"); width: 12px; height: 8px; }
QSpinBox, QTimeEdit { padding-right: 28px; }
QSpinBox::up-button, QTimeEdit::up-button { subcontrol-origin: border;
    subcontrol-position: top right; width: 24px; border-left: 1px solid @input_border@; }
QSpinBox::down-button, QTimeEdit::down-button { subcontrol-origin: border;
    subcontrol-position: bottom right; width: 24px; border-left: 1px solid @input_border@; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QTimeEdit::up-button:hover, QTimeEdit::down-button:hover { background: @selection@; }
QSpinBox::up-arrow, QTimeEdit::up-arrow { image: url("@ICONS@/chevron-up@ARROW@.svg"); width: 12px; height: 8px; }
QSpinBox::down-arrow, QTimeEdit::down-arrow { image: url("@ICONS@/chevron-down@ARROW@.svg"); width: 12px; height: 8px; }
QComboBox QAbstractItemView { background: @header@; selection-background-color: @selection@; }
QCheckBox, QRadioButton { spacing: 9px; padding: 4px 0; }
QCheckBox:disabled, QRadioButton:disabled { color: @disabled@; }
QCheckBox:focus, QRadioButton:focus { background: @selection@; border-radius: 4px; }
QMenu { background: @header@; border: 1px solid @input_border@; padding: 5px; }
QMenu::item { padding: 8px 24px; border-radius: 4px; }
QMenu::item:selected { background: @selection@; }
QMenu::item:disabled { color: @disabled@; }
QMenu::separator { height: 1px; background: @input_border@; margin: 5px; }
QToolTip { background: @tooltip@; color: @text@; border: 1px solid @edge@; padding: 8px; }
QScrollBar:vertical { background: @bg@; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: @input_border@; min-height: 28px; border-radius: 5px; margin: 2px; }
QScrollBar:horizontal { background: @bg@; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: @input_border@; min-width: 28px; border-radius: 5px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: @border@; height: 4px; width: 4px; }
QStatusBar { background: @bg@; color: @muted@; }
QLabel[tone="success"], QLabel#sub[tone="success"], QLabel#value[tone="success"] { color: @success@; }
QLabel[tone="warning"], QLabel#sub[tone="warning"], QLabel#value[tone="warning"] { color: @warning@; }
QLabel[tone="error"], QLabel#sub[tone="error"], QLabel#value[tone="error"] { color: @error@; }
QLabel[tone="muted"], QLabel#sub[tone="muted"] { color: @muted@; }
QProgressBar[tone="success"]::chunk { background: @success@; }
QProgressBar[tone="warning"]::chunk { background: @warning@; }
QProgressBar[tone="error"]::chunk { background: @error@; }
QProgressBar[tone="muted"]::chunk { background: @stale@; }
QFrame#notice { background: @info_bg@; border: 1px solid @accent_edge@; border-radius: 8px; }
"""
