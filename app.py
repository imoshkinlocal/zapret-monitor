"""Zapret Monitor — GUI tracker for Flowseal/zapret-discord-youtube."""

from __future__ import annotations

import html
import re
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QThread, QTime, QTimer, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QImage,
    QImageWriter,
    QMovie,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core import (
    config,
    maintenance,
    listmerge,
    recovery,
    safeupdate,
    results,
    strategies,
    testrunner,
    versions,
    winutil,
)
from ui.theme import apply_theme, set_tone, theme_colors
from ui.delegates import ResultDelegate, SortableItem, StatusDelegate, ThemeItemDelegate
from ui.components import NoticeBar, close_buttons, fit_window, scroll_page
from ui.filters import StrategyFilters
from ui.monitor import MiniMonitorDialog
from ui.recovery import RecoveryDialog, UsageDialog
from ui.listmerge import ListChangesDialog
from ui import state as ui_state

APP_TITLE = "Zapret Monitor"
GREEN = "#2ecc71"
AMBER = "#f1c40f"
RED = "#e74c3c"
GRAY = "#7f8c8d"
APP_DIR = winutil.resource_dir()
DEFAULT_ICON_PATH = APP_DIR / "assets" / "app.ico"
DEFAULT_GIF_PATH = APP_DIR / "assets" / "gzpad.gif"
GIF_SIZE = 44
SNOOZE_HOURS = 6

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


def fmt_date(iso_value: str) -> str:
    try:
        return datetime.fromisoformat(iso_value).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return iso_value or "—"


def parse_iso(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def iso_now(value: datetime | None = None) -> str:
    return (value or datetime.now()).isoformat(timespec="seconds")


def parse_hhmm(value: str, fallback: tuple[int, int] = (4, 0)) -> tuple[int, int]:
    try:
        parts = str(value).strip().replace(".", ":").split(":")
        hours = int(parts[0])
        minutes = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError, IndexError):
        return fallback
    if 0 <= hours < 24 and 0 <= minutes < 60:
        return hours, minutes
    return fallback


def human_delta(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 3600:
        return f"через {max(1, seconds // 60)} мин"
    if seconds < 86400:
        return f"через {seconds // 3600} ч"
    return f"через {seconds // 86400} дн"


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.resize(840, 620)
        self._settings = dict(settings)
        self._theme_manager = apply_theme(QApplication.instance(), settings.get("theme", "dark"))
        self._original_theme_mode = self._theme_manager.mode

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        def page(title: str) -> QVBoxLayout:
            content = QWidget()
            content.setObjectName("page")
            box = QVBoxLayout(content)
            box.setContentsMargins(16, 20, 16, 16)
            box.setSpacing(12)
            self.tabs.addTab(scroll_page(content), title)
            return box

        layout = page("Основные")
        service_layout = page("Служба")
        schedule_layout = page("Проверки")
        update_layout = page("Обновления")
        appearance_layout = page("Оформление")
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)

        path_label = QLabel("Папка zapret:")
        grid.addWidget(path_label, 0, 0)
        self.path_edit = QLineEdit(self._settings.get("zapret_dir", r"C:\zapret"))
        self.path_edit.setPlaceholderText(r"C:\zapret — папка с service.bat")
        grid.addWidget(self.path_edit, 0, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(38)
        browse.setToolTip("Выбрать папку zapret")
        browse.clicked.connect(self._browse)
        grid.addWidget(browse, 0, 2)
        self._tip(
            path_label,
            self.path_edit,
            text="<b>Папка zapret</b><br>"
            "Путь к уже распакованному zapret — той папке, где лежат "
            "service.bat, bin и utils (например, C:\\zapret).<br>"
            "Указывайте корень, а не bin, utils или ZIP.<br>"
            "Отсюда монитор берёт версию, стратегии и запускает тесты.",
        )

        layout.addLayout(grid)
        grid = QGridLayout()
        update_layout.addLayout(grid)
        interval_label = QLabel("Проверять обновления каждые, ч:")
        grid.addWidget(interval_label, 1, 0)
        self.interval = QSpinBox()
        self.interval.setRange(1, 168)
        self.interval.setValue(int(self._settings.get("check_interval_hours", 6)))
        grid.addWidget(self.interval, 1, 1)
        self._tip(
            interval_label,
            self.interval,
            text="<b>Проверка обновлений</b><br>"
            "Как часто в фоне проверять GitHub на новую версию zapret.<br>"
            "Файлы не обновляются без вашего подтверждения.",
        )

        grid = QGridLayout()
        service_layout.addLayout(grid)
        watch_label = QLabel("Проверять состояние службы каждые, сек:")
        grid.addWidget(watch_label, 2, 0)
        self.watch_seconds = QSpinBox()
        self.watch_seconds.setRange(5, 300)
        self.watch_seconds.setSingleStep(5)
        self.watch_seconds.setSuffix(" сек")
        self.watch_seconds.setValue(
            int(self._settings.get("watch_service_seconds", 15))
        )
        grid.addWidget(self.watch_seconds, 2, 1)
        self._tip(
            watch_label,
            self.watch_seconds,
            text="<b>Контроль состояния</b><br>"
            "Как часто проверять, запущена ли служба zapret и процесс winws.<br>"
            "Это лёгкая проверка без тестового трафика.",
        )

        grid = QGridLayout()
        schedule_title = QLabel("Расписание проверок стратегий")
        schedule_title.setObjectName("settingsSection")
        schedule_font = schedule_title.font()
        schedule_font.setBold(True)
        schedule_title.setFont(schedule_font)
        grid.addWidget(schedule_title, 3, 0, 1, 3)

        quick_label = QLabel("Быстрая проверка каждые, ч:")
        grid.addWidget(quick_label, 4, 0)
        self.quick_hours = QSpinBox()
        self.quick_hours.setRange(1, 72)
        self.quick_hours.setValue(int(self._settings.get("quick_check_hours", 12)))
        grid.addWidget(self.quick_hours, 4, 1)
        self._tip(
            quick_label,
            self.quick_hours,
            text="<b>Быстрая проверка</b><br>"
            "Раз в N часов тестируется только установленная стратегия.<br>"
            "Быстрее полной и меньше нагружает сеть.",
        )

        full_days_label = QLabel("Полная проверка каждые, дней:")
        grid.addWidget(full_days_label, 5, 0)
        self.full_days = QSpinBox()
        self.full_days.setRange(1, 60)
        self.full_days.setValue(int(self._settings.get("full_check_days", 7)))
        grid.addWidget(self.full_days, 5, 1)
        self._tip(
            full_days_label,
            self.full_days,
            text="<b>Полная проверка</b><br>"
            "Раз в N дней проверяются все стратегии и выбирается лучшая.<br>"
            "Может занять много времени и трафика.",
        )

        full_time_label = QLabel("Время полной проверки:")
        grid.addWidget(full_time_label, 6, 0)
        self.full_time = QTimeEdit()
        self.full_time.setDisplayFormat("HH:mm")
        hours, minutes = parse_hhmm(self._settings.get("full_check_time", "04:00"))
        self.full_time.setTime(QTime(hours, minutes))
        grid.addWidget(self.full_time, 6, 1)
        self._tip(
            full_time_label,
            self.full_time,
            text="<b>Время полной проверки</b><br>"
            "Время суток для полной проверки по расписанию.<br>"
            "Если ПК был выключен, проверка догонит расписание позже.",
        )

        schedule_layout.addLayout(grid)

        self.watch_enabled = QCheckBox("Следить за состоянием службы в фоне")
        self.watch_enabled.setChecked(
            bool(self._settings.get("watch_service", True))
        )
        service_layout.addWidget(self.watch_enabled)
        self._tip(
            self.watch_enabled,
            text="<b>Контроль состояния службы</b><br>"
            "Периодически обновлять статус «работает / остановлена»<br>"
            "и проверять наличие процесса winws.exe (или winws2.exe).",
        )

        self.auto_restart = QCheckBox(
            "Перезапускать службу при неожиданной остановке"
        )
        self.auto_restart.setChecked(
            bool(self._settings.get("auto_restart_service", True))
        )
        service_layout.addWidget(self.auto_restart)
        self._tip(
            self.auto_restart,
            text="<b>Автозапуск службы</b><br>"
            "Если служба была запущена и неожиданно остановилась,<br>"
            "попробовать поднять её автоматически и показать уведомление.",
        )
        self.watch_enabled.toggled.connect(self.watch_seconds.setEnabled)
        self.watch_enabled.toggled.connect(self.auto_restart.setEnabled)
        self.watch_seconds.setEnabled(self.watch_enabled.isChecked())
        self.auto_restart.setEnabled(self.watch_enabled.isChecked())

        self.schedule_enabled = QCheckBox("Выполнять проверки по расписанию")
        self.schedule_enabled.setChecked(
            bool(self._settings.get("schedule_enabled", True))
        )
        schedule_layout.addWidget(self.schedule_enabled)
        self._tip(
            self.schedule_enabled,
            text="<b>Проверки по расписанию</b><br>"
            "Автоматически запускать быстрые и полные проверки.<br>"
            "Если выключить, проверки будут только по кнопке.",
        )

        self.ask_scheduled = QCheckBox("Спрашивать перед плановой проверкой")
        self.ask_scheduled.setChecked(
            bool(self._settings.get("ask_before_scheduled", True))
        )
        schedule_layout.addWidget(self.ask_scheduled)
        self._tip(
            self.ask_scheduled,
            text="<b>Спрашивать перед плановой проверкой</b><br>"
            "Перед запуском появится окно «Запустить сейчас» / «Позже».<br>"
            "«Позже» откладывает проверку на 6 часов.",
        )

        self.catch_up = QCheckBox(
            "Догонять пропущенные проверки (если компьютер был выключен)"
        )
        self.catch_up.setChecked(bool(self._settings.get("catch_up_missed", True)))
        schedule_layout.addWidget(self.catch_up)
        self._tip(
            self.catch_up,
            text="<b>Догон пропущенных проверок</b><br>"
            "Если компьютер был выключен, пропущенная проверка<br>"
            "будет предложена при следующем запуске.",
        )

        self.auto_update = QCheckBox("Обновлять файлы сразу после подтверждения")
        self.auto_update.setChecked(bool(self._settings.get("auto_update", True)))
        update_layout.addWidget(self.auto_update)
        self._tip(
            self.auto_update,
            text="<b>Автообновление файлов</b><br>"
            "Сразу скачивать и устанавливать обновление<br>"
            "после вашего подтверждения.",
        )

        self.full_check_after_update = QCheckBox(
            "После обновления проверять все стратегии"
        )
        self.full_check_after_update.setChecked(
            bool(self._settings.get("full_check_after_update", True))
        )
        update_layout.addWidget(self.full_check_after_update)
        self.refresh_network_lists = QCheckBox("При обновлении zapret обновлять hosts и IPSet (как в service.bat)")
        self.refresh_network_lists.setChecked(bool(self._settings.get("refresh_network_lists", True)))
        update_layout.addWidget(self.refresh_network_lists)
        self.cleanup_update_backup = QCheckBox("Удалять копию этого обновления после успешных проверок")
        self.cleanup_update_backup.setChecked(bool(self._settings.get("cleanup_update_backup", True)))
        update_layout.addWidget(self.cleanup_update_backup)
        cleanup_hint = QLabel(
            "Удаление только при ≥85% успешных целей текущей стратегии, успешном запуске службы "
            "и отсутствии конфликтов списков. Ручные и страховочные копии сохраняются. "
            "Снимите галочку, если хотите всегда иметь возможность откатить последнее обновление.\n"
            "Обновление hosts меняет только блок zapret в системном файле; дополнительные записи "
            "сохраняются. При откате вернётся прежний блок."
        )
        cleanup_hint.setObjectName("settingsHint")
        cleanup_hint.setWordWrap(True)
        update_layout.addWidget(cleanup_hint)
        self._tip(
            self.full_check_after_update,
            text="<b>Полная проверка после обновления</b><br>"
            "Сразу после установки новой версии zapret проверяются все стратегии<br>"
            "и предлагается лучшая. Если выключить, текущая стратегия всё равно проверяется.",
        )
        update_hint = QLabel(
            "Перед установкой всегда сохраняются файлы zapret, настройки и пользовательские списки. "
            "После установки обязательна проверка. Если она или запуск службы не удались, "
            "приложение автоматически вернёт прежнюю версию.\n"
            "Ручное сохранение и возврат доступны на вкладке «Обзор» в блоке резервных копий."
        )
        update_hint.setObjectName("settingsHint")
        update_hint.setWordWrap(True)
        update_layout.addWidget(update_hint)

        self.confirm_switch = QCheckBox("Спрашивать перед сменой стратегии")
        self.confirm_switch.setChecked(bool(self._settings.get("confirm_switch", True)))
        schedule_layout.addWidget(self.confirm_switch)
        self._tip(
            self.confirm_switch,
            text="<b>Подтверждение смены стратегии</b><br>"
            "Перед переключением службы на другую стратегию<br>"
            "приложение попросит подтверждение.",
        )

        self.minimize = QCheckBox("Сворачивать в трей при закрытии")
        self.minimize.setChecked(bool(self._settings.get("minimize_to_tray", True)))
        layout.addWidget(self.minimize)
        self._tip(
            self.minimize,
            text="<b>Сворачивать в трей</b><br>"
            "При закрытии окна приложение останется в области уведомлений<br>"
            "и продолжит фоновые проверки.",
        )

        self.verify_switch = QCheckBox(
            "Проверять стратегию сразу после переключения (1–2 минуты)"
        )
        self.verify_switch.setChecked(
            bool(self._settings.get("verify_after_switch", False))
        )
        schedule_layout.addWidget(self.verify_switch)
        self._tip(
            self.verify_switch,
            text="<b>Проверка после переключения</b><br>"
            "Короткий тест (1–2 минуты) сразу после смены стратегии,<br>"
            "чтобы убедиться, что она работает.",
        )

        self.start_with_windows = QCheckBox(
            "Запускать при входе в Windows (свёрнутым в трей)"
        )
        self.start_with_windows.setChecked(
            bool(self._settings.get("start_with_windows", False))
        )
        layout.addWidget(self.start_with_windows)
        self._tip(
            self.start_with_windows,
            text="<b>Автозапуск при входе в Windows</b><br>"
            "Создаёт задачу планировщика: приложение стартует<br>"
            "с правами администратора и сразу сворачивается в трей.",
        )

        appearance_title = QLabel("Внешний вид")
        appearance_title.setObjectName("settingsSection")
        appearance_layout.addWidget(appearance_title)

        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel("Тема приложения:"))
        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName("Тема приложения")
        for title, key in (("Системная", "system"), ("Светлая", "light"), ("Тёмная", "dark")):
            self.theme_combo.addItem(title, key)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(self._original_theme_mode)))
        self.theme_combo.currentIndexChanged.connect(
            lambda: self._theme_manager.set_mode(self.theme_combo.currentData())
        )
        theme_row.addWidget(self.theme_combo, 1)
        appearance_layout.addLayout(theme_row)
        theme_hint = QLabel("Тема применяется сразу для предпросмотра. «Отмена» вернёт прежнюю тему.")
        theme_hint.setObjectName("settingsHint")
        theme_hint.setWordWrap(True)
        appearance_layout.addWidget(theme_hint)

        appearance = QGridLayout()
        appearance.setHorizontalSpacing(12)
        appearance.setVerticalSpacing(10)

        icon_label = QLabel("Иконка приложения:")
        appearance.addWidget(icon_label, 0, 0)
        self.icon_edit = QLineEdit(str(self._settings.get("custom_icon") or ""))
        self.icon_edit.setReadOnly(True)
        self.icon_edit.setPlaceholderText("по умолчанию (встроенная)")
        appearance.addWidget(self.icon_edit, 0, 1)
        icon_browse = QPushButton("Обзор…")
        icon_browse.clicked.connect(self._browse_icon)
        appearance.addWidget(icon_browse, 0, 2)
        icon_reset = QPushButton("Сброс")
        icon_reset.clicked.connect(self.icon_edit.clear)
        appearance.addWidget(icon_reset, 0, 3)
        self._tip(
            icon_label,
            self.icon_edit,
            icon_browse,
            text="<b>Иконка приложения</b><br>"
            "Любая картинка: ICO, PNG, JPG, BMP или WebP.<br>"
            "Она заменит иконку окна и ярлыка на рабочем столе.<br>"
            "«Сброс» возвращает встроенную иконку.",
        )

        gif_label = QLabel("GIF в шапке:")
        appearance.addWidget(gif_label, 1, 0)
        self.gif_edit = QLineEdit(str(self._settings.get("custom_gif") or ""))
        self.gif_edit.setReadOnly(True)
        self.gif_edit.setPlaceholderText("по умолчанию (gzpad.gif)")
        appearance.addWidget(self.gif_edit, 1, 1)
        gif_browse = QPushButton("Обзор…")
        gif_browse.clicked.connect(self._browse_gif)
        appearance.addWidget(gif_browse, 1, 2)
        gif_reset = QPushButton("Сброс")
        gif_reset.clicked.connect(self.gif_edit.clear)
        appearance.addWidget(gif_reset, 1, 3)
        self._tip(
            gif_label,
            self.gif_edit,
            gif_browse,
            text="<b>GIF в шапке</b><br>"
            "Любая анимированная GIF-картинка.<br>"
            "Показывается справа от названия и ставится на паузу,<br>"
            "когда окно свёрнуто в трей.",
        )

        appearance_layout.addLayout(appearance)
        for box in (layout, service_layout, schedule_layout, update_layout, appearance_layout):
            box.addStretch(1)

        self.tabs.addTab(scroll_page(self._build_service_page()), "Обслуживание")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        outer.addWidget(buttons)
        screen = self.screen().availableGeometry()
        self.resize(min(840, screen.width() - 40), min(620, screen.height() - 60))

    def _build_service_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 8)
        layout.setSpacing(10)

        intro = QLabel(
            "То же, что меню service.bat: списки, hosts, ipset, фильтры, "
            "активные фейки и диагностика."
        )
        intro.setObjectName("settingsHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(14)

        def entry(title: str, hint: str, handler):
            box = QVBoxLayout()
            box.setSpacing(4)
            button = QPushButton(title)
            button.clicked.connect(handler)
            box.addWidget(button)
            label = QLabel(hint)
            label.setObjectName("settingsHint")
            label.setWordWrap(True)
            box.addWidget(label)
            return box, button

        lists_box, lists_button = entry(
            "Изменение листов…",
            "Редактор list-general-user.txt, list-exclude-user.txt, "
            "ipset-exclude-user.txt и других файлов из папки lists.",
            self._open_lists,
        )
        grid.addLayout(lists_box, 0, 0)

        maintenance_box, maintenance_button = entry(
            "Обслуживание zapret…",
            "Обновление ipset и hosts, режимы фильтров, замена активных "
            "фейков и диагностика — всё меню service.bat.",
            self._open_maintenance,
        )
        grid.addLayout(maintenance_box, 0, 1)

        help_box, help_button = entry(
            "Справка по стратегиям…",
            "Что делает каждая стратегия и какие пакеты или поля она подменяет.",
            self._open_strategy_help,
        )
        grid.addLayout(help_box, 1, 0)

        self._tip(
            lists_button,
            text="<b>Изменение листов</b><br>"
            "Редактор файлов из папки lists: list-general-user.txt,<br>"
            "list-exclude-user.txt, ipset-exclude-user.txt и других.<br>"
            "Изменения сохраняются прямо в папку zapret.",
        )
        self._tip(
            maintenance_button,
            text="<b>Обслуживание zapret</b><br>"
            "Обновление ipset и hosts, режимы фильтров,<br>"
            "замена активных фейков и диагностика —<br>"
            "как в меню service.bat.",
        )
        self._tip(
            help_button,
            text="<b>Справка по стратегиям</b><br>"
            "Что делает каждая стратегия и какие пакеты подменяет.",
        )

        layout.addLayout(grid)

        summary = QLabel(
            "<b>Что входит в обслуживание</b><br>"
            "• IPSet: обновление с GitHub и режимы «список / заглушка / все адреса»<br>"
            "• Hosts: блок zapret в системном файле hosts, удаление, сброс DNS<br>"
            "• Игровой фильтр: TCP/UDP и диапазоны портов<br>"
            "• Фейки: замена ACTIVE_DISCORD_UDP.bin и ACTIVE_GAME_UDP.bin<br>"
            "• Диагностика: BFE, прокси, метки времени TCP и конфликтующие программы"
        )
        summary.setObjectName("settingsHint")
        summary.setWordWrap(True)
        layout.addWidget(summary)

        layout.addStretch(1)
        return page

    def reject(self) -> None:
        self._theme_manager.set_mode(self._original_theme_mode)
        super().reject()

    def _open_lists(self) -> None:
        dialog = ListsDialog(str(self.path_edit.text()).strip() or r"C:\zapret", self)
        dialog.exec()

    def _open_maintenance(self) -> None:
        dialog = MaintenanceDialog(
            str(self.path_edit.text()).strip() or r"C:\zapret", self
        )
        dialog.exec()

    def _open_strategy_help(self) -> None:
        dialog = StrategyHelpDialog(
            str(self.path_edit.text()).strip() or r"C:\zapret", self
        )
        dialog.exec()

    @staticmethod
    def _tip(*widgets: QWidget, text: str) -> None:
        for widget in widgets:
            widget.setToolTip(text)
            widget.setToolTipDuration(15000)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Папка zapret", self.path_edit.text())
        if folder:
            self.path_edit.setText(folder)

    def _browse_icon(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Иконка приложения",
            "",
            "Изображения (*.ico *.png *.jpg *.jpeg *.bmp *.webp);;"
            "Иконки (*.ico);;Все файлы (*)",
        )
        if path:
            self.icon_edit.setText(path)

    def _browse_gif(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "GIF для шапки",
            "",
            "Анимация (*.gif);;Все файлы (*)",
        )
        if path:
            self.gif_edit.setText(path)

    def result_settings(self) -> dict:
        data = dict(self._settings)
        data["theme"] = self.theme_combo.currentData()
        data["zapret_dir"] = self.path_edit.text().strip() or r"C:\zapret"
        data["custom_icon"] = self.icon_edit.text().strip()
        data["custom_gif"] = self.gif_edit.text().strip()
        data["check_interval_hours"] = self.interval.value()
        data["watch_service"] = self.watch_enabled.isChecked()
        data["watch_service_seconds"] = self.watch_seconds.value()
        data["auto_restart_service"] = self.auto_restart.isChecked()
        data["auto_update"] = self.auto_update.isChecked()
        data["full_check_after_update"] = self.full_check_after_update.isChecked()
        data["refresh_network_lists"] = self.refresh_network_lists.isChecked()
        data["cleanup_update_backup"] = self.cleanup_update_backup.isChecked()
        data["confirm_switch"] = self.confirm_switch.isChecked()
        data["minimize_to_tray"] = self.minimize.isChecked()
        data["verify_after_switch"] = self.verify_switch.isChecked()
        data["start_with_windows"] = self.start_with_windows.isChecked()
        data["schedule_enabled"] = self.schedule_enabled.isChecked()
        data["ask_before_scheduled"] = self.ask_scheduled.isChecked()
        data["catch_up_missed"] = self.catch_up.isChecked()
        data["quick_check_hours"] = self.quick_hours.value()
        data["full_check_days"] = self.full_days.value()
        data["full_check_time"] = self.full_time.time().toString("HH:mm")
        return data


class StrategyHelpDialog(QDialog):
    """What each strategy does and which packets it substitutes."""
    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Справка по стратегиям")
        fit_window(self, 940, 560)
        self._root = Path(zapret_dir)
        self._paths = (
            strategies.list_strategies(self._root) if self._root.is_dir() else []
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        body = QSplitter(Qt.Orientation.Horizontal)

        self.list = QListWidget()
        self.list.setMinimumWidth(180)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        body.addWidget(self.list)
        body.addWidget(self.text)
        body.setSizes([260, 640])
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)

        hint = QLabel(
            "Описание строится из содержимого .bat: приёмы, маскировка и точки "
            "разреза. После обновления zapret справка обновится сама."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        layout.addWidget(close_buttons(self))

        for path in self._paths:
            item = QListWidgetItem(path.stem)
            item.setToolTip(strategies.describe_strategy(path))
            self.list.addItem(item)
        self.list.currentRowChanged.connect(self._render)
        if self._paths:
            self.list.setCurrentRow(0)
        else:
            self._render(-1)

    def _render(self, row: int) -> None:
        if row < 0 or row >= len(self._paths):
            self.text.setHtml(
                "<p>Стратегий не найдено. "
                "Проверьте папку zapret в настройках.</p>"
            )
            return
        path = self._paths[row]
        facts = strategies.strategy_facts(path)
        rows = [
            ("Приёмы", " + ".join(facts.technique_labels) or "—"),
            ("Подменяет", ", ".join(facts.substitutes) or "—"),
            ("Маскировка", ", ".join(facts.fooling_labels) or "—"),
        ]
        if facts.seqovl:
            rows.append(("Перекрытие", "/".join(facts.seqovl)))
        if facts.split_pos:
            rows.append(("Точка разреза", "/".join(facts.split_pos)))
        if facts.repeats:
            rows.append(("Повторов", str(facts.repeats)))
        if facts.fake_sni:
            rows.append(("Автогенерация SNI", "да"))
        table = "".join(
            "<tr>"
            f"<td style='padding:3px 16px 3px 0;font-weight:600'>{html.escape(key)}</td>"
            f"<td>{html.escape(value)}</td>"
            "</tr>"
            for key, value in rows
        )
        self.text.setHtml(
            f"<h2 style='margin:0 0 4px 0'>{html.escape(path.stem)}</h2>"
            f"<p style='margin:0 0 8px 0'>{html.escape(facts.title)}</p>"
            f"<p>{html.escape(facts.description)}</p>"
            f"<table cellspacing='0'>{table}</table>"
        )


class ListsDialog(QDialog):
    """Editor for the txt files in ``<zapret>\\lists``."""

    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Изменение листов")
        fit_window(self, 900, 560)
        self._folder = maintenance.lists_dir(zapret_dir)
        self._current: Path | None = None
        self._current_row = -1
        self._dirty = False
        self._loading = False


        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        path_label = QLabel(f"Папка: {self._folder}")
        path_label.setObjectName("sub")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(path_label)

        self.notice = NoticeBar()
        layout.addWidget(self.notice)
        body = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setMinimumWidth(180)
        self.editor = QPlainTextEdit()
        self.editor.setTabStopDistance(28)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setPlaceholderText("Выберите файл списка слева.")
        body.addWidget(self.list)
        body.addWidget(self.editor)
        body.setSizes([260, 580])
        body.setStretchFactor(1, 1)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)

        footer = QHBoxLayout()
        self.status = QLabel("—")
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        open_button = QPushButton("Открыть папку")
        open_button.clicked.connect(self._open_folder)
        footer.addWidget(open_button)
        reload_button = QPushButton("Отменить правки")
        reload_button.clicked.connect(self._reload)
        footer.addWidget(reload_button)
        self.save_button = QPushButton("Сохранить")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self._save_clicked)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        layout.addWidget(close_buttons(self, self._close_clicked))

        self.list.currentRowChanged.connect(self._on_row_changed)
        self.editor.textChanged.connect(self._on_text_changed)
        self._populate()
        if self.list.count():
            self.list.setCurrentRow(0)

    def _populate(self) -> None:
        self._loading = True
        self.list.clear()
        files: list[Path] = []
        if self._folder.is_dir():
            files = sorted(
                self._folder.glob("*.txt"),
                key=lambda item: (
                    not item.name.endswith("-user.txt"),
                    item.name.lower(),
                ),
            )
        for path in files:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.list.addItem(item)
        self._loading = False

    def _load(self, row: int) -> None:
        item = self.list.item(row)
        if item is None:
            self._current = None
            self.editor.setPlainText("")
            self.status.setText("—")
            self.save_button.setEnabled(False)
            return
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, "Листы", f"Не удалось прочитать {path}:\n{exc}")
            text = ""
        self._loading = True
        self.editor.setPlainText(text)
        self._loading = False
        self._current = path
        self._dirty = False
        self.save_button.setEnabled(False)
        self._update_status()

    def _update_status(self) -> None:
        if self._current is None:
            self.status.setText("—")
            return
        text = self.editor.toPlainText()
        lines = text.count("\n")
        if text and not text.endswith("\n"):
            lines += 1
        extra = " · изменения не сохранены" if self._dirty else ""
        self.status.setText(f"{self._current.name}: строк {lines}{extra}")

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        self._dirty = True
        self.save_button.setEnabled(True)
        self._update_status()

    def _on_row_changed(self, row: int) -> None:
        if self._loading:
            return
        if not self._maybe_save():
            self._loading = True
            self.list.setCurrentRow(self._current_row)
            self._loading = False
            return
        self._current_row = row
        self._load(row)

    def _maybe_save(self) -> bool:
        if not self._dirty or self._current is None:
            return True
        answer = QMessageBox.question(
            self,
            "Несохранённые изменения",
            f"Сохранить изменения в {self._current.name}?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._save()
        if answer == QMessageBox.StandardButton.Discard:
            return True
        return False

    def _save(self) -> bool:
        if self._current is None:
            return True
        try:
            text = self.editor.toPlainText()
            if text and not text.endswith("\n"):
                text += "\n"
            self._current.write_text(text, encoding="utf-8", newline="\n")
        except OSError as exc:
            QMessageBox.warning(self, "Листы", f"Не удалось сохранить:\n{exc}")
            return False
        self._dirty = False
        self.save_button.setEnabled(False)
        self._update_status()
        return True

    def _save_clicked(self) -> None:
        if self._save():
            if self._current is not None:
                self.status.setText(f"{self._current.name}: сохранено")
                self.notice.show_message("Списки", f"Файл {self._current.name} сохранён.")

    def _reload(self) -> None:
        if self._current_row >= 0:
            self._load(self._current_row)

    def _open_folder(self) -> None:
        try:
            winutil.open_folder(self._folder)
        except OSError as exc:
            QMessageBox.warning(self, "Листы", str(exc))

    def _close_clicked(self) -> None:
        if self._maybe_save():
            self.accept()

    def reject(self) -> None:
        if self._maybe_save():
            super().reject()


class MaintenanceDialog(QDialog):
    """service.bat parity: ipset/hosts updates, filters, fakes, diagnostics."""

    def __init__(self, zapret_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Обслуживание zapret")
        fit_window(self, 860, 680)
        self._root = Path(zapret_dir)
        self._hosts_payload: str | None = None

        self._diagnostic_report = []
        manager = getattr(QApplication.instance(), "_zapret_theme_manager", None)
        if manager:
            manager.changed.connect(self._render_diagnostics)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 10)
        self.tabs = QTabWidget()
        self.tabs.addTab(scroll_page(self._build_filters_tab()), "Фильтры")
        self.tabs.addTab(scroll_page(self._build_hosts_tab()), "Hosts")
        self.tabs.addTab(scroll_page(self._build_fakes_tab()), "Фейки")
        self.tabs.addTab(scroll_page(self._build_diagnostics_tab()), "Диагностика")
        layout.addWidget(self.tabs, 1)
        self.notice = NoticeBar()
        layout.addWidget(self.notice)

        note = QLabel(
            "Фильтры и списки применяются после перезапуска службы "
            "(«Стратегии» → «Сделать текущей»)."
        )
        note.setWordWrap(True)
        note.setObjectName("sub")
        layout.addWidget(note)

        layout.addWidget(close_buttons(self))

        self._refresh_filters()

    # ---------------------------------------------------------- filters tab
    def _build_filters_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.setSpacing(10)

        ipset_box = QGroupBox("IPSet-фильтр")
        ipset_layout = QVBoxLayout(ipset_box)
        self.ipset_status = QLabel("—")
        self.ipset_status.setObjectName("sub")
        self.ipset_status.setWordWrap(True)
        ipset_layout.addWidget(self.ipset_status)
        self.ipset_radios = {
            "loaded": QRadioButton("Загруженный список (lists\\ipset-all.txt)"),
            "none": QRadioButton("Отключён — заглушка 203.0.113.113/32"),
            "any": QRadioButton("Пустой файл — фильтр всех адресов"),
        }
        for radio in self.ipset_radios.values():
            ipset_layout.addWidget(radio)
        ipset_buttons = QHBoxLayout()
        apply_ipset = QPushButton("Применить режим")
        apply_ipset.clicked.connect(self._apply_ipset_mode)
        ipset_buttons.addWidget(apply_ipset)
        update_ipset = QPushButton("Обновить ipset с GitHub")
        update_ipset.clicked.connect(self._update_ipset)
        ipset_buttons.addWidget(update_ipset)
        ipset_buttons.addStretch(1)
        ipset_layout.addLayout(ipset_buttons)
        layout.addWidget(ipset_box)

        game_box = QGroupBox("Игровой фильтр")
        game_layout = QGridLayout(game_box)
        game_layout.setHorizontalSpacing(10)
        game_layout.setVerticalSpacing(8)
        game_layout.addWidget(QLabel("Режим:"), 0, 0)
        self.game_mode = QComboBox()
        for key, label in maintenance.GAME_MODES.items():
            self.game_mode.addItem(label, key)
        game_layout.addWidget(self.game_mode, 0, 1)
        game_layout.addWidget(QLabel("TCP-порты:"), 1, 0)
        self.game_tcp = QLineEdit()
        self.game_tcp.setPlaceholderText("1024-65535 или 1024-1934,1936-65535")
        game_layout.addWidget(self.game_tcp, 1, 1)
        game_layout.addWidget(QLabel("UDP-порты:"), 2, 0)
        self.game_udp = QLineEdit()
        self.game_udp.setPlaceholderText("1024-65535")
        game_layout.addWidget(self.game_udp, 2, 1)
        apply_game = QPushButton("Сохранить игровой фильтр")
        apply_game.clicked.connect(self._apply_game_filter)
        game_layout.addWidget(apply_game, 3, 1)
        layout.addWidget(game_box)

        updates_box = QGroupBox("Проверка обновлений zapret")
        updates_layout = QVBoxLayout(updates_box)
        self.check_updates_box = QCheckBox(
            "service.bat проверяет обновления при запуске стратегии"
        )
        self.check_updates_box.toggled.connect(self._toggle_check_updates)
        updates_layout.addWidget(self.check_updates_box)
        layout.addWidget(updates_box)

        layout.addStretch(1)
        return page

    def _refresh_filters(self) -> None:
        status = maintenance.ipset_status(self._root)
        labels = {
            "loaded": "загруженный список",
            "none": "отключён (заглушка)",
            "any": "пустой файл (все адреса)",
            "missing": "файл не найден",
        }
        backup = maintenance.ipset_backup_path(self._root)
        backup_note = " · есть резервная копия" if backup.is_file() else " · резервной копии нет"
        self.ipset_status.setText(f"Сейчас: {labels.get(status, status)}{backup_note}")
        radio = self.ipset_radios.get(status)
        if radio is not None:
            radio.setChecked(True)

        data = maintenance.game_filter_status(self._root)
        index = self.game_mode.findData(data["mode"])
        self.game_mode.setCurrentIndex(max(0, index))
        self.game_tcp.setText(data["tcp"])
        self.game_udp.setText(data["udp"])

        self.check_updates_box.blockSignals(True)
        self.check_updates_box.setChecked(
            maintenance.check_updates_enabled(self._root)
        )
        self.check_updates_box.blockSignals(False)

    def _apply_ipset_mode(self) -> None:
        mode = next(
            (key for key, radio in self.ipset_radios.items() if radio.isChecked()),
            "",
        )
        if not mode:
            return
        try:
            maintenance.set_ipset_mode(self._root, mode)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "IPSet", str(exc))
            return
        self._refresh_filters()

        self.notice.show_message("IPSet", "Режим сохранён. Перезапустите службу, чтобы применить.")

    def _update_ipset(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            count = maintenance.update_ipset(self._root)
        except maintenance.MaintenanceError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "IPSet", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._refresh_filters()
        self.notice.show_message("IPSet", f"Список обновлён: {count} адресов.")

    def _apply_game_filter(self) -> None:
        try:
            maintenance.save_game_filter(
                self._root,
                str(self.game_mode.currentData()),
                self.game_tcp.text().strip(),
                self.game_udp.text().strip(),
            )
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Игровой фильтр", str(exc))
            return
        self._refresh_filters()
        self.notice.show_message(
            "Игровой фильтр",
            "Сохранено. Перезапустите службу, чтобы применить.",
        )

    def _toggle_check_updates(self, enabled: bool) -> None:
        try:
            maintenance.set_check_updates(self._root, enabled)
        except OSError as exc:
            QMessageBox.warning(self, "Обновления", str(exc))
            self._refresh_filters()

    # ------------------------------------------------------------ hosts tab
    def _build_hosts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        path_label = QLabel(f"Файл: {maintenance.HOSTS_PATH}")
        path_label.setWordWrap(True)
        path_label.setObjectName("sub")
        layout.addWidget(path_label)

        self.hosts_status = QLabel("—")
        layout.addWidget(self.hosts_status)

        hint = QLabel(
            "Блок zapret добавляется между маркерами, остальные строки hosts "
            "не изменяются. Для записи нужны права администратора. "
            "Дополнительные записи ниже хранятся отдельно и добавляются в блок "
            "при каждом обновлении списка."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        self.hosts_preview = QPlainTextEdit()
        self.hosts_preview.setMinimumHeight(140)
        self.hosts_preview.setReadOnly(True)
        self.hosts_preview.setPlaceholderText(
            "Нажмите «Проверить обновление», чтобы скачать список с GitHub."
        )
        layout.addWidget(self.hosts_preview, 1)

        extras_box = QGroupBox("Дополнительные записи")
        extras_layout = QVBoxLayout(extras_box)
        extras_layout.setSpacing(8)
        self.extra_hosts_status = QLabel("—")
        self.extra_hosts_status.setObjectName("sub")
        self.extra_hosts_status.setWordWrap(True)
        extras_layout.addWidget(self.extra_hosts_status)
        self.extra_hosts_edit = QPlainTextEdit()
        self.extra_hosts_edit.setMinimumHeight(140)
        self.extra_hosts_edit.setPlaceholderText(
            "По одной записи в строке, например:\n"
            "104.25.158.178 finland10000.discord.media"
        )
        extras_layout.addWidget(self.extra_hosts_edit, 1)
        extras_row = QHBoxLayout()
        extras_save = QPushButton("Сохранить и применить")
        extras_save.clicked.connect(self._save_extra_hosts)
        extras_row.addWidget(extras_save)
        extras_import = QPushButton("Загрузить из файла…")
        extras_import.clicked.connect(self._import_extra_hosts)
        extras_row.addWidget(extras_import)
        extras_discord = QPushButton("Discord voice (200)")
        extras_discord.clicked.connect(self._add_discord_voice)
        extras_row.addWidget(extras_discord)
        extras_clear = QPushButton("Очистить")
        extras_clear.clicked.connect(self.extra_hosts_edit.clear)
        extras_row.addWidget(extras_clear)
        extras_row.addStretch(1)
        extras_layout.addLayout(extras_row)
        layout.addWidget(extras_box, 1)

        row = QHBoxLayout()
        check = QPushButton("Проверить обновление")
        check.clicked.connect(self._check_hosts)
        row.addWidget(check)
        self.apply_hosts_button = QPushButton("Записать в hosts")
        self.apply_hosts_button.setEnabled(False)
        self.apply_hosts_button.clicked.connect(self._apply_hosts)
        row.addWidget(self.apply_hosts_button)
        remove = QPushButton("Удалить блок zapret")
        remove.clicked.connect(self._remove_hosts)
        row.addWidget(remove)
        open_button = QPushButton("Открыть hosts")
        open_button.clicked.connect(self._open_hosts)
        row.addWidget(open_button)
        row.addStretch(1)
        layout.addLayout(row)
        self._refresh_hosts_status()
        self._refresh_extra_hosts()
        return page

    def _refresh_extra_hosts(self) -> None:
        text = maintenance.read_extra_hosts()
        self.extra_hosts_edit.setPlainText(text)
        count = sum(
            1 for line in text.splitlines() if line.strip() and not line.startswith("#")
        )
        self.extra_hosts_status.setText(
            f"Записей: {count} · файл: {maintenance.EXTRA_HOSTS_FILE}"
        )

    def _save_extra_hosts(self) -> None:
        try:
            count = maintenance.apply_extra_hosts(
                self.extra_hosts_edit.toPlainText()
            )
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        maintenance.flush_dns()
        self.extra_hosts_edit.setPlainText(maintenance.read_extra_hosts())
        self._refresh_extra_hosts()
        self._refresh_hosts_status()
        self.notice.show_message(
            "Hosts",
            f"Сохранено записей: {count}. Блок zapret обновлён, кэш DNS сброшен.",
        )

    def _import_extra_hosts(self) -> None:
        start = str(Path.home() / "Documents")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Загрузить записи hosts",
            start,
            "Файлы hosts (*.txt *.hosts hosts);;Все файлы (*)",
        )
        if not path:
            return
        try:
            imported = maintenance.import_extra_hosts(path)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        if not imported:
            self.notice.show_message("Hosts", "В файле не найдено записей вида «IP имя».")
            return
        merged = maintenance.merge_hosts(
            self.extra_hosts_edit.toPlainText(), imported
        )
        self.extra_hosts_edit.setPlainText(merged)
        self.notice.show_message(
            "Hosts",
            f"Загружено записей: {len(imported.splitlines())}. "
            "Проверьте список и нажмите «Сохранить и применить».",
        )

    def _add_discord_voice(self) -> None:
        merged = maintenance.merge_hosts(
            self.extra_hosts_edit.toPlainText(),
            maintenance.discord_voice_entries(),
        )
        self.extra_hosts_edit.setPlainText(merged)
        self.notice.show_message(
            "Hosts",
            "Добавлены записи finland10000–finland10199.discord.media. "
            "Нажмите «Сохранить и применить».",
        )

    def _refresh_hosts_status(self) -> None:
        try:
            state = maintenance.hosts_state()
        except maintenance.MaintenanceError as exc:
            self.hosts_status.setText(str(exc))
            return
        labels = {
            "missing": "В hosts нет блока zapret (маркеров Zapret Monitor) — можно добавить.",
            "current": "Блок zapret есть в hosts.",
        }
        self.hosts_status.setText(labels.get(state, state))

    def _check_hosts(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            fetch = maintenance.fetch_hosts()
            effective = maintenance.merge_hosts(
                fetch, self.extra_hosts_edit.toPlainText()
            )
            state = maintenance.hosts_state(effective)
        except maintenance.MaintenanceError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self._hosts_payload = fetch
        self.hosts_preview.setPlainText(effective)
        if state == "current":
            self.hosts_status.setText("Hosts уже актуален — обновление не нужно.")
            self.apply_hosts_button.setEnabled(False)
        elif maintenance.hosts_mappings_without_block(fetch):
            self.hosts_status.setText(
                "Записи из списка уже есть в hosts, но без маркеров Zapret Monitor. "
                "«Записать в hosts» добавит маркеры и не продублирует строки; "
                "дополнительные записи тоже будут добавлены."
            )
            self.apply_hosts_button.setEnabled(True)
        else:
            self.hosts_status.setText(
                "Доступно обновление hosts — проверьте список и нажмите "
                "«Записать в hosts»."
            )
            self.apply_hosts_button.setEnabled(True)

    def _apply_hosts(self) -> None:
        if not self._hosts_payload:
            return
        try:
            maintenance.save_extra_hosts(self.extra_hosts_edit.toPlainText())
            maintenance.apply_hosts(self._hosts_payload)
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        maintenance.flush_dns()
        self.extra_hosts_edit.setPlainText(maintenance.read_extra_hosts())
        self.apply_hosts_button.setEnabled(False)
        self._refresh_extra_hosts()
        self._refresh_hosts_status()
        self.hosts_status.setText("Блок zapret записан в hosts, кэш DNS сброшен.")
        self.notice.show_message("Hosts", "Hosts обновлён.")

    def _remove_hosts(self) -> None:
        answer = QMessageBox.question(
            self,
            "Hosts",
            "Удалить блок zapret из hosts?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = maintenance.remove_hosts_block()
        except maintenance.MaintenanceError as exc:
            QMessageBox.warning(self, "Hosts", str(exc))
            return
        maintenance.flush_dns()
        self._refresh_hosts_status()
        if not removed:
            self.notice.show_message("Hosts", "Блока zapret в hosts не было.")

    def _open_hosts(self) -> None:
        import subprocess

        subprocess.Popen(["notepad.exe", str(maintenance.HOSTS_PATH)])

    # ------------------------------------------------------------ fakes tab
    def _build_fakes_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        hint = QLabel(
            "ACTIVE_DISCORD_UDP.bin и ACTIVE_GAME_UDP.bin — файлы, которые "
            "подставляют стратегии. Можно заменить их на любой фейк из bin."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sub")
        layout.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("Фейк для Discord:"), 0, 0)
        self.discord_fake = QComboBox()
        grid.addWidget(self.discord_fake, 0, 1)
        grid.addWidget(QLabel("Фейк для игр:"), 1, 0)
        self.game_fake = QComboBox()
        grid.addWidget(self.game_fake, 1, 1)
        layout.addLayout(grid)

        self.fake_status = QLabel("—")
        self.fake_status.setObjectName("sub")
        self.fake_status.setWordWrap(True)
        layout.addWidget(self.fake_status)

        apply_button = QPushButton("Применить и перезапустить службу")
        apply_button.clicked.connect(self._apply_fakes)
        layout.addWidget(apply_button)
        layout.addStretch(1)
        self._refresh_fakes()
        return page

    def _refresh_fakes(self) -> None:
        candidates = maintenance.fake_candidates(self._root)
        active = maintenance.active_fakes(self._root)
        for combo, key in ((self.discord_fake, "discord"), (self.game_fake, "game")):
            combo.clear()
            combo.addItem("— не менять —", "")
            for path in candidates:
                combo.addItem(path.name, path.name)
            index = combo.findData(active.get(key) or "")
            combo.setCurrentIndex(max(0, index))
        self.fake_status.setText(
            "Сейчас: Discord — {0}, игры — {1}".format(
                active.get("discord") or "не определён",
                active.get("game") or "не определён",
            )
        )

    def _apply_fakes(self) -> None:
        discord = self.discord_fake.currentData() or None
        game = self.game_fake.currentData() or None
        if not discord and not game:
            return
        try:
            maintenance.set_active_fakes(self._root, discord, game)
        except (OSError, maintenance.MaintenanceError) as exc:
            QMessageBox.warning(self, "Фейки", str(exc))
            return
        self._refresh_fakes()
        if winutil.service_state() != "RUNNING":
            self.notice.show_message(
                "Фейки",
                "Файлы заменены. Служба не запущена — изменения применятся "
                "при следующем запуске.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Фейки",
            "Файлы заменены. Перезапустить службу zapret сейчас, чтобы "
            "применить изменения?\n\nОбход DPI на несколько секунд прервётся.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if winutil.stop_service() and winutil.start_service():
            self.notice.show_message("Фейки", "Служба перезапущена с новыми фейками.")
        else:
            QMessageBox.warning(
                self,
                "Фейки",
                "Не удалось перезапустить службу. Переустановите стратегию "
                "кнопкой «Сделать текущей».",
            )

    # ------------------------------------------------------ diagnostics tab
    def _build_diagnostics_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        self.diag_text = QTextEdit()
        self.diag_text.setMinimumHeight(240)
        self.diag_text.setReadOnly(True)
        self.diag_text.setPlaceholderText(
            "Нажмите «Проверить», чтобы увидеть состояние zapret."
        )
        layout.addWidget(self.diag_text, 1)

        row = QHBoxLayout()
        run_button = QPushButton("Проверить")
        run_button.setObjectName("primary")
        run_button.clicked.connect(self._run_diagnostics)
        row.addWidget(run_button)
        timestamps = QPushButton("Включить метки времени TCP")
        timestamps.clicked.connect(self._enable_timestamps)
        row.addWidget(timestamps)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _run_diagnostics(self) -> None:
        self._diagnostic_report = maintenance.diagnostics(self._root)
        self._render_diagnostics()

    def _render_diagnostics(self, *_args) -> None:
        if not self._diagnostic_report:
            return
        theme = theme_colors()
        colors = {
            "ok": theme["success"],
            "warn": theme["warning"],
            "error": theme["error"],
            "info": theme["muted"],
        }
        marks = {"ok": "✓", "warn": "!", "error": "✕", "info": "·"}
        parts = []
        for level, text in self._diagnostic_report:
            parts.append(
                f"<p style='margin:4px 0;color:{colors.get(level, theme['text'])}'>"
                f"{marks.get(level, '·')} {html.escape(text)}</p>"
            )
        self.diag_text.setHtml("".join(parts))

    def _enable_timestamps(self) -> None:
        ok, output = maintenance.enable_tcp_timestamps()
        if ok:
            self.notice.show_message("Диагностика", "Метки времени TCP включены.")
            self._run_diagnostics()
        else:
            QMessageBox.warning(
                self,
                "Диагностика",
                "Не удалось включить метки времени TCP.\n" + output,
            )


class MainWindow(QMainWindow):
    operation_phase = Signal(str)
    # Emitted from the worker thread; Qt queues it to the GUI thread.
    test_progress = Signal(int, int)
    watcher_result = Signal(str, bool, int, str)
    restart_result = Signal(bool, str, str)

    def __init__(self, admin: bool):
        super().__init__()
        self.admin = admin
        self.cfg = config.load_config()
        self.root = Path(self.cfg["zapret_dir"])
        self.local_version = "—"
        self.strategy = ""
        self.service_state = "UNKNOWN"
        self.winws = False
        self.winws_exe = ""
        self._repair_attempted = False
        self.update_info: versions.UpdateInfo | None = None
        self.worker: Worker | None = None
        self._pending_ok = None
        self._cancellable = False
        self._quitting = False
        self._tray_hint_shown = False
        self._last_status_color = GRAY
        self._scheduled_prompt_open = False
        self._scheduled_kind: str | None = None
        self._startup_grace_until = datetime.now()
        self.movie: QMovie | None = None
        self._watch_timer: QTimer | None = None
        self._watcher_busy = False
        self._restart_pending = False
        self._watch_expected_running = False
        self._mini_monitor: MiniMonitorDialog | None = None

        self.setWindowTitle(APP_TITLE)
        available = self.screen().availableGeometry()
        self.resize(min(1060, available.width() - 40), min(760, available.height() - 60))
        self.setWindowIcon(window_icon(self._icon_path()))

        self._build_ui()
        theme_manager = apply_theme(QApplication.instance(), self.cfg.get("theme", "dark"))
        theme_manager.changed.connect(self._theme_changed)
        self._theme_changed()
        self.test_progress.connect(self._set_test_progress)
        self.watcher_result.connect(self._on_watch_result)
        self.restart_result.connect(self._on_restart_result)
        self._build_tray()
        self._reload_history()
        self.refresh_status()
        self._refresh_strategy_table()
        ui_state.restore(self, self.cfg.get("ui_state"))
        QApplication.instance().aboutToQuit.connect(self._save_ui_state)
        self._setup_timer()
        self._setup_scheduler()
        self._setup_watcher()
        self._set_busy(False)

        if not admin:
            self.lbl_banner.setText(
                "Приложение запущено без прав администратора: обновление и тесты недоступны."
            )
            self.lbl_banner.show()
            for button in (self.btn_quick, self.btn_full):
                button.setEnabled(False)

        QTimer.singleShot(600, lambda: self.check_updates(silent=True))

    # ---------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("page")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(14)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        title = QLabel(APP_TITLE)
        title.setObjectName("title")
        title_row.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        self.gif_label = QLabel()
        self.gif_label.setObjectName("gif")
        self.gif_label.setFixedSize(GIF_SIZE, GIF_SIZE)
        self.gif_label.setToolTip("Декоративная анимация · состояние службы показано ниже")
        self.gif_label.hide()
        title_row.addWidget(self.gif_label, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        self._reload_gif()
        titles.addLayout(title_row)
        self.lbl_path = QLabel(str(self.root))
        self.lbl_path.setObjectName("path")
        titles.addWidget(self.lbl_path)
        header.addLayout(titles)
        header.addStretch(1)
        self.btn_settings = QPushButton()
        self.btn_settings.setObjectName("iconButton")
        self.btn_settings.setIcon(make_gear_icon(theme_colors()["text"]))
        self.btn_settings.setIconSize(QSize(24, 24))
        self.btn_settings.setFixedSize(38, 38)
        self.btn_settings.setToolTip("Настройки")
        self.btn_settings.setAccessibleName("Настройки")
        self.btn_settings.clicked.connect(self._open_settings)
        header.addWidget(self.btn_settings, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(header)

        self.notice = NoticeBar()
        outer.addWidget(self.notice)

        self.lbl_banner = QLabel()
        self.lbl_banner.setObjectName("banner")
        self.lbl_banner.setWordWrap(True)
        self.lbl_banner.hide()
        outer.addWidget(self.lbl_banner)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_overview_tab(), "Обзор")
        self.tabs.addTab(self._build_strategies_tab(), "Стратегии")
        self.tabs.addTab(self._build_activity_tab(), "История и журнал")
        self.tabs.currentChanged.connect(self._tab_changed)
        outer.addWidget(self.tabs, 1)

        self.operation = QFrame()
        self.operation.setObjectName("card")
        operation_layout = QVBoxLayout(self.operation)
        operation_layout.setContentsMargins(16, 12, 16, 12)
        operation_head = QHBoxLayout()
        self.lbl_operation = QLabel("Выполняется операция…")
        self.lbl_operation.setWordWrap(True)
        operation_head.addWidget(self.lbl_operation, 1)
        self.btn_cancel = QPushButton("Прервать")
        self.btn_cancel.setObjectName("danger")
        self.btn_cancel.clicked.connect(self._cancel_task)
        operation_head.addWidget(self.btn_cancel)
        operation_layout.addLayout(operation_head)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress.setFixedHeight(24)
        operation_layout.addWidget(self.progress)
        self.operation_phase.connect(self._show_operation_phase)
        outer.addWidget(self.operation)

        self.statusBar().showMessage("Готово")

    def _build_overview_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(12)

        self.card = QFrame()
        self.card.setObjectName("card")
        card_layout = QHBoxLayout(self.card)
        card_layout.setContentsMargins(22, 22, 22, 22)
        self.lbl_service, self.lbl_service_sub = self._add_stat(
            card_layout, "Состояние службы zapret"
        )
        self.lbl_service.setObjectName("heroValue")
        layout.addWidget(self.card)

        self.lbl_next_step = QLabel()
        self.lbl_next_step.setWordWrap(True)
        self.lbl_next_step.setObjectName("sub")
        layout.addWidget(self.lbl_next_step)

        details = QFrame()
        details.setObjectName("card")
        details_layout = QHBoxLayout(details)
        details_layout.setContentsMargins(22, 18, 22, 18)
        details_layout.setSpacing(24)

        self.lbl_version, self.lbl_version_sub = self._add_stat(
            details_layout, "Версия zapret"
        )
        self.lbl_strategy, self.lbl_strategy_sub = self._add_stat(
            details_layout, "Текущая стратегия"
        )
        layout.addWidget(details)

        actions = QHBoxLayout()
        self.btn_check = QPushButton("Проверить обновления")
        self.btn_check.clicked.connect(lambda: self.check_updates(silent=False))
        self.btn_quick = QPushButton("Быстрая проверка")
        self.btn_quick.setObjectName("primary")
        self.btn_quick.clicked.connect(lambda: self.quick_check())
        self.btn_full = QPushButton("Полная проверка")
        self.btn_full.clicked.connect(self.full_check)
        self.btn_quick.setToolTip("Проверить доступность целей с текущей установленной стратегией")
        self.btn_full.setToolTip("Сравнить все стратегии и предложить лучшую; займёт несколько минут")
        self.btn_check.setToolTip("Найти новую версию zapret; установка — только после подтверждения")
        more = QPushButton("Ещё…")
        more_menu = QMenu(more)
        self.btn_folder = more_menu.addAction("Открыть папку zapret")
        self.btn_folder.triggered.connect(self._open_folder)
        self.btn_monitor = more_menu.addAction("Мини-монитор ресурсов")
        self.btn_monitor.setToolTip(
            "Мини-монитор: процессор, память и диск процесса winws (winws.exe / winws2.exe)"
        )
        self.btn_monitor.triggered.connect(self._open_mini_monitor)
        help_action = more_menu.addAction("Как пользоваться…")
        help_action.triggered.connect(self._open_usage)
        more.setMenu(more_menu)

        for button in (
            self.btn_quick,
            self.btn_full,
            self.btn_check,
            more,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        warning = QLabel("Во время проверки обход DPI временно приостанавливается.")
        warning.setObjectName("sub")
        warning.setWordWrap(True)
        layout.addWidget(warning)

        recovery_card = QFrame()
        recovery_card.setObjectName("card")
        recovery_layout = QVBoxLayout(recovery_card)
        recovery_layout.setContentsMargins(18, 14, 18, 14)
        recovery_layout.addWidget(self._section_label("РЕЗЕРВНЫЕ КОПИИ И ВОССТАНОВЛЕНИЕ"))
        hint = QLabel(
            "Перед обновлением копия создаётся автоматически. Можно сохранить её и вручную. "
            "Неудачное обновление откатывается автоматически. После успешных проверок его копия "
            "может удаляться (настройки → Обновления). Ручные копии сохраняются."
        )
        hint.setObjectName("sub")
        hint.setWordWrap(True)
        recovery_layout.addWidget(hint)
        recovery_actions = QHBoxLayout()
        self.btn_backup = QPushButton("Сохранить копию")
        self.btn_backup.clicked.connect(self.create_recovery_point)
        self.btn_restore = QPushButton("Восстановить версию…")
        self.btn_restore.clicked.connect(self.restore_recovery_point)
        self.btn_backups_folder = QPushButton("Папка копий")
        self.btn_backups_folder.clicked.connect(self._open_backups_folder)
        for button in (self.btn_backup, self.btn_restore, self.btn_backups_folder):
            recovery_actions.addWidget(button)
        recovery_layout.addLayout(recovery_actions)
        self.btn_list_changes = QPushButton("Изменения списков…")
        self.btn_list_changes.setToolTip("Сравнить списки, которые не удалось объединить автоматически")
        self.btn_list_changes.clicked.connect(self.review_list_changes)
        recovery_layout.addWidget(self.btn_list_changes)
        merge_hint = QLabel("Ваши правки обычных списков сохраняются при объединении. Hosts и IPSet обновляются из релиза.")
        merge_hint.setObjectName("sub")
        merge_hint.setWordWrap(True)
        recovery_layout.addWidget(merge_hint)
        layout.addWidget(recovery_card)

        result_card = QFrame()
        result_card.setObjectName("card")
        result_layout = QVBoxLayout(result_card)
        result_layout.setContentsMargins(22, 18, 22, 18)
        caption = QLabel("Последняя проверка текущей стратегии")
        caption.setObjectName("caption")
        result_layout.addWidget(caption)
        self.lbl_last_result = QLabel("Проверок ещё не было")
        self.lbl_last_result.setObjectName("value")
        self.lbl_last_result.setWordWrap(True)
        result_layout.addWidget(self.lbl_last_result)
        self.result_bar = QProgressBar()
        self.result_bar.setRange(0, 100)
        self.result_bar.setTextVisible(False)
        self.result_bar.setFixedHeight(10)
        result_layout.addWidget(self.result_bar)
        self.lbl_last_result_sub = QLabel("Запустите быструю проверку, чтобы получить результат.")
        self.lbl_last_result_sub.setObjectName("sub")
        self.lbl_last_result_sub.setWordWrap(True)
        result_layout.addWidget(self.lbl_last_result_sub)
        layout.addWidget(result_card)

        self.lbl_overview_schedule = QLabel()
        self.lbl_overview_schedule.setObjectName("sub")
        self.lbl_overview_schedule.setWordWrap(True)
        layout.addWidget(self.lbl_overview_schedule)
        layout.addStretch(1)
        return scroll_page(tab)

    def _build_activity_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 12, 0, 0)
        splitter = QSplitter(Qt.Orientation.Vertical)
        self.activity_splitter = splitter

        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(6)
        log_layout.addWidget(self._section_label("ЖУРНАЛ"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Здесь появятся подробности проверок, обновлений и работы службы.")
        self.log.setMaximumBlockCount(6000)
        self.log.setFont(QFont("Consolas", 9))
        log_layout.addWidget(self.log)
        splitter.addWidget(log_box)

        history_box = QWidget()
        history_layout = QVBoxLayout(history_box)
        history_layout.setContentsMargins(0, 0, 0, 0)
        history_layout.setSpacing(6)
        history_layout.addWidget(self._section_label("ИСТОРИЯ ПРОВЕРОК"))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Дата", "Режим", "Стратегия", "OK", "Лучшая", "Вердикт"]
        )
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((160, 110, 200, 90, 200)):
            self.table.setColumnWidth(column, width)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lbl_history_empty = QLabel("История пуста — результаты появятся после первой проверки.")
        self.lbl_history_empty.setObjectName("sub")
        self.lbl_history_empty.setWordWrap(True)
        history_layout.addWidget(self.lbl_history_empty)
        history_layout.addWidget(self.table)
        splitter.addWidget(history_box)

        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)
        return tab

    def _build_strategies_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(10)

        info = QHBoxLayout()
        self.lbl_strategy_source = QLabel("Данные: ещё нет результатов тестов")
        self.lbl_strategy_source.setObjectName("sub")
        self.lbl_strategy_source.setWordWrap(True)
        info.addWidget(self.lbl_strategy_source, 1)

        self.btn_strat_test_selected = QPushButton("Проверить выбранную")
        self.btn_strat_test_selected.clicked.connect(self.test_selected_strategy)
        self.btn_strat_switch = QPushButton("Сделать текущей")
        self.btn_strat_switch.setObjectName("primary")
        self.btn_strat_switch.clicked.connect(self.switch_selected_strategy)
        self.btn_strat_test_all = QPushButton("Проверить все")
        self.btn_strat_test_all.clicked.connect(self.full_check)
        self.btn_strat_reload = QPushButton("Обновить данные")
        self.btn_strat_reload.clicked.connect(self._refresh_strategy_table)
        for button in (
            self.btn_strat_test_selected,
            self.btn_strat_switch,
            self.btn_strat_test_all,
            self.btn_strat_reload,
        ):
            info.addWidget(button)
        layout.addLayout(info)

        stop_row = QHBoxLayout()
        self.btn_strat_disable = QPushButton("Отключить стратегию")
        self.btn_strat_disable.setObjectName("danger")
        self.btn_strat_disable.setToolTip("Остановить zapret без удаления установленной стратегии")
        self.btn_strat_disable.clicked.connect(self.disable_strategy)
        stop_row.addWidget(self.btn_strat_disable)
        stop_hint = QLabel("Остановка текущей службы, независимо от выбранной строки.")
        stop_hint.setObjectName("sub")
        stop_hint.setWordWrap(True)
        stop_row.addWidget(stop_hint, 1)
        layout.addLayout(stop_row)

        self.strategy_filters = StrategyFilters()
        self.strategy_filter = self.strategy_filters.mode
        self.strategy_search = self.strategy_filters.search
        layout.addWidget(self.strategy_filters)

        self.strat_table = QTableWidget(0, 4)
        self.strat_table.setHorizontalHeaderLabels(
            ["Стратегия", "Результат", "Проверено", "Статус"]
        )
        header_view = self.strat_table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.strat_table.setColumnWidth(1, 190)
        self.strat_table.setColumnWidth(2, 130)
        self.strat_table.setColumnWidth(3, 280)
        self.strat_table.verticalHeader().setVisible(False)
        self.strat_table.verticalHeader().setDefaultSectionSize(46)
        self.strat_table.setShowGrid(False)
        self.strat_table.setItemDelegate(ThemeItemDelegate(self.strat_table))
        self.strat_table.setItemDelegateForColumn(1, ResultDelegate(self.strat_table))
        self.strat_table.setItemDelegateForColumn(3, StatusDelegate(self.strat_table))
        self.strat_table.setAlternatingRowColors(True)
        self.strat_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.strat_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.strat_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.strat_table.setSortingEnabled(True)
        self.strat_table.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.strat_table.doubleClicked.connect(
            lambda _index: self._show_selected_strategy_help()
        )
        self.strat_table.itemSelectionChanged.connect(self._update_strategy_help)
        self.strategy_filters.changed.connect(self._apply_strategy_filters)
        self.strat_table.model().layoutChanged.connect(self._apply_strategy_filters)
        layout.addWidget(self.strat_table, 1)

        self.lbl_strategy_empty = QLabel()
        self.lbl_strategy_empty.setObjectName("sub")
        self.lbl_strategy_empty.setWordWrap(True)
        self.lbl_strategy_empty.hide()
        layout.addWidget(self.lbl_strategy_empty)

        self.lbl_strategy_help = QLabel(
            "Выберите стратегию — покажу, что она делает."
        )
        self.lbl_strategy_help.setObjectName("sub")
        self.lbl_strategy_help.setWordWrap(True)
        layout.addWidget(self.lbl_strategy_help)

        self.lbl_schedule = QLabel()
        self.lbl_schedule.setObjectName("sub")
        self.lbl_schedule.setWordWrap(True)
        layout.addWidget(self.lbl_schedule)

        note = QLabel(
            "Данные объединяются из всех файлов utils\\test results: для каждой "
            "стратегии показывается самый свежий результат. Быстрая проверка "
            "обновляет одну стратегию, полная — все сразу. Для смены стратегии "
            "выберите строку и нажмите «Сделать текущей»."
        )
        note.setObjectName("sub")
        note.setWordWrap(True)
        layout.addWidget(note)
        return tab

    def _apply_strategy_filters(self, *_args) -> None:
        visible = self.strategy_filters.apply(self.strat_table)
        row = self.strat_table.currentRow()
        if row >= 0 and self.strat_table.isRowHidden(row):
            self.strat_table.clearSelection()
            self.strat_table.setCurrentCell(-1, -1)
        self.lbl_strategy_empty.setVisible(visible == 0)
        self.lbl_strategy_empty.setText(
            "Стратегии не найдены. Проверьте папку zapret в настройках."
            if self.strat_table.rowCount() == 0 else
            "По выбранному фильтру ничего не найдено. Измените фильтр или очистите поиск."
        )
        self._update_strategy_help()

    def _update_strategy_actions(self) -> None:
        row = self.strat_table.currentRow()
        selected = bool(self.strat_table.selectedItems()) and row >= 0 and not self.strat_table.isRowHidden(row)
        enabled = selected and self.admin and not getattr(self, "_busy", False)
        self.btn_strat_test_selected.setEnabled(enabled)
        self.btn_strat_switch.setEnabled(enabled)
        self.btn_strat_disable.setEnabled(
            self.admin and not getattr(self, "_busy", False)
            and not getattr(self, "_restart_pending", False)
            and (self.service_state == "RUNNING" or self.winws)
        )

    def _theme_changed(self, *_args) -> None:
        self.btn_settings.setIcon(make_gear_icon(theme_colors()["text"]))
        self.strat_table.viewport().update()
        colors = theme_colors()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 5)
            if item:
                tone = item.data(Qt.ItemDataRole.UserRole)
                item.setForeground(QColor(colors.get(tone, colors["text"])))

    def _save_ui_state(self) -> None:
        if getattr(self, "_recovery_active", False):
            return
        self.cfg["ui_state"] = ui_state.capture(self)
        try:
            config.save_config(self.cfg)
        except OSError as exc:
            self.append_log(f"[monitor] Не удалось сохранить расположение окна: {exc}")

    def _show_selected_strategy_help(self) -> None:
        dialog = StrategyHelpDialog(str(self.root), self)
        selected = self._selected_strategy_name()
        for row in range(dialog.list.count()):
            if dialog.list.item(row).text() == selected:
                dialog.list.setCurrentRow(row)
                break
        dialog.exec()

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    # ---------------------------------------------------------- appearance
    def _icon_path(self) -> Path:
        custom = str(self.cfg.get("custom_icon") or "").strip()
        if custom:
            candidate = Path(custom)
            if candidate.is_file():
                return candidate
        return DEFAULT_ICON_PATH

    def _gif_path(self) -> Path:
        custom = str(self.cfg.get("custom_gif") or "").strip()
        if custom:
            candidate = Path(custom)
            if candidate.is_file():
                return candidate
        return DEFAULT_GIF_PATH

    def _shortcut_icon_path(self) -> Path:
        icon = self._icon_path()
        if icon.suffix.lower() == ".ico":
            return icon
        try:
            return convert_to_ico(icon, config.ASSETS_DIR / "shortcut.ico")
        except (OSError, ValueError) as exc:
            self.append_log(f"[monitor] Иконка ярлыка: {exc}")
            return DEFAULT_ICON_PATH

    def _reload_gif(self) -> None:
        if self.movie is not None:
            self.movie.stop()
            self.movie = None
        self.gif_label.hide()
        path = self._gif_path()
        if not path.is_file():
            return
        movie = QMovie(str(path))
        if not movie.isValid():
            return
        movie.setScaledSize(QSize(GIF_SIZE, GIF_SIZE))
        self.movie = movie
        self.gif_label.setMovie(movie)
        self.gif_label.show()
        movie.start()
        if not self.isVisible():
            movie.setPaused(True)

    def _apply_appearance(self) -> None:
        apply_theme(QApplication.instance(), self.cfg.get("theme", "dark"))
        self.setWindowIcon(window_icon(self._icon_path()))
        self._reload_gif()
        shortcut = winutil.desktop_shortcut_path()
        if not shortcut.is_file():
            return
        try:
            winutil.create_desktop_shortcut(self._shortcut_icon_path())
        except Exception as exc:  # noqa: BLE001
            self.append_log(f"[monitor] Не удалось обновить ярлык: {exc}")
            return
        self.append_log("[monitor] Иконка ярлыка на рабочем столе обновлена.")

    def _import_custom_assets(self) -> None:
        config.ensure_dirs()
        for key, stem in (("custom_icon", "icon"), ("custom_gif", "gif")):
            raw = str(self.cfg.get(key) or "").strip()
            if not raw:
                continue
            source = Path(raw)
            if not source.is_file():
                self.append_log(
                    f"[monitor] Файл не найден, используется значение по умолчанию: {source}"
                )
                self.cfg[key] = ""
                continue
            try:
                destination = config.ASSETS_DIR / f"{stem}{source.suffix.lower()}"
                if source.resolve() != destination.resolve():
                    shutil.copy2(source, destination)
                self.cfg[key] = str(destination)
            except OSError as exc:
                self.append_log(f"[monitor] Не удалось сохранить {source.name}: {exc}")
                self.cfg[key] = ""

    def _add_stat(self, layout: QHBoxLayout, caption: str) -> tuple[QLabel, QLabel]:
        block = QVBoxLayout()
        block.setSpacing(2)
        cap = QLabel(caption)
        cap.setObjectName("caption")
        value = QLabel("—")
        value.setObjectName("value")
        value.setWordWrap(True)
        sub = QLabel("")
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        block.addWidget(cap)
        block.addWidget(value)
        block.addWidget(sub)
        wrapper = QWidget()
        wrapper.setLayout(block)
        layout.addWidget(wrapper, 1)
        return value, sub

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(make_icon(GRAY), self)
        self.tray.setToolTip(APP_TITLE)
        menu = QMenu()
        show_action = QAction("Показать", self)
        show_action.triggered.connect(self._show_window)
        quick_action = QAction("Быстрая проверка", self)
        quick_action.triggered.connect(lambda: self.quick_check())
        full_action = QAction("Полная проверка", self)
        full_action.triggered.connect(self.full_check)
        folder_action = QAction("Папка zapret", self)
        folder_action.triggered.connect(self._open_folder)
        monitor_action = QAction("Мини-монитор ресурсов", self)
        monitor_action.triggered.connect(self._open_mini_monitor)
        settings_action = QAction("Настройки", self)
        settings_action.triggered.connect(self._open_settings)
        shortcut_action = QAction("Создать ярлык на рабочем столе", self)
        shortcut_action.triggered.connect(self._create_shortcut)
        quit_action = QAction("Выход", self)
        quit_action.triggered.connect(self._quit)
        menu.addAction(show_action)
        menu.addAction(quick_action)
        menu.addAction(full_action)
        menu.addSeparator()
        menu.addAction(folder_action)
        menu.addAction(monitor_action)
        menu.addAction(settings_action)
        menu.addAction(shortcut_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _setup_timer(self) -> None:
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._background_check)
        self._restart_timer()

    def _restart_timer(self) -> None:
        hours = max(1, int(self.cfg.get("check_interval_hours", 6)))
        self.timer.start(hours * 3600 * 1000)

    # ----------------------------------------------------------- watcher
    def _setup_watcher(self) -> None:
        """Lightweight periodic service/winws probe, independent of tests."""
        self._watch_timer = QTimer(self)
        self._watch_timer.timeout.connect(self._watch_tick)
        self._restart_watcher()

    def _restart_watcher(self) -> None:
        if self._watch_timer is None:
            return
        self._watch_timer.stop()
        if self._quitting or not bool(self.cfg.get("watch_service", True)):
            return
        seconds = max(5, int(self.cfg.get("watch_service_seconds", 15)))
        self._watch_timer.start(seconds * 1000)

    def _watch_tick(self) -> None:
        if (
            self._quitting
            or self._watcher_busy
            or self._restart_pending
            or self.worker is not None
            or not self.root.is_dir()
        ):
            return
        self._watcher_busy = True
        epoch = getattr(self, "_watch_epoch", 0)
        threading.Thread(target=self._watch_probe, args=(epoch,), daemon=True).start()

    def _watch_probe(self, epoch: int) -> None:
        """Runs off the GUI thread: SCM query plus a process snapshot."""
        try:
            state = winutil.service_state()
            names = winutil.winws_exe_names()
            running = bool(names)
            exe_name = names[0] if names else ""
        except Exception:  # noqa: BLE001
            state, running, exe_name = "UNKNOWN", False, ""
        self.watcher_result.emit(state, running, epoch, exe_name)

    def _on_watch_result(self, state: str, running: bool, epoch=None, exe_name: str = "") -> None:
        self._watcher_busy = False
        if epoch is not None and epoch != getattr(self, "_watch_epoch", 0):
            return
        if self._quitting or self.worker is not None:
            return
        changed = (
            state != self.service_state
            or running != self.winws
            or exe_name != getattr(self, "winws_exe", "")
        )
        self.service_state = state
        self.winws = running
        self.winws_exe = exe_name
        self._update_strategy_actions()
        if state == "RUNNING":
            # Includes a service started outside the app: from now on its
            # unexpected stop is worth reporting/restarting.
            self._watch_expected_running = True
        if changed:
            self._apply_status_view()

        stopped = state == "STOPPED"
        if not (stopped and self._watch_expected_running):
            return
        if self.cfg.get("auto_restart_service", True):
            self._start_watch_restart()
            return
        self._watch_expected_running = False
        self.append_log("[monitor] Служба zapret остановилась неожиданно.")
        self._notify(
            "Служба zapret остановилась",
            "Обход DPI сейчас не работает. Запустите службу вручную "
            "или включите автоперезапуск в настройках.",
            True,
        )

    def _start_watch_restart(self) -> None:
        self._restart_pending = True
        self._update_strategy_actions()
        self.append_log(
            "[monitor] Служба zapret остановилась неожиданно — "
            "перезапускаю автоматически…"
        )
        self._notify(
            "Служба zapret остановилась",
            "Пробую перезапустить её автоматически…",
            True,
        )
        threading.Thread(target=self._restart_probe, daemon=True).start()

    def _restart_probe(self) -> None:
        ok = False
        detail = ""
        note = ""
        try:
            state = winutil.service_state()
            if state == "RUNNING":
                ok = True
            elif state == "STOPPED":
                # A crashed service can leave winws.exe running; it may block
                # the new instance, so clean it up before starting.
                if winutil.winws_running():
                    winutil.kill_winws()
                    time.sleep(1)
                note = self._repair_service_binary()
                ok = winutil.start_service()
                if not ok:
                    detail = "служба не перешла в состояние «работает»"
            else:
                detail = f"состояние службы: {state}"
        except Exception as exc:  # noqa: BLE001
            detail = str(exc)
        self.restart_result.emit(ok, detail, note)

    def _repair_service_binary(self) -> str:
        """Reinstall the service when it points at a binary the update removed.

        Upstream 2.x renamed ``bin\\winws.exe`` to ``bin\\winws2.exe``; a service
        created by an older build keeps the old path and can never start.
        Runs off the GUI thread, so it never touches widgets.
        """
        if getattr(self, "_repair_attempted", False) or not self.admin or not self.strategy:
            return ""
        if not winutil.service_needs_reinstall(self.root):
            return ""
        self._repair_attempted = True
        binary = winutil.service_binary()
        try:
            testrunner.install_strategy(self.root, self.strategy, None)
        except Exception as exc:  # noqa: BLE001
            return (
                f"Служба ссылается на отсутствующий {binary.name if binary else 'winws.exe'}; "
                f"переустановить её на {self.strategy} не удалось: {exc}"
            )
        return (
            f"Служба ссылалась на отсутствующий {binary.name if binary else 'winws.exe'} — "
            f"переустановил её на {self.strategy} с текущим бинарником."
        )

    def _on_restart_result(self, ok: bool, detail: str, note: str = "") -> None:
        self._restart_pending = False
        self._update_strategy_actions()
        if self._quitting:
            return
        if ok:
            self._watch_expected_running = True
            if note:
                self.append_log(f"[monitor] {note}")
            self.append_log("[monitor] Служба zapret перезапущена автоматически.")
            self._notify(
                APP_TITLE,
                "Служба zapret была остановлена и перезапущена автоматически.",
            )
        else:
            self._watch_expected_running = False
            if note:
                self.append_log(f"[WARN] {note}")
            self.append_log(
                f"[WARN] Автоматический перезапуск службы не удался: {detail}"
            )
            self._notify(
                "Не удалось запустить службу zapret",
                "Автоматический перезапуск не удался. Запустите службу вручную "
                "через service.bat.",
                True,
            )
        self.refresh_status()

    # ----------------------------------------------------------- scheduler
    def _setup_scheduler(self) -> None:
        self._scheduler_timer = QTimer(self)
        self._scheduler_timer.setInterval(60_000)
        self._scheduler_timer.timeout.connect(self._scheduler_tick)
        self._scheduler_timer.start()
        self._startup_grace_until = datetime.now() + timedelta(minutes=5)
        self._bootstrap_schedule()
        self._refresh_schedule_label()
        # Give the window, tray and the first update check time to settle.
        QTimer.singleShot(15_000, self._scheduler_tick)

    def _bootstrap_schedule(self) -> None:
        """Initialise schedule timestamps from saved config or existing results.

        Schedule state is stored as absolute times (not "last launch + N hours"),
        so it survives reboots and notices checks that were missed while the PC
        was turned off.
        """
        now = datetime.now()
        changed = False

        last_quick = parse_iso(self.cfg.get("last_quick_ok_iso", ""))
        if last_quick is None:
            latest = results.latest_result_file(
                self.root / "utils" / "test results"
            )
            if latest is not None:
                try:
                    last_quick = datetime.fromtimestamp(latest.stat().st_mtime)
                except OSError:
                    last_quick = None
            if last_quick is None:
                last_quick = now
            self.cfg["last_quick_ok_iso"] = iso_now(last_quick)
            changed = True

        last_full = parse_iso(self.cfg.get("last_full_ok_iso", ""))
        if last_full is None:
            for entry in reversed(config.load_history()):
                if entry.get("mode") not in ("full", "update"):
                    continue
                candidate = parse_iso(entry.get("ts", ""))
                if candidate is not None:
                    last_full = candidate
                    break
            if last_full is not None:
                self.cfg["last_full_ok_iso"] = iso_now(last_full)
                changed = True

        anchor = parse_iso(self.cfg.get("full_check_anchor_iso", ""))
        if anchor is None:
            hours, minutes = parse_hhmm(self.cfg.get("full_check_time", "04:00"))
            if last_full is not None:
                anchor = (last_full + self._full_period()).replace(
                    hour=hours, minute=minutes, second=0, microsecond=0
                )
            else:
                anchor = now.replace(
                    hour=hours, minute=minutes, second=0, microsecond=0
                )
                if anchor <= now:
                    anchor += timedelta(days=1)
            self.cfg["full_check_anchor_iso"] = iso_now(anchor)
            changed = True

        if changed:
            config.save_config(self.cfg)

    def _quick_period(self) -> timedelta:
        return timedelta(hours=max(1, int(self.cfg.get("quick_check_hours", 12))))

    def _full_period(self) -> timedelta:
        return timedelta(days=max(1, int(self.cfg.get("full_check_days", 7))))

    def _quick_due_at(self) -> datetime | None:
        last = parse_iso(self.cfg.get("last_quick_ok_iso", ""))
        return None if last is None else last + self._quick_period()

    def _full_due_at(self) -> datetime | None:
        return parse_iso(self.cfg.get("full_check_anchor_iso", ""))

    def _snoozed_until(self, kind: str) -> datetime | None:
        return parse_iso(self.cfg.get(f"snooze_{kind}_until_iso", ""))

    def _snooze(self, kind: str) -> None:
        until = datetime.now() + timedelta(hours=SNOOZE_HOURS)
        self.cfg[f"snooze_{kind}_until_iso"] = iso_now(until)
        config.save_config(self.cfg)
        self.append_log(
            f"[monitor] Плановая {self._kind_label(kind)} проверка отложена "
            f"до {until:%d.%m %H:%M}."
        )
        self._refresh_schedule_label()

    def _clear_snooze(self, kind: str | None = None) -> None:
        kinds = (kind,) if kind else ("quick", "full")
        for item in kinds:
            self.cfg[f"snooze_{item}_until_iso"] = ""

    @staticmethod
    def _kind_label(kind: str) -> str:
        return "полная" if kind == "full" else "быстрая"

    def _due_candidates(self, now: datetime) -> list[tuple[str, datetime]]:
        """Overdue checks, most important first (a full run covers a quick one)."""
        candidates: list[tuple[str, datetime]] = []
        full_due = self._full_due_at()
        if full_due is not None and now >= full_due:
            candidates.append(("full", full_due))
        quick_due = self._quick_due_at()
        if quick_due is not None and now >= quick_due and self.strategy:
            candidates.append(("quick", quick_due))
        return candidates

    def _next_due(self, now: datetime) -> tuple[str | None, datetime | None]:
        candidates = self._due_candidates(now)
        return candidates[0] if candidates else (None, None)

    def _scheduler_tick(self) -> None:
        self._refresh_schedule_label()
        if self._quitting or not self.cfg.get("schedule_enabled", True):
            return
        if self.worker is not None or self._scheduled_prompt_open:
            return
        if not self.root.is_dir() or not self.admin:
            return

        now = datetime.now()
        selected: tuple[str, datetime] | None = None
        for kind, due in self._due_candidates(now):
            snoozed = self._snoozed_until(kind)
            if snoozed is not None and now < snoozed:
                continue
            selected = (kind, due)
            break
        if selected is None:
            return
        kind, due = selected

        if now <= self._startup_grace_until and not self.cfg.get(
            "catch_up_missed", True
        ):
            self._skip_missed(kind, now)
            return

        if self.cfg.get("ask_before_scheduled", True):
            self._prompt_scheduled(kind, due, now)
        else:
            self._run_scheduled(kind, due)

    def _skip_missed(self, kind: str, now: datetime) -> None:
        if kind == "quick":
            self.cfg["last_quick_ok_iso"] = iso_now(now)
        else:
            self._advance_full_anchor(now)
        self.append_log(
            f"[monitor] Плановая {self._kind_label(kind)} проверка пропущена "
            "(догон отключён в настройках)."
        )
        self._clear_snooze(kind)
        config.save_config(self.cfg)
        self._refresh_schedule_label()

    def _advance_full_anchor(self, now: datetime) -> None:
        """Move the weekly slot forward, keeping its weekday and time.

        A manual full check that ran before the scheduled slot must not shift
        the calendar: the upcoming anchor is kept as is.
        """
        anchor = parse_iso(self.cfg.get("full_check_anchor_iso", ""))
        period = self._full_period()
        if anchor is None:
            hours, minutes = parse_hhmm(self.cfg.get("full_check_time", "04:00"))
            anchor = (now + period).replace(
                hour=hours, minute=minutes, second=0, microsecond=0
            )
        while anchor <= now:
            anchor += period
        self.cfg["full_check_anchor_iso"] = iso_now(anchor)

    def _mark_quick_done(self) -> None:
        now = datetime.now()
        self.cfg["last_quick_ok_iso"] = iso_now(now)
        self._clear_snooze("quick")
        config.save_config(self.cfg)
        self._refresh_schedule_label()

    def _mark_full_done(self) -> None:
        now = datetime.now()
        self.cfg["last_full_ok_iso"] = iso_now(now)
        # A full run covers the installed strategy as well.
        self.cfg["last_quick_ok_iso"] = iso_now(now)
        self._advance_full_anchor(now)
        self._clear_snooze()
        config.save_config(self.cfg)
        self._refresh_schedule_label()

    def _run_scheduled(self, kind: str, due: datetime) -> None:
        self._scheduled_kind = kind
        self.append_log(
            f"[monitor] Плановая {self._kind_label(kind)} проверка "
            f"(слот {due:%d.%m %H:%M})."
        )
        if kind == "full":
            self.full_check(confirm=False, auto=True)
        else:
            self.quick_check(confirm=False, auto=True)
        if self.worker is None:
            # The check refused to start (no strategy, service not installed…).
            self._scheduled_kind = None

    def _prompt_scheduled(self, kind: str, due: datetime, now: datetime) -> None:
        late = now - due
        missed = late >= timedelta(minutes=30)
        what = (
            "полная проверка всех стратегий"
            if kind == "full"
            else f"быстрая проверка стратегии «{self.strategy}»"
        )
        duration = (
            "несколько минут" if kind == "full" else "1–2 минуты"
        )
        if missed:
            reason = (
                f"Она была запланирована на {due:%d.%m %H:%M}, но, похоже, "
                "компьютер в это время был выключен."
            )
        else:
            reason = f"Подошло время плановой проверки ({due:%d.%m %H:%M})."
        text = (
            f"Плановая {what} не выполнена.\n\n"
            f"{reason}\n\n"
            f"Запустить сейчас? Обход DPI отключится на {duration}."
        )

        self._scheduled_prompt_open = True
        try:
            box = QMessageBox(self)
            box.setWindowTitle("Плановая проверка zapret")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(text)
            run_button = box.addButton(
                "Запустить сейчас", QMessageBox.ButtonRole.AcceptRole
            )
            later_button = box.addButton("Позже", QMessageBox.ButtonRole.RejectRole)
            later_button.setToolTip(f"Напомнить через {SNOOZE_HOURS} ч")
            box.setDefaultButton(later_button)
            box.exec()
            should_run = box.clickedButton() is run_button
        finally:
            self._scheduled_prompt_open = False

        if should_run:
            self._run_scheduled(kind, due)
        else:
            self._snooze(kind)

    def _refresh_schedule_label(self) -> None:
        if not hasattr(self, "lbl_schedule"):
            return
        if not self.cfg.get("schedule_enabled", True):
            self.lbl_schedule.setText(
                "Автоматические проверки по расписанию отключены "
                "(включаются в настройках)."
            )
            self.lbl_overview_schedule.setText(self.lbl_schedule.text())
            return

        now = datetime.now()

        def describe(due: datetime | None) -> str:
            if due is None:
                return "ещё не планировалась"
            if due <= now:
                return f"просрочена с {due:%d.%m %H:%M}"
            return f"{due:%d.%m %H:%M} ({human_delta(due - now)})"

        self.lbl_schedule.setText(
            f"Следующая быстрая проверка: {describe(self._quick_due_at())}  ·  "
            f"полная: {describe(self._full_due_at())}"
        )
        self.lbl_overview_schedule.setText(self.lbl_schedule.text())

    # ------------------------------------------------------------ helpers
    def append_log(self, text: str) -> None:
        for line in str(text).rstrip("\r\n").splitlines():
            self.log.appendPlainText(line)

    def _tab_changed(self, index: int) -> None:
        if index == 1:
            self._refresh_strategy_table()

    @staticmethod
    def _format_tested_at(value: datetime) -> str:
        if value.date() == datetime.now().date():
            return value.strftime("%H:%M")
        return value.strftime("%d.%m %H:%M")

    def _refresh_strategy_table(self) -> None:
        if not hasattr(self, "strat_table"):
            return
        names = strategies.strategy_names(self.root) if self.root.is_dir() else []
        snapshots = results.latest_snapshots(self.root / "utils" / "test results")

        by_key: dict[str, results.StrategySnapshot] = {}
        for candidate, snap in snapshots.items():
            by_key[strategies.normalize(candidate).lower()] = snap

        installed = strategies.normalize(self.strategy).lower()

        best_key = ""
        best_health = -1.0
        for key, snap in by_key.items():
            if snap.score.total >= 10 and snap.score.health > best_health:
                best_health = snap.score.health
                best_key = key

        update_dt: datetime | None = None
        raw_update = self.cfg.get("last_update_iso", "")
        if raw_update:
            try:
                update_dt = datetime.fromisoformat(raw_update)
            except ValueError:
                update_dt = None

        # Any change of service.bat (git checkout / ZIP copy) invalidates old
        # scores even when the update happened outside this app.
        reference_dt = update_dt
        try:
            bat_dt = datetime.fromtimestamp((self.root / "service.bat").stat().st_mtime)
            if reference_dt is None or bat_dt > reference_dt:
                reference_dt = bat_dt
        except OSError:
            pass

        previous_row = self.strat_table.currentRow()
        previous_name = ""
        if previous_row >= 0:
            previous_item = self.strat_table.item(previous_row, 0)
            previous_name = previous_item.text() if previous_item else ""

        self.strat_table.setSortingEnabled(False)
        self.strat_table.blockSignals(True)
        self.strat_table.setRowCount(len(names))
        for row, name in enumerate(names):
            key = name.lower()
            snap = by_key.get(key)
            statuses: list[str] = []
            if key == installed:
                statuses.append("Текущая")
            if key == best_key and best_health > 0:
                statuses.append("Лучшая")
            if snap and reference_dt and snap.tested_at < reference_dt:
                statuses.append("Устарело")

            if snap and snap.score.total:
                percent = 100 * snap.score.health
                values = [
                    name,
                    f"{percent:.0f}% · {snap.score.ok}/{snap.score.total}",
                    self._format_tested_at(snap.tested_at),
                    " · ".join(statuses),
                ]
            else:
                values = [name, "Не проверена", "—", " · ".join(statuses)]

            for column, value in enumerate(values):
                item = SortableItem(value) if column in (1, 2) else QTableWidgetItem(value)
                if column == 1:
                    item.setData(Qt.ItemDataRole.UserRole, snap.score.health if snap and snap.score.total else -1)
                    item.setData(Qt.ItemDataRole.UserRole + 1, "Устарело" in statuses)
                if column == 2:
                    item.setData(Qt.ItemDataRole.UserRole, snap.tested_at.timestamp() if snap else -1)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 0 and key == installed:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, key == installed)
                    item.setToolTip(
                        strategies.describe_strategy(self.root / f"{name}.bat")
                    )
                if column == 3:
                    item.setData(Qt.ItemDataRole.UserRole, statuses)
                    item.setToolTip(" · ".join(statuses))
                if column in (1, 2) and snap and snap.score.total:
                    item.setToolTip(
                        f"{snap.score.ok}/{snap.score.total} "
                        f"({100 * snap.score.health:.0f}%) · "
                        f"{snap.tested_at.strftime('%d.%m.%Y %H:%M')}\n"
                        f"Файл: {snap.source.name}"
                    )
                self.strat_table.setItem(row, column, item)

        self.strat_table.setSortingEnabled(True)
        self.strat_table.blockSignals(False)
        target = previous_name.lower() if previous_name.lower() in {name.lower() for name in names} else installed
        for row in range(self.strat_table.rowCount()):
            if self.strat_table.item(row, 0).text().lower() == target:
                self.strat_table.selectRow(row)
                break

        if snapshots:
            newest = max(snapshots.values(), key=lambda item: item.tested_at)
            stale_note = ""
            if reference_dt and newest.tested_at < reference_dt:
                stale_note = " · данные старше текущей версии файлов zapret"
            self.lbl_strategy_source.setText(
                f"Последние данные: {newest.tested_at.strftime('%d.%m.%Y %H:%M')}"
                f"{stale_note}"
            )
        else:
            self.lbl_strategy_source.setText(
                "Данные: результатов пока нет. Нажмите «Проверить все» "
                "или выберите стратегию и нажмите «Проверить выбранную»."
            )
        self._apply_strategy_filters()

    def _update_strategy_help(self) -> None:
        if not hasattr(self, "lbl_strategy_help"):
            return
        self._update_strategy_actions()
        items = self.strat_table.selectedItems()
        name = items[0].text() if items and items[0].column() == 0 else ""
        if not name:
            self.lbl_strategy_help.setText(
                "Выберите стратегию — покажу, что она делает."
            )
            return
        self.lbl_strategy_help.setText(
            strategies.describe_strategy(self.root / f"{name}.bat")
        )

    def _selected_strategy_name(self) -> str:
        row = self.strat_table.currentRow()
        if row < 0:
            QMessageBox.information(
                self,
                "Стратегия не выбрана",
                "Выберите стратегию в таблице.",
            )
            return ""
        item = self.strat_table.item(row, 0)
        return item.text() if item else ""

    def test_selected_strategy(self) -> None:
        name = self._selected_strategy_name()
        if name:
            self.quick_check(name)

    def switch_selected_strategy(self) -> None:
        name = self._selected_strategy_name()
        if not name:
            return
        if not self._require_admin():
            return
        if strategies.normalize(name).lower() == strategies.normalize(
            self.strategy
        ).lower():
            QMessageBox.information(
                self,
                "Уже установлена",
                f"Стратегия {name} уже установлена.",
            )
            return

        detail = ""
        snap = results.latest_snapshots(
            self.root / "utils" / "test results"
        ).get(name)
        if snap and snap.score.total:
            detail = (
                f"\nПоследний результат: {snap.score.ok}/{snap.score.total} "
                f"({100 * snap.score.health:.0f}%), "
                f"проверено {snap.tested_at.strftime('%d.%m.%Y %H:%M')}."
            )
        answer = QMessageBox.question(
            self,
            "Сменить стратегию?",
            f"Сделать стратегию «{name}» текущей?\n\n"
            f"Сейчас установлена: {self.strategy or '—'}.{detail}\n\n"
            "Служба zapret будет остановлена и переустановлена с выбранной "
            "стратегией (несколько секунд).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.install_strategy(name)

    def _require_admin(self) -> bool:
        if self.admin:
            return True
        QMessageBox.warning(
            self,
            "Нужны права администратора",
            "Для остановки службы, тестов и обновления нужны права администратора.\n"
            "Перезапустите приложение от имени администратора.",
        )
        return False

    def _set_test_progress(self, done: int, total: int) -> None:
        """Switch the bar from marquee to a filled percentage during a check."""
        if total <= 0:
            return
        percent = max(0, min(100, int(done * 100 / total)))
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.setFormat(f"{percent}%  ·  {done} из {total}")
        self.progress.setValue(percent)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.operation.setVisible(busy)
        self.progress.setVisible(busy)
        if busy:
            # Non-check tasks keep the indeterminate animation until the test
            # runner reports the first strategy.
            self.progress.setRange(0, 0)
            self.progress.setTextVisible(False)
        else:
            self.progress.setRange(0, 0)
            self.progress.setValue(0)
            self.progress.setTextVisible(False)
        self.btn_cancel.setVisible(busy and self._cancellable)
        self.btn_cancel.setEnabled(True)
        self.btn_check.setEnabled(not busy)
        self.btn_settings.setEnabled(not busy)
        self.btn_quick.setEnabled(not busy and self.admin)
        self.btn_full.setEnabled(not busy and self.admin)
        self.btn_strat_test_all.setEnabled(not busy and self.admin)
        self._update_strategy_actions()
        self.btn_strat_reload.setEnabled(not busy)
        self.btn_folder.setEnabled(not busy)
        self.btn_backup.setEnabled(not busy and self.admin)
        self.btn_restore.setEnabled(not busy and self.admin)
        self.btn_list_changes.setEnabled(not busy and self.admin)
        if busy:
            self.statusBar().showMessage("Выполняется операция…")
        else:
            self.statusBar().showMessage("Готово")

    def _start_task(self, title: str, func, on_ok, cancellable: bool = False) -> None:
        if self.worker is not None:
            return
        self._cancellable = cancellable
        self._pending_ok = on_ok
        self._set_busy(True)
        self.lbl_operation.setText(
            f"{title}\nОбход DPI может быть временно приостановлен."
            if cancellable else title
        )
        self.append_log(f"──── {title} ────")
        worker = Worker(func, self)
        worker.log.connect(self.append_log)
        worker.ok.connect(self._task_ok)
        worker.fail.connect(self._task_fail)
        self.worker = worker
        worker.start()

    def _task_ok(self, result) -> None:
        callback = self._pending_ok
        self._pending_ok = None
        self._cleanup_worker()
        if callback is not None:
            callback(result)

    def _task_fail(self, message: str) -> None:
        self._pending_ok = None
        kind = self._scheduled_kind
        self._scheduled_kind = None
        was_cancelled = self.worker is not None and self.worker.cancel.is_set()
        self._cleanup_worker()
        if was_cancelled:
            return
        if kind is not None:
            self.append_log(f"[ERROR] Плановая проверка не удалась: {message}")
            self._notify(
                "Zapret: плановая проверка не удалась",
                message.splitlines()[0] if message else "неизвестная ошибка",
                True,
            )
            self._snooze(kind)
            return
        QMessageBox.critical(self, "Ошибка", message)

    def _cleanup_worker(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None
        self._cancellable = False
        if getattr(self, "_recovery_active", False):
            self._recovery_active = False
            self.cfg = config.load_config()
            self.root = Path(self.cfg["zapret_dir"])
            self.lbl_path.setText(str(self.root))
            self._apply_appearance()
            self._restart_timer()
            self._restart_watcher()
            self._refresh_schedule_label()
        self._set_busy(False)
        self.refresh_status()
        self._refresh_strategy_table()

    def _cancel_task(self) -> None:
        if self.worker is not None:
            self.append_log("[monitor] Запрошена отмена…")
            self.worker.cancel.set()
            self.btn_cancel.setEnabled(False)

    def _open_folder(self) -> None:
        try:
            winutil.open_folder(self.root)
        except OSError as exc:
            QMessageBox.warning(self, "Ошибка", str(exc))

    def _open_mini_monitor(self) -> None:
        dialog = self._mini_monitor
        if dialog is not None:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return
        dialog = MiniMonitorDialog(self)
        self._mini_monitor = dialog
        dialog.destroyed.connect(self._mini_monitor_closed)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _mini_monitor_closed(self, *_args) -> None:
        self._mini_monitor = None

    def _create_shortcut(self) -> None:
        try:
            target = winutil.create_desktop_shortcut(self._shortcut_icon_path())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, "Ярлык", f"Не удалось создать ярлык на рабочем столе:\n{exc}"
            )
            return
        self.append_log(f"[monitor] Ярлык на рабочем столе: {target}")
        self._notify(APP_TITLE, "Ярлык на рабочем столе создан или обновлён.")

    def _open_settings(self) -> None:
        if self.worker is not None:
            self.notice.show_message("Дождитесь завершения", "Настройки доступны после окончания текущей операции.")
            self._show_window()
            return
        self.cfg["ui_state"] = ui_state.capture(self)
        actual_autostart = winutil.start_with_windows_enabled()
        if actual_autostart != bool(self.cfg.get("start_with_windows", False)):
            self.cfg["start_with_windows"] = actual_autostart
            config.save_config(self.cfg)
        dialog = SettingsDialog(self.cfg, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        old_days = self.cfg.get("full_check_days", 7)
        old_time = self.cfg.get("full_check_time", "04:00")
        old_enabled = bool(self.cfg.get("schedule_enabled", True))
        old_autostart = bool(self.cfg.get("start_with_windows", False))
        self.cfg = dialog.result_settings()
        self._import_custom_assets()
        if (
            self.cfg.get("full_check_days", 7) != old_days
            or self.cfg.get("full_check_time", "04:00") != old_time
            or (not old_enabled and self.cfg.get("schedule_enabled", True))
        ):
            # Recalculate the weekly slot from the new settings instead of
            # keeping a possibly long-overdue anchor.
            self.cfg["full_check_anchor_iso"] = ""
        config.save_config(self.cfg)
        self.root = Path(self.cfg["zapret_dir"])
        self.lbl_path.setText(str(self.root))
        self._restart_timer()
        self._bootstrap_schedule()
        self._refresh_schedule_label()
        self.apply_autostart_setting(old_autostart)
        self._apply_appearance()
        self.refresh_status()
        self._restart_watcher()
        self._refresh_strategy_table()
        self.notice.show_message("Настройки", "Изменения сохранены.")

    def apply_autostart_setting(self, previous: bool) -> None:
        enabled = bool(self.cfg.get("start_with_windows", False))
        if enabled == previous:
            return
        try:
            winutil.set_start_with_windows(enabled)
        except Exception as exc:  # noqa: BLE001
            self.cfg["start_with_windows"] = previous
            config.save_config(self.cfg)
            QMessageBox.warning(
                self,
                "Автозапуск",
                f"Не удалось изменить автозапуск при входе в Windows:\n{exc}",
            )
            return
        state = "включён" if enabled else "выключен"
        self.append_log(f"[monitor] Автозапуск при входе в Windows {state}.")
        self._notify(APP_TITLE, f"Автозапуск при входе в Windows {state}.")

    def _show_window(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._show_window()

    def _shutdown_worker(self) -> None:
        if self.worker is not None:
            self.worker.cancel.set()
            self.worker.wait(6000)

    def _quit(self) -> None:
        if getattr(self, "_recovery_active", False):
            QMessageBox.warning(self, "Дождитесь завершения", "Идёт обновление или восстановление. Дождитесь результата, чтобы не повредить файлы.")
            return
        self._quitting = True
        if hasattr(self, "_scheduler_timer"):
            self._scheduler_timer.stop()
        if self._watch_timer is not None:
            self._watch_timer.stop()
        if self._mini_monitor is not None:
            self._mini_monitor.close()
        self._shutdown_worker()
        self._stop_gif()
        self.tray.hide()
        QApplication.quit()

    def _notify(self, title: str, message: str, warning: bool = False) -> None:
        if self.tray.isVisible():
            icon = (
                QSystemTrayIcon.MessageIcon.Warning
                if warning
                else QSystemTrayIcon.MessageIcon.Information
            )
            self.tray.showMessage(title, message, icon, 8000)

    # ------------------------------------------------------------- status
    def refresh_status(self, fetch_service: bool = True) -> None:
        if not self.root.is_dir():
            self._update_guidance()
            self.lbl_version.setText("папка не найдена")
            self.lbl_version_sub.setText(str(self.root))
            set_tone(self.lbl_version_sub, "error")
            self.lbl_service.setText("● Укажите папку zapret")
            set_tone(self.lbl_service, "warning")
            self.lbl_service_sub.setText("Откройте настройки и выберите каталог с service.bat.")
            self.lbl_strategy.setText("не определена")
            self.lbl_strategy_sub.clear()
            self._update_result_summary(None)
            self.tray.setIcon(make_icon(RED))
            return

        try:
            self.local_version = versions.local_version(self.root)
        except versions.VersionError:
            self.local_version = "?"

        self.strategy = winutil.installed_strategy() or ""
        if fetch_service:
            self.service_state = winutil.service_state()
        names = winutil.winws_exe_names()
        self.winws = bool(names)
        self.winws_exe = names[0] if names else ""
        # A deliberate refresh (startup, settings, end of a check) defines the
        # expected state: the watcher must not auto-restart a service the user
        # intentionally left stopped.
        self._watch_expected_running = self.service_state == "RUNNING"
        self._apply_status_view()

    def _apply_status_view(self) -> None:
        self._update_strategy_actions()
        self._update_guidance()
        installed_tag = str(self.cfg.get("installed_release_tag") or "").strip()
        installed_label = self.local_version
        if installed_tag and versions.version_key(installed_tag) != versions.version_key(
            self.local_version
        ):
            # Pre-releases do not bump LOCAL_VERSION: show the real release tag.
            installed_label = f"{self.local_version} · {installed_tag}"
        if self.update_info and self.update_info.available:
            self.lbl_version.setText(
                f"{self.update_info.local} → {self.update_info.remote_label}"
            )
            self.lbl_version_sub.setText(
                "доступно обновление"
                + (" (pre-release)" if self.update_info.remote_is_prerelease else "")
            )
            set_tone(self.lbl_version_sub, "warning")
        else:
            self.lbl_version.setText(installed_label)
            if self.local_version == "?":
                self.lbl_version_sub.setText("service.bat не найден")
                set_tone(self.lbl_version_sub, "error")
            else:
                self.lbl_version_sub.setText("установленная версия · обновления ещё не проверены")
                if self.update_info:
                    self.lbl_version_sub.setText("актуальная версия")
                set_tone(self.lbl_version_sub, "muted")

        self.lbl_strategy.setText(self.strategy or "не определена")
        last = self._last_entry(self.strategy)
        if last and last.get("total"):
            percent = 100.0 * float(last.get("health", 0))
            self.lbl_strategy_sub.setText(
                f"последний тест: {last.get('ok')}/{last.get('total')} ({percent:.0f}%)"
            )
        else:
            self.lbl_strategy_sub.setText("тестов ещё не было")
        set_tone(self.lbl_strategy_sub, "muted")
        self._update_result_summary(last)

        state_label = winutil.SERVICE_LABELS.get(self.service_state, self.service_state)
        self.lbl_service.setText(f"● Служба {state_label}")
        missing_binary = winutil.service_binary_missing()
        if self.winws:
            self.lbl_service_sub.setText(
                f"{getattr(self, 'winws_exe', '') or winutil.WINWS_EXE_NAMES[0]}: работает"
            )
        elif missing_binary:
            binary = winutil.service_binary()
            self.lbl_service_sub.setText(
                f"{binary.name if binary else 'winws.exe'}: файл отсутствует — "
                "служба не запустится. Переустановите стратегию на вкладке «Стратегии»."
            )
        else:
            self.lbl_service_sub.setText(
                f"{winutil.WINWS_EXE_NAMES[0]} / {winutil.WINWS_EXE_NAMES[1]}: не найден"
            )
        if self.service_state == "RUNNING":
            set_tone(self.lbl_service, "success")
            tray_color = GREEN
        elif self.service_state in ("ABSENT", "UNKNOWN"):
            set_tone(self.lbl_service, "error")
            tray_color = RED
        else:
            set_tone(self.lbl_service, "warning")
            tray_color = AMBER
        if missing_binary and not self.winws:
            set_tone(self.lbl_service_sub, "error")
            tray_color = RED
        if self.update_info and self.update_info.available:
            tray_color = AMBER

        self._last_status_color = tray_color
        self.tray.setIcon(make_icon(tray_color))
        self.tray.setToolTip(
            f"{APP_TITLE}\nВерсия: {installed_label}\n"
            f"Стратегия: {self.strategy or '—'}\nСлужба: {state_label}"
        )

    def _update_result_summary(self, entry) -> None:
        """Keep historical test results distinct from the live service state."""
        if not entry or not entry.get("total"):
            self.lbl_last_result.setText("Нет результатов")
            self.lbl_last_result_sub.setText(
                "Запустите быструю проверку текущей стратегии."
            )
            self.result_bar.hide()
            return
        health = float(entry.get("health", 0))
        percent = max(0, min(100, round(health * 100)))
        self.lbl_last_result.setText(
            f"{percent}% · {entry.get('ok', 0)} из {entry['total']} целей доступны"
        )
        self.result_bar.show()
        self.result_bar.setValue(percent)
        outdated = bool(
            self.local_version not in ("—", "?")
            and entry.get("version") != self.local_version
        )
        tested = parse_iso(entry.get("ts", ""))
        try:
            files_changed = datetime.fromtimestamp((self.root / "service.bat").stat().st_mtime)
            outdated = outdated or bool(tested and tested < files_changed)
        except OSError:
            pass
        set_tone(self.result_bar, "muted" if outdated else
                 "success" if health >= .85 else "warning" if health >= .65 else "error")
        note = " · Данные устарели, повторите проверку." if outdated else ""
        self.lbl_last_result_sub.setText(
            f"{fmt_date(entry.get('ts', ''))}{note}\n"
            "Результат последнего теста, не проверка доступности в реальном времени."
        )

    def _last_entry(self, strategy_name: str):
        if not strategy_name:
            return None
        for entry in reversed(config.load_history()):
            if strategies.normalize(entry.get("strategy")) == strategies.normalize(
                strategy_name
            ):
                return entry
        return None

    # ------------------------------------------------------------- actions
    def review_list_changes(self) -> None:
        if self.worker is not None or not self._require_admin():
            return
        try:
            state = listmerge.load(self.root)
            count = sum("pending" in entry for entry in state["files"].values())
            if not count:
                self.notice.show_message("Списки", "Нет файлов, требующих решения. При обновлении обычные списки объединяются; hosts и IPSet заменяются новой версией.")
                return
            dialog = ListChangesDialog(self.root, state, self)
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Изменения списков", str(exc))
            return
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        rel, use_incoming = dialog.choice.currentText(), dialog.use_incoming
        dialog.deleteLater()
        if not accepted:
            return
        self._save_ui_state()
        strategy = self.strategy

        def work(log, cancel):
            backup = recovery.create(self.root, strategy=strategy,
                                     was_running=winutil.service_state() == "RUNNING", kind="manual")
            listmerge.resolve(self.root, rel, use_incoming)
            return backup

        self._start_task("Сохранение решения по списку", work,
                         lambda backup: self.notice.show_message(
                             "Решение сохранено",
                             f"{rel}: {'принята версия обновления' if use_incoming else 'оставлена ваша версия'}.\n"
                             f"Копия: {backup}\n"
                             "Для применения изменённых списков выберите текущую стратегию и нажмите «Сделать текущей». "
                             "Остальные спорные файлы — в «Изменения списков…».", duration=0),
                         cancellable=False)

    def _open_usage(self) -> None:
        dialog = UsageDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _update_guidance(self) -> None:
        if not (self.root / "service.bat").is_file():
            message = "Начните здесь: откройте настройки (шестерёнка) и выберите папку zapret с файлом service.bat."
        elif not self.admin:
            message = "Для управления zapret перезапустите приложение от имени администратора. Сейчас доступен просмотр состояния."
        elif not self.strategy:
            message = "Первый запуск: нажмите «Полная проверка», затем на вкладке «Стратегии» выберите вариант и нажмите «Сделать текущей»."
        elif self.service_state != "RUNNING" and winutil.service_binary_missing():
            binary = winutil.service_binary()
            message = (
                f"Служба не запустится: её файл {binary.name if binary else 'winws.exe'} отсутствует "
                "(в zapret 2.x бинарник называется winws2.exe). "
                "Переустановите службу: «Стратегии» → выберите вариант → «Сделать текущей»."
            )
        elif self.service_state != "RUNNING":
            message = "Обход остановлен. Чтобы включить: «Стратегии» → выберите вариант → «Сделать текущей»."
        else:
            message = "Zapret запущен. Чтобы проверить доступность сайтов — «Быстрая проверка». Если есть проблемы — «Полная проверка» сравнит стратегии."
        self.lbl_next_step.setText(message + " Инструкция: «Ещё… → Как пользоваться…».")

    def _show_operation_phase(self, text: str) -> None:
        self.lbl_operation.setText(text + "\nНе закрывайте приложение до завершения.")
        self.progress.setRange(0, 0)
        self.append_log(f"[monitor] {text}")

    def _open_backups_folder(self) -> None:
        try:
            config.ensure_dirs()
            winutil.open_folder(config.BACKUP_DIR)
        except OSError as exc:
            QMessageBox.warning(self, "Папка резервных копий", str(exc))

    def create_recovery_point(self) -> None:
        if self.worker is not None or getattr(self, "_restart_pending", False) or not self._require_admin():
            return
        if not (self.root / "service.bat").is_file():
            QMessageBox.warning(self, "Выберите папку zapret", "Откройте настройки и выберите папку с service.bat.")
            return
        self._save_ui_state()
        strategy = self.strategy

        def work(log, cancel):
            return recovery.create(self.root, strategy=strategy,
                                   was_running=winutil.service_state() == "RUNNING", kind="manual", capture_hosts=True)

        self._start_task("Сохранение резервной копии (служба продолжает работать)", work,
                         lambda path: self.notice.show_message(
                             "Резервная копия сохранена",
                             f"Файлы zapret, настройки и списки сохранены.\n{path}\n"
                             "Для возврата нажмите «Восстановить версию…».", duration=0),
                         cancellable=False)

    def restore_recovery_point(self) -> None:
        if self.worker is not None or getattr(self, "_restart_pending", False) or not self._require_admin():
            return
        points = recovery.available(self.root)
        if not points:
            self.notice.show_message("Резервных копий пока нет",
                                     "Нажмите «Сохранить копию». Перед обновлением она создаётся автоматически. "
                                     "Здесь показываются только копии для выбранной папки zapret.")
            return
        dialog = RecoveryDialog(points, self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        backup = dialog.selected_backup()
        dialog.deleteLater()
        if not accepted:
            return
        self._save_ui_state()
        self._watch_epoch = getattr(self, "_watch_epoch", 0) + 1
        self._recovery_active = True
        strategy = self.strategy

        def work(log, cancel):
            return safeupdate.manual_restore(backup, self.root, strategy=strategy,
                                             log=log, phase=self.operation_phase.emit)

        self._start_task("Восстановление сохранённой версии", work, self._recovery_finished,
                         cancellable=False)

    def _recovery_finished(self, data) -> None:
        self.update_info = None
        if self.cfg.get("installed_release_tag"):
            # The restored snapshot may be an older release; the recorded tag
            # no longer describes the files on disk.
            self.cfg["installed_release_tag"] = ""
            config.save_config(self.cfg)
        self.refresh_status()
        self._refresh_strategy_table()
        self._restart_watcher()
        self._restart_timer()
        self._refresh_schedule_label()
        self.notice.show_message(
            "Версия восстановлена",
            f"Вернулись файлы, настройки и списки из {data['backup'].name}.\n"
            f"Страховочная копия: {data['safety']}\n"
            "Рекомендуем «Быструю проверку». Блок hosts восстановлен, если он входил в копию; "
            "для старых копий записи hosts можно применить через «Настройки → Обслуживание → Hosts».", duration=0,
        )

    def check_updates(self, silent: bool = False) -> None:
        if self.worker is not None:
            return
        if not self.root.is_dir():
            self._update_guidance()
            if not silent:
                QMessageBox.warning(self, "Ошибка", f"Папка не найдена: {self.root}")
            return

        def work(log, cancel):
            log(f"[monitor] Проверяю версию в {self.root}…")
            return versions.check_for_update(
                self.root,
                installed_tag=str(self.cfg.get("installed_release_tag") or ""),
            )

        self._start_task(
            "Проверка обновлений",
            work,
            lambda info: self._update_checked(info, silent),
            cancellable=False,
        )

    def _update_checked(self, info: versions.UpdateInfo, silent: bool) -> None:
        self.update_info = info
        self.refresh_status(fetch_service=False)

        if not info.available:
            self.append_log(f"[monitor] Установлена последняя версия: {info.local}")
            if not silent:
                self.notice.show_message(
                    "Обновлений нет",
                    f"Установлена последняя версия zapret: {info.local}.",
                )
            self._remember_release_tag(info)
            return

        self.append_log(
            f"[monitor] Доступно обновление: {info.local} → {info.remote_label}"
        )
        if info.remote != self.cfg.get("notified_version"):
            self.cfg["notified_version"] = info.remote
            config.save_config(self.cfg)
            self._notify(
                "Доступно обновление zapret",
                f"{info.local} → {info.remote_label}. "
                "Нажмите «Проверить обновления», чтобы установить.",
            )
        if silent:
            return

        if not self.admin:
            QMessageBox.warning(
                self,
                "Нужны права администратора",
                f"Доступна версия {info.remote_label}, но для обновления нужны права администратора.",
            )
            return

        if not self.cfg.get("auto_update", True):
            self.notice.show_message(
                "Доступно обновление",
                f"Вышла версия {info.remote_label} (установлена {info.local}).\n"
                "Автоматическое обновление отключено в настройках.",
            )
            return

        answer = QMessageBox.question(
            self,
            "Обновить zapret?",
            f"Вышла версия {info.remote_label} (установлена {info.local}).\n"
            + (
                "Это предварительная сборка (pre-release): она может содержать ошибки.\n\n"
                if info.remote_is_prerelease
                else "\n"
            )
            + "1. Сохраним проверенную резервную копию файлов, настроек и списков.\n"
            "2. Установим новую версию. Обычные списки объединим с вашими правками; "
            "hosts и IPSet заменим версиями из обновления (включая режим IPSet). "
            + ("Также загрузим свежие hosts и IPSet, обновим блок zapret в системном hosts.\n"
               if self.cfg.get("refresh_network_lists", True) else "Блок системного hosts не меняется.\n")
            + (
                "3. Проверим все стратегии (несколько минут).\n"
                if self.cfg.get("full_check_after_update", True)
                else "3. Проверим текущую стратегию.\n"
            )
            + "4. Вернём службу в прежнее состояние.\n\n"
            "При ошибке проверки или запуска автоматически вернём прежнюю версию. "
            "Во время операции обход DPI будет временно выключен. "
            "Не закрывайте приложение до завершения.\n\n"
            + ("После успешных проверок (≥85%, служба работает, нет конфликтов) копия этого обновления будет удалена.\n\n"
               if self.cfg.get("cleanup_update_backup", True) else "Копия останется доступна для ручного отката.\n\n")
            + "Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.start_update(info)

    def _remember_release_tag(self, info: versions.UpdateInfo) -> None:
        """Store the GitHub tag that matches the installed files.

        Upstream pre-releases do not bump ``LOCAL_VERSION`` in service.bat, so
        the tag is the only reliable way to know that e.g. ``2.0.0-rc2`` is
        already installed.
        """
        release = info.release
        if release is None or not release.tag:
            return
        if versions.version_key(release.tag) != versions.version_key(info.local):
            return
        if self.cfg.get("installed_release_tag") == release.tag:
            return
        self.cfg["installed_release_tag"] = release.tag
        config.save_config(self.cfg)

    def start_update(self, info: versions.UpdateInfo) -> None:
        if self.worker is not None or getattr(self, "_restart_pending", False) or not self._require_admin():
            return
        old_strategy = self.strategy
        # Remembered so a failed update can restore the tag it replaced.
        self._tag_before_update = str(self.cfg.get("installed_release_tag") or "")
        full_check = bool(self.cfg.get("full_check_after_update", True))
        self._save_ui_state()
        self._watch_epoch = getattr(self, "_watch_epoch", 0) + 1
        self._recovery_active = True

        def work(log, cancel):
            data = safeupdate.update(
                self.root, info.remote, strategy=old_strategy, full_check=full_check,
                run_tests=self._run_tests, log=log, cancel=cancel,
                phase=self.operation_phase.emit,
                refresh_network_lists=bool(self.cfg.get("refresh_network_lists", True)),
                cleanup_backup=bool(self.cfg.get("cleanup_update_backup", True)),
            )
            data["info"] = info
            return data

        self._start_task(
            "Безопасное обновление zapret",
            work,
            self._update_finished,
            cancellable=False,
        )

    def _update_finished(self, data: dict) -> None:
        if data.get("rolled_back"):
            self.update_info = None
            previous_tag = getattr(self, "_tag_before_update", "")
            if self.cfg.get("installed_release_tag") != previous_tag:
                # Files went back to the previous version, so the recorded
                # release tag no longer describes them; otherwise the update
                # would never be offered again.
                self.cfg["installed_release_tag"] = previous_tag
                config.save_config(self.cfg)
            self._repair_attempted = False
            self.refresh_status()
            QMessageBox.warning(
                self, "Обновление не установлено",
                ("Файлы не изменены.\n" if data.get("unchanged") else
                 "Прежняя версия, настройки, списки и состояние службы восстановлены.\n")
                + f"\nПричина: {data['error']}\n\nКопия: {data['backup']}\n"
                "Подробности — на вкладке «История и журнал».",
            )
            return
        info = data["info"]
        run = data.get("run")
        result = run.result if run is not None else None
        full_check = bool(data.get("full_check", run is not None))
        old_strategy = data["old_strategy"]
        old_exists = data["old_exists"]

        self.update_info = versions.UpdateInfo(
            local=self.local_version,
            remote=info.remote,
            available=False,
            release=info.release,
        )
        self.cfg["notified_version"] = ""
        self.cfg["last_update_iso"] = datetime.now().isoformat(timespec="seconds")
        release_tag = (info.release.tag if info.release is not None else "") or info.remote
        if release_tag:
            self.cfg["installed_release_tag"] = release_tag
        self._repair_attempted = False
        config.save_config(self.cfg)
        self.refresh_status()
        self._record(result, "update", old_strategy)
        if (
            full_check
            and result is not None
            and any(score.total > 0 for score in result.scores.values())
        ):
            self._mark_full_done()
        best = result.best if result else ""

        lines = [
            f"Версия: {info.local} → {info.remote_label}",
            f"Способ: {'git' if data['outcome'].mode == 'git' else 'ZIP'}",
            "Проверка доступности выполнена. Прежнее состояние службы возвращено.",
        ]
        if data.get("backup_deleted"):
            lines.append("Копия этого обновления удалена после успешных проверок. Ручные копии сохранены.")
        else:
            lines.extend([f"Резервная копия: {data['outcome'].backup}", "Для возврата: «Обзор → Восстановить версию…»."])
            if data.get("backup_kept_reason"):
                lines.append(data["backup_kept_reason"])
        if data.get("network_lists_refreshed"):
            lines.append(
                "Hosts и IPSet загружены из источников service.bat; блок zapret "
                "в системном hosts обновлён и проверен."
            )
        else:
            lines.append(
                "Системный hosts не менялся: опция «При обновлении zapret "
                "обновлять hosts и IPSet» выключена."
            )
            if data.get("hosts_state") == "missing":
                lines.append(
                    "Блока zapret в hosts нет. Откройте «Настройки → Обслуживание "
                    "→ Hosts» и нажмите «Проверить обновление»."
                )
        conflicts = data["outcome"].list_conflicts
        lines.append(
            "Обычные списки объединены с вашими правками; файлы hosts и IPSet "
            "в папке zapret заменены версией из обновления."
        )
        if conflicts:
            lines.append(f"Требуют решения: {len(conflicts)} списков. Ваша версия сохранена. Откройте «Обзор → Изменения списков…».")
        if not full_check:
            lines.append(
                "Проверена текущая стратегия. Для сравнения остальных нажмите «Полная проверка»."
            )
        if result:
            score = result.score_for(old_strategy) if old_exists else None
            if score and score.total:
                lines.append(
                    f"Текущая стратегия {old_strategy}: "
                    f"{score.ok}/{score.total} ({100 * score.health:.0f}%)"
                )
            if best:
                lines.append(f"Лучшая стратегия: {best}")
        self.notice.show_message("Обновление завершено", "\n".join(lines), duration=0)

        if not old_exists:
            if best:
                if not self._maybe_switch(best, force_ask=True):
                    QMessageBox.warning(
                        self,
                        "Служба остановлена",
                        f"Стратегия {old_strategy} больше не существует, и она не была заменена.\n"
                        "Обход DPI сейчас выключен. Установи стратегию через service.bat.",
                    )
            else:
                hint = (
                    "Запусти полную проверку в приложении (кнопка «Проверить все»), "
                    "чтобы выбрать новую лучшую стратегию."
                    if not full_check
                    else "Открой service.bat и установи стратегию вручную."
                )
                QMessageBox.warning(
                    self,
                    "Нужно выбрать стратегию",
                    f"Стратегия {old_strategy} больше не существует, а тест не определил лучшую.\n"
                    + hint,
                )
        elif data.get("was_running", True):
            self._maybe_switch(best)

    def _start_service_logged(self, log) -> bool:
        if winutil.start_service():
            log("[monitor] Служба zapret запущена.")
            return True
        log(
            "[ERROR] Не удалось запустить службу zapret. "
            "Запусти service.bat → 1 (Install Service) вручную."
        )
        return False

    def _run_tests(
        self,
        log,
        cancel,
        mode: str,
        configs=None,
        show_progress: bool = False,
        target_progress: bool = False,
    ):
        """DPI checks first, standard HTTP/ping tests as a fallback."""
        on_line = log
        last_total = 0
        if show_progress:
            if not target_progress:
                total = (
                    len(configs)
                    if configs
                    else len(strategies.strategy_names(self.root))
                )
                if total > 0:
                    last_total = total
                    self.test_progress.emit(0, total)

            def on_line(line: str) -> None:
                nonlocal last_total
                if target_progress:
                    match = re.match(
                        r"\s*\[monitor-progress\]\s*(\d{1,4})/(\d{1,4})", line
                    )
                    if match:
                        last_total = int(match.group(2))
                        self.test_progress.emit(
                            int(match.group(1)), last_total
                        )
                        return
                    match = re.match(r"\[INFO\] Targets:\s*(\d{1,4})", line)
                    if match:
                        last_total = int(match.group(1))
                        self.test_progress.emit(0, last_total)
                log(line)
                if target_progress:
                    return
                match = re.match(r"\s*\[(\d{1,4})/(\d{1,4})\]", line)
                if match:
                    last_total = int(match.group(2))
                    self.test_progress.emit(
                        int(match.group(1)), int(match.group(2))
                    )

        run = testrunner.run_test(
            self.root,
            test_type="dpi",
            mode=mode,
            configs=configs,
            on_line=on_line,
            cancel=cancel,
        )

        def has_data(value) -> bool:
            return bool(
                value.result
                and any(score.total > 0 for score in value.result.scores.values())
            )

        if not run.cancelled and not has_data(run):
            log(
                "[WARN] DPI-проверки не дали результатов "
                "(возможно, недоступен suite dpi-checkers). "
                "Пробую стандартные тесты HTTP/ping…"
            )
            run = testrunner.run_test(
                self.root,
                test_type="standard",
                mode=mode,
                configs=configs,
                on_line=on_line,
                cancel=cancel,
            )
        if show_progress and last_total > 0:
            self.test_progress.emit(last_total, last_total)
        return run

    def quick_check(
        self, name: str | None = None, confirm: bool = True, auto: bool = False
    ) -> None:
        if not self._require_admin():
            return
        target = strategies.normalize(name) if name else self.strategy
        if not target:
            QMessageBox.warning(
                self,
                "Стратегия не определена",
                "Служба zapret не установлена или в реестре нет имени стратегии.\n"
                "Сначала установи службу через service.bat.",
            )
            return

        if confirm:
            running = self.service_state == "RUNNING"
            note = (
                "Служба zapret будет остановлена, обход DPI отключится на время теста "
                "(обычно 1–2 минуты)."
                if running
                else "Служба сейчас не запущена. После теста она останется остановленной."
            )
            answer = QMessageBox.question(
                self,
                "Быстрая проверка",
                f"Проверить стратегию «{target}»?\n\n{note}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        name = target

        def work(log, cancel):
            was_running = winutil.service_state() == "RUNNING"
            stopped = False
            try:
                if was_running:
                    log("[monitor] Останавливаю службу zapret…")
                    if not winutil.stop_service():
                        raise RuntimeError("Не удалось остановить службу zapret.")
                    stopped = True
                run = self._run_tests(
                    log,
                    cancel,
                    "select",
                    [name],
                    show_progress=True,
                    target_progress=True,
                )
                if run.cancelled:
                    raise RuntimeError("Тест отменён")
                if run.result is None:
                    tail = "\n".join(run.log_tail[-15:])
                    raise RuntimeError(
                        "Тест не создал файл результатов. Последние строки лога:\n" + tail
                    )
                score = run.result.score_for(name)
                if score is None:
                    raise RuntimeError(
                        f"Стратегия {name} не дала результатов — вероятно, winws.exe (winws2.exe) не запустился."
                    )
                if score.total == 0:
                    raise RuntimeError(
                        "Все проверки вернули UNSUPPORTED/0 — проверь targets.txt и доступность сети."
                    )
                return {"run": run, "name": name, "score": score, "auto": auto}
            finally:
                if stopped and winutil.service_state() != "RUNNING":
                    log("[monitor] Возвращаю службу…")
                    self._start_service_logged(log)

        self._start_task("Быстрая проверка", work, self._quick_finished, cancellable=True)

    def _quick_finished(self, data: dict) -> None:
        run = data["run"]
        score = data["score"]
        name = data["name"]
        auto = bool(data.get("auto", False))
        self._scheduled_kind = None
        self.refresh_status()
        self._record(run.result, "quick", name)
        self._mark_quick_done()
        percent = 100 * score.health
        if percent >= 85:
            verdict = "стратегия в порядке"
            box = QMessageBox.information
        elif percent >= 65:
            verdict = "стратегия работает, но есть потери"
            box = QMessageBox.warning
        else:
            verdict = "стратегия деградировала — стоит прогнать полный тест"
            box = QMessageBox.warning
        if auto:
            self.append_log(
                f"[monitor] Плановая быстрая проверка: {name} — "
                f"{score.ok}/{score.total} ({percent:.0f}%)."
            )
        else:
            message = f"{name}\nOK: {score.ok} из {score.total} ({percent:.0f}%)\n\n{verdict}."
            if percent >= 85:
                self.notice.show_message("Быстрая проверка", message)
            else:
                box(self, "Быстрая проверка", message)
        if percent < 85:
            self._notify("Zapret: стратегия деградирует", f"{name}: {percent:.0f}% OK", True)
        elif auto:
            self._notify("Zapret: плановая проверка пройдена", f"{name}: {percent:.0f}% OK")
        else:
            self._notify("Zapret: проверка пройдена", f"{name}: {percent:.0f}% OK")

    def full_check(self, confirm: bool = True, auto: bool = False) -> None:
        if not self._require_admin():
            return
        if confirm:
            answer = QMessageBox.question(
                self,
                "Полная проверка",
                "Будут проверены все стратегии. Это занимает несколько минут, "
                "обход DPI на это время будет отключён.\n\nПродолжить?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        current = self.strategy

        def work(log, cancel):
            was_running = winutil.service_state() == "RUNNING"
            stopped = False
            try:
                if was_running:
                    log("[monitor] Останавливаю службу zapret…")
                    if not winutil.stop_service():
                        raise RuntimeError("Не удалось остановить службу zapret.")
                    stopped = True
                run = self._run_tests(
                    log, cancel, "all", None, show_progress=True
                )
                if run.cancelled:
                    raise RuntimeError("Тест отменён")
                if run.result is None:
                    tail = "\n".join(run.log_tail[-15:])
                    raise RuntimeError(
                        "Тест не создал файл результатов. Последние строки лога:\n" + tail
                    )
                return {"run": run, "strategy": current, "auto": auto}
            finally:
                if stopped and winutil.service_state() != "RUNNING":
                    log("[monitor] Возвращаю службу…")
                    self._start_service_logged(log)

        self._start_task("Полная проверка", work, self._full_finished, cancellable=True)

    def _full_finished(self, data: dict) -> None:
        run = data["run"]
        result = run.result
        strategy = data["strategy"]
        auto = bool(data.get("auto", False))
        self._scheduled_kind = None
        self.refresh_status()
        self._record(result, "full", strategy)

        has_data = bool(
            result and any(score.total > 0 for score in result.scores.values())
        )
        if has_data:
            self._mark_full_done()

        best = result.best if result else ""
        score = result.score_for(strategy) if result and strategy else None
        lines = []
        if score and score.total:
            lines.append(
                f"Установленная {strategy}: {score.ok}/{score.total} "
                f"({100 * score.health:.0f}%)"
            )
        if best:
            lines.append(f"Лучшая: {best}")

        if auto:
            self.append_log(
                "[monitor] Плановая полная проверка завершена. "
                + (" | ".join(lines) or "Нет данных.")
            )
            self._notify(
                "Zapret: плановая проверка завершена",
                f"Лучшая: {best or '—'}",
            )
            if best and strategies.normalize(best).lower() != strategies.normalize(
                strategy
            ).lower():
                self._notify(
                    "Zapret: есть стратегия лучше",
                    f"{best} — откройте вкладку «Стратегии», чтобы переключиться.",
                    True,
                )
            return

        self.notice.show_message("Полная проверка", "\n".join(lines) or "Нет данных.", duration=0)
        self._notify("Zapret: полная проверка завершена", f"Лучшая: {best or '—'}")
        self._maybe_switch(best)

    def _maybe_switch(self, best: str, force_ask: bool = False) -> bool:
        best_name = strategies.normalize(best)
        if not best_name:
            return False
        if not force_ask and best_name.lower() == strategies.normalize(
            self.strategy
        ).lower():
            return False
        if not self.admin:
            return False

        message = (
            f"Лучшая стратегия по результатам теста: {best_name}\n"
            f"Сейчас установлена: {self.strategy or '—'}\n\n"
            "Переустановить службу на лучшую стратегию?"
        )
        if not self.cfg.get("confirm_switch", True):
            self.install_strategy(best_name)
            return True
        answer = QMessageBox.question(
            self,
            "Сменить стратегию?",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.install_strategy(best_name)
            return True
        return False

    def disable_strategy(self) -> None:
        if self.worker is not None or getattr(self, "_restart_pending", False):
            return
        if not self._require_admin():
            return
        answer = QMessageBox.question(
            self, "Отключить стратегию?",
            "Остановить службу zapret? Обход DPI перестанет работать.\n\n"
            "Стратегия останется установленной. Чтобы включить её снова, "
            "выберите её и нажмите «Сделать текущей».\n"
            "Тип запуска службы не меняется: после перезагрузки она может запуститься снова.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        # Discard a probe started before the intentional stop, even if its
        # queued result arrives after the worker has already finished.
        self._watch_epoch = getattr(self, "_watch_epoch", 0) + 1

        def work(log, cancel):
            log("[monitor] Останавливаю службу zapret…")
            if not winutil.stop_service():
                raise RuntimeError("Не удалось остановить службу zapret.")
            if winutil.winws_running():
                log("[monitor] Завершаю оставшиеся процессы winws.exe / winws2.exe…")
                winutil.kill_winws()
            if winutil.winws_running():
                raise RuntimeError("Служба остановлена, но процесс winws.exe / winws2.exe всё ещё работает.")

        self._start_task("Отключение стратегии", work, self._disable_finished, cancellable=False)

    def _disable_finished(self, _result) -> None:
        self.refresh_status()
        self.notice.show_message(
            "Стратегия отключена", "Служба zapret остановлена. Установленная стратегия сохранена."
        )

    def install_strategy(self, name: str) -> None:
        if not self._require_admin():
            return

        def work(log, cancel):
            if winutil.service_state() == "RUNNING":
                log("[monitor] Останавливаю службу…")
                if not winutil.stop_service():
                    raise RuntimeError("Не удалось остановить службу zapret.")
            installed = testrunner.install_strategy(self.root, name, log)
            if winutil.service_state() != "RUNNING":
                log("[monitor] Запускаю службу…")
                self._start_service_logged(log)
            return installed

        self._start_task(
            f"Установка стратегии {strategies.normalize(name)}",
            work,
            self._install_finished,
            cancellable=False,
        )

    def _install_finished(self, installed: str) -> None:
        self.refresh_status()
        self.cfg["last_strategy"] = installed
        config.save_config(self.cfg)
        self._refresh_strategy_table()
        self.notice.show_message(
            "Стратегия установлена",
            f"Служба zapret переустановлена на {installed}.",
        )
        self._notify("Zapret: стратегия изменена", installed)
        if self.cfg.get("verify_after_switch", False):
            self.append_log(
                f"[monitor] Автопроверка новой стратегии {installed}…"
            )
            self.quick_check(installed, confirm=False)

    # ------------------------------------------------------------- history
    def _record(self, result, mode: str, strategy_name: str) -> None:
        if result is None:
            return
        strategy_name = strategies.normalize(strategy_name)
        score = result.score_for(strategy_name) if strategy_name else None
        ok = score.ok if score else 0
        total = score.total if score else 0
        health = score.health if score else 0.0
        best = strategies.normalize(result.best)

        if mode == "quick":
            if not total:
                verdict = "нет данных"
            elif health >= 0.85:
                verdict = "OK"
            elif health >= 0.65:
                verdict = "внимание"
            else:
                verdict = "деградация"
        else:
            if best and best.lower() != strategy_name.lower():
                verdict = f"лучше: {best}"
            elif best:
                verdict = "лучшая установлена"
            else:
                verdict = "нет данных"

        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "mode": mode,
            "version": self.local_version,
            "strategy": strategy_name,
            "ok": ok,
            "total": total,
            "health": health,
            "best": best,
            "verdict": verdict,
        }
        config.append_history(entry)
        self._reload_history()

    def _reload_history(self) -> None:
        history = list(reversed(config.load_history()))
        self.lbl_history_empty.setVisible(not history)
        self.table.setRowCount(len(history))
        mode_labels = {"quick": "быстрая", "full": "полная", "update": "обновление"}
        for row, entry in enumerate(history):
            values = [
                fmt_date(entry.get("ts", "")),
                mode_labels.get(entry.get("mode", ""), entry.get("mode", "")),
                entry.get("strategy") or "—",
                (
                    f"{entry.get('ok', 0)}/{entry.get('total', 0)}"
                    if entry.get("total")
                    else "—"
                ),
                entry.get("best") or "—",
                entry.get("verdict") or "—",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                tone = "text"
                if column == 5 and "лучше" in str(value):
                    tone = "warning"
                if column == 5 and str(value) in ("деградация", "нет данных"):
                    tone = "error"
                if column == 5:
                    item.setData(Qt.ItemDataRole.UserRole, tone)
                    item.setForeground(QColor(theme_colors()[tone]))
                self.table.setItem(row, column, item)
        self._update_result_summary(self._last_entry(self.strategy))

    # -------------------------------------------------------------- events
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.movie is not None and self.movie.state() != QMovie.MovieState.Running:
            self.movie.setPaused(False)

    def hideEvent(self, event) -> None:
        if self.movie is not None:
            self.movie.setPaused(True)
        super().hideEvent(event)

    def _stop_gif(self) -> None:
        if self.movie is not None:
            self.movie.stop()

    def _background_check(self) -> None:
        if self.worker is not None or not self.root.is_dir():
            return
        self.check_updates(silent=True)

    def closeEvent(self, event) -> None:
        if getattr(self, "_recovery_active", False):
            event.ignore()
            QMessageBox.warning(self, "Дождитесь завершения", "Идёт обновление или восстановление. Не закрывайте приложение до результата.")
            return
        self._save_ui_state()
        if (
            not self._quitting
            and self.cfg.get("minimize_to_tray", True)
            and self.tray.isVisible()
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._notify(
                    APP_TITLE,
                    "Приложение свёрнуто в трей. Проверки продолжают работать.",
                )
            return
        self._quitting = True
        if hasattr(self, "_scheduler_timer"):
            self._scheduler_timer.stop()
        if self._watch_timer is not None:
            self._watch_timer.stop()
        if self._mini_monitor is not None:
            self._mini_monitor.close()
        self._shutdown_worker()
        self._stop_gif()
        self.tray.hide()
        event.accept()
        QApplication.quit()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app, config.load_config().get("theme", "dark"))

    if not winutil.is_admin():
        if winutil.relaunch_as_admin(Path(__file__).resolve(), sys.argv[1:]):
            return 0

    if not winutil.acquire_single_instance():
        QMessageBox.information(
            None,
            APP_TITLE,
            "Zapret Monitor уже запущен.\n"
            "Иконка приложения находится в области уведомлений (трей).",
        )
        return 0

    start_hidden = any(arg in ("--tray", "--minimized") for arg in sys.argv[1:])
    window = MainWindow(admin=winutil.is_admin())
    if start_hidden:
        window.hide()
        QTimer.singleShot(
            1500,
            lambda: window._notify(APP_TITLE, "Zapret Monitor запущен в трее."),
        )
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
