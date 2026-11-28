"""Shared light/dark tokens, native palette and live system-theme tracking."""

from pathlib import Path
import re

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

FONT_FAMILY = "Segoe UI"


COLORS = {
    "dark": {
        "bg": "#14171c", "text": "#e6edf7", "base": "#181d25",
        "alternate": "#1c232d", "card": "#1d222b", "border": "#303845",
        "muted": "#a7b3c7", "heading": "#f5f8ff", "button": "#252d39",
        "button_border": "#3a4658", "hover": "#303c4d", "edge": "#63748c",
        "pressed": "#1b2330", "focus": "#80b4ff", "disabled": "#8390a5",
        "disabled_bg": "#1c222b", "accent": "#3979dc", "accent_edge": "#5896f3",
        "accent_hover": "#498bed", "accent_pressed": "#2c63b7",
        "accent_disabled": "#25364f", "accent_disabled_edge": "#354860",
        "accent_disabled_text": "#91a2bb", "selection": "#304d75",
        "selection_text": "#ffffff", "header": "#222a35", "header_text": "#b9c6da",
        "grid": "#283240", "track": "#394557", "input_border": "#445168",
        "progress_bg": "#11161e", "log": "#cbd7e9", "tooltip": "#263244",
        "success": "#52d69b", "warning": "#f3cc75", "error": "#ff8c9c",
        "stale": "#8996aa", "current_row": "#20313d",
        "success_bg": "#233f38", "info_bg": "#283f60", "info": "#a9cdff",
        "warning_bg": "#483b26", "warning_border": "#766039",
        "danger_bg": "#3b262d", "danger_border": "#79505c", "danger_hover": "#53323c",
    },
    "light": {
        "bg": "#f3f5f9", "text": "#233044", "base": "#ffffff",
        "alternate": "#f6f8fc", "card": "#ffffff", "border": "#d3dce8",
        "muted": "#56657b", "heading": "#142238", "button": "#ffffff",
        "button_border": "#bcc9dc", "hover": "#e7eef8", "edge": "#7a8da9",
        "pressed": "#dce6f5", "focus": "#2563bf", "disabled": "#687991",
        "disabled_bg": "#e9eef5", "accent": "#2563bf", "accent_edge": "#1f54a2",
        "accent_hover": "#1d56ab", "accent_pressed": "#164486",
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


def theme_colors() -> dict[str, str]:
    application = QApplication.instance()
    name = application.property("zapretTheme") if application else "dark"
    return COLORS.get(name, COLORS["dark"])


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
        self._scheme = application.styleHints().colorScheme()
        application.styleHints().colorSchemeChanged.connect(self._system_changed)

    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in ("dark", "light", "system") else "dark"
        self._apply()

    def _system_changed(self, scheme) -> None:
        self._scheme = scheme
        if self.mode == "system":
            self._apply()

    def _apply(self) -> None:
        name = self.mode
        if name == "system":
            name = "light" if self._scheme == Qt.ColorScheme.Light else "dark"
        c = COLORS[name]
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
        self.application.setPalette(palette)
        icons = (Path(__file__).resolve().parents[1] / "assets" / "ui").as_posix()
        css = re.sub(r"@([a-z_]+)@", lambda match: c[match[1]], STYLE)
        css = css.replace("@ICONS@", icons).replace("@ARROW@", "-light" if name == "light" else "")
        self.application.setStyleSheet(css)
        self.changed.emit(name)


def apply_theme(application, mode: str = "dark") -> ThemeManager:
    manager = getattr(application, "_zapret_theme_manager", None)
    if manager is None:
        application.setStyle("Fusion")
        application.setFont(QFont(FONT_FAMILY, 10))
        manager = ThemeManager(application)
        application._zapret_theme_manager = manager
    manager.set_mode(mode)
    return manager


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
QPushButton#primary { background: @accent@; border-color: @accent_edge@; color: white; }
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
QLabel[tone="success"], QLabel#sub[tone="success"], QLabel#value[tone="success"], QLabel#miniHint[tone="success"] { color: @success@; }
QLabel[tone="warning"], QLabel#sub[tone="warning"], QLabel#value[tone="warning"], QLabel#miniHint[tone="warning"] { color: @warning@; }
QLabel[tone="error"], QLabel#sub[tone="error"], QLabel#value[tone="error"], QLabel#miniHint[tone="error"] { color: @error@; }
QLabel[tone="muted"], QLabel#sub[tone="muted"] { color: @muted@; }
QProgressBar[tone="success"]::chunk { background: @success@; }
QProgressBar[tone="warning"]::chunk { background: @warning@; }
QProgressBar[tone="error"]::chunk { background: @error@; }
QProgressBar[tone="muted"]::chunk { background: @stale@; }
QFrame#notice { background: @info_bg@; border: 1px solid @accent_edge@; border-radius: 8px; }
QLabel#miniTitle { font-size: 18px; font-weight: 600; }
QLabel#miniCaption { color: @muted@; font-size: 12px; }
QLabel#miniValue { color: @heading@; font-size: 18px; font-weight: 600; }
QLabel#miniHint { color: @muted@; font-size: 12px; }
QProgressBar#miniBar { min-height: 0; border: none; border-radius: 3px; }
QProgressBar#miniBar::chunk { border-radius: 3px; }
"""
