"""Settings dialog and the maintenance windows it opens."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTime, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ui.color_wheel import AccentSwatches, ColorWheel
from ui.theme import apply_theme
from ui.components import scroll_page
from ui.constants import GREEN
from ui.icons import make_tray_icon
from ui.timeutil import parse_hhmm
from ui.lists_dialog import ListsDialog
from ui.maintenance_dialog import MaintenanceDialog
from ui.strategy_help import StrategyHelpDialog


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.resize(840, 620)
        self._settings = dict(settings)
        self._theme_manager = apply_theme(
            QApplication.instance(),
            settings.get("theme", "dark"),
            settings.get("accent_color", ""),
            settings.get("ui_scale", 100),
            settings.get("tint_strength", 100),
        )
        self._original_theme_mode = self._theme_manager.mode
        self._original_accent = self._theme_manager.accent
        self._original_scale = self._theme_manager.scale
        self._original_tint = self._theme_manager.tint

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
        self._tip(
            self.full_check_after_update,
            text="<b>Полная проверка после обновления</b><br>"
            "Сразу после установки новой версии zapret проверяются все стратегии<br>"
            "и предлагается лучшая. Если выключить, текущая стратегия всё равно проверяется.",
        )
        update_hint = QLabel(
            "Перед установкой резервная копия не создаётся, автоматического отката нет. "
            "После установки обязательна проверка. Если она не прошла, новая версия "
            "останется установленной, а служба будет возвращена в прежнее состояние, "
            "если это возможно."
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
        self.theme_combo.currentIndexChanged.connect(self._preview_theme)
        theme_row.addWidget(self.theme_combo, 1)
        appearance_layout.addLayout(theme_row)
        theme_hint = QLabel(
            "Тема и акцентный цвет применяются сразу. «Отмена» вернёт прежние настройки."
        )
        theme_hint.setObjectName("settingsHint")
        theme_hint.setWordWrap(True)
        appearance_layout.addWidget(theme_hint)

        accent_row = QHBoxLayout()
        accent_row.setSpacing(16)
        accent_label = QLabel("Акцентный цвет:")
        accent_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        accent_row.addWidget(accent_label)
        self.color_wheel = ColorWheel(self._theme_manager.default_accent)
        self.color_wheel.setToolTip(
            "Нажмите на круг или проведите по нему, чтобы выбрать цвет"
        )
        self.color_wheel.colorChanged.connect(self._preview_accent)
        accent_row.addWidget(self.color_wheel)
        accent_side = QVBoxLayout()
        accent_side.setSpacing(8)
        self.accent_value = QLabel()
        self.accent_value.setObjectName("sub")
        self.accent_value.setMinimumWidth(96)
        accent_side.addWidget(self.accent_value)
        self.swatches = AccentSwatches(self._theme_manager.accent or self._theme_manager.default_accent)
        self.swatches.setToolTip("Готовые цвета; точный выбор на круге")
        self.swatches.colorPicked.connect(
            lambda color: self.color_wheel.set_color(color, emit=True)
        )
        accent_side.addWidget(self.swatches)
        reset_row = QHBoxLayout()
        reset_row.setSpacing(0)
        self.accent_reset = QPushButton("Стандартный")
        self.accent_reset.setToolTip("Вернуть акцентный цвет выбранной темы")
        self.accent_reset.clicked.connect(self._reset_accent)
        reset_row.addWidget(self.accent_reset)
        reset_row.addStretch(1)
        accent_side.addLayout(reset_row)
        accent_side.addStretch(1)
        accent_row.addLayout(accent_side, 1)
        appearance_layout.addLayout(accent_row)

        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel("Масштаб интерфейса:"))
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(90, 130)
        self.scale_spin.setSingleStep(5)
        self.scale_spin.setSuffix(" %")
        self.scale_spin.setValue(int(self._settings.get("ui_scale", 100)))
        self.scale_spin.setAccessibleName("Масштаб интерфейса")
        self.scale_spin.setToolTip("Размер шрифта и элементов окна")
        self.scale_spin.valueChanged.connect(self._preview_scale)
        scale_row.addWidget(self.scale_spin)
        scale_row.addStretch(1)
        appearance_layout.addLayout(scale_row)

        tint_row = QHBoxLayout()
        tint_row.addWidget(QLabel("Подкраска фона акцентом:"))
        self.tint_slider = QSlider(Qt.Orientation.Horizontal)
        self.tint_slider.setRange(0, 100)
        self.tint_slider.setValue(int(self._settings.get("tint_strength", 100)))
        self.tint_slider.setAccessibleName("Подкраска фона акцентом")
        self.tint_slider.setToolTip(
            "Насколько сильно акцент окрашивает фон и текст окон"
        )
        self.tint_slider.valueChanged.connect(self._preview_tint)
        tint_row.addWidget(self.tint_slider, 1)
        self.tint_value = QLabel(f"{self.tint_slider.value()} %")
        self.tint_value.setMinimumWidth(44)
        self.tint_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        tint_row.addWidget(self.tint_value)
        appearance_layout.addLayout(tint_row)

        self._theme_manager.changed.connect(self._on_theme_applied)
        self._theme_signal_connected = True
        self.destroyed.connect(self._detach_theme_signal)
        self._sync_accent_controls()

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
        appearance.addWidget(gif_label, 2, 0)
        self.gif_edit = QLineEdit(str(self._settings.get("custom_gif") or ""))
        self.gif_edit.setReadOnly(True)
        self.gif_edit.setPlaceholderText("по умолчанию (gzpad.gif)")
        appearance.addWidget(self.gif_edit, 2, 1)
        gif_browse = QPushButton("Обзор…")
        gif_browse.clicked.connect(self._browse_gif)
        appearance.addWidget(gif_browse, 2, 2)
        gif_reset = QPushButton("Сброс")
        gif_reset.clicked.connect(self.gif_edit.clear)
        appearance.addWidget(gif_reset, 2, 3)
        self._tip(
            gif_label,
            self.gif_edit,
            gif_browse,
            text="<b>GIF в шапке</b><br>"
            "Любая анимированная GIF-картинка.<br>"
            "Показывается справа от названия и ставится на паузу,<br>"
            "когда окно свёрнуто в трей.",
        )

        tray_label = QLabel("Иконка в трее:")
        appearance.addWidget(tray_label, 1, 0)
        self.tray_icon_edit = QLineEdit(
            str(self._settings.get("custom_tray_icon") or "")
        )
        self.tray_icon_edit.setReadOnly(True)
        self.tray_icon_edit.setPlaceholderText("по умолчанию (буква Z)")
        self.tray_icon_edit.textChanged.connect(self._update_tray_preview)
        appearance.addWidget(self.tray_icon_edit, 1, 1)
        tray_browse = QPushButton("Обзор…")
        tray_browse.clicked.connect(self._browse_tray_icon)
        appearance.addWidget(tray_browse, 1, 2)
        tray_reset = QPushButton("Сброс")
        tray_reset.clicked.connect(self.tray_icon_edit.clear)
        appearance.addWidget(tray_reset, 1, 3)
        self.tray_preview = QLabel()
        self.tray_preview.setFixedSize(32, 32)
        self.tray_preview.setAccessibleName("Предпросмотр иконки в трее")
        appearance.addWidget(
            self.tray_preview, 1, 4, Qt.AlignmentFlag.AlignRight
        )
        self._tip(
            tray_label,
            self.tray_icon_edit,
            tray_browse,
            text="<b>Иконка в трее</b><br>"
            "Своя картинка для области уведомлений: ICO, PNG, JPG, BMP или WebP.<br>"
            "Цветная точка в углу показывает состояние службы: зелёная — работает,<br>"
            "жёлтая — остановлена, красная — служба не найдена или состояние<br>"
            "неизвестно.",
        )
        self._update_tray_preview()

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
            "• «Фильтры»: режимы IPSet, обновление списка, игровой фильтр и проверка обновлений zapret<br>"
            "• «Hosts»: блок zapret, дополнительные записи, импорт и сброс DNS<br>"
            "• «Фейки»: замена ACTIVE_DISCORD_UDP.bin и ACTIVE_GAME_UDP.bin<br>"
            "• «Диагностика»: BFE, прокси, метки времени TCP, конфликтующие программы и проверка окружения"
        )
        summary.setObjectName("settingsHint")
        summary.setWordWrap(True)
        layout.addWidget(summary)

        layout.addStretch(1)
        return page

    def _on_theme_applied(self, *_args) -> None:
        try:
            self.color_wheel.update()
            self.swatches.update()
        except RuntimeError:
            pass

    def _detach_theme_signal(self, *_args) -> None:
        if not getattr(self, "_theme_signal_connected", False):
            return
        self._theme_signal_connected = False
        try:
            self._theme_manager.changed.disconnect(self._on_theme_applied)
        except (RuntimeError, TypeError):
            pass

    def _preview_theme(self) -> None:
        self._theme_manager.set_mode(self.theme_combo.currentData())
        self._sync_accent_controls()

    def _preview_scale(self, value: int) -> None:
        self._theme_manager.configure(scale=value)

    def _preview_tint(self, value: int) -> None:
        self.tint_value.setText(f"{value} %")
        self._theme_manager.configure(tint=value)

    def _applied_accent(self) -> str:
        return self._theme_manager.colors["accent"].upper()

    def _preview_accent(self, color) -> None:
        self._theme_manager.set_accent(color.name())
        self.accent_value.setText(self._applied_accent())
        self.accent_reset.setEnabled(True)
        self.swatches.set_current(self._theme_manager.accent)

    def _reset_accent(self) -> None:
        self._theme_manager.set_accent("")
        self._sync_accent_controls()

    def _sync_accent_controls(self) -> None:
        custom = bool(self._theme_manager.accent)
        self.color_wheel.set_color(
            self._theme_manager.accent or self._theme_manager.default_accent
        )
        self.accent_value.setText(
            self._applied_accent() if custom else "цвет темы"
        )
        self.accent_reset.setEnabled(custom)
        self.swatches.set_current(self._theme_manager.accent)

    def accept(self) -> None:
        self._detach_theme_signal()
        super().accept()

    def reject(self) -> None:
        self._theme_manager.configure(
            self._original_theme_mode,
            self._original_accent,
            self._original_scale,
            self._original_tint,
        )
        self._detach_theme_signal()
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

    def _browse_tray_icon(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Иконка в трее",
            "",
            "Изображения (*.ico *.png *.jpg *.jpeg *.bmp *.webp);;"
            "Иконки (*.ico);;Все файлы (*)",
        )
        if path:
            self.tray_icon_edit.setText(path)

    def _update_tray_preview(self) -> None:
        if not hasattr(self, "tray_preview"):
            return
        raw = self.tray_icon_edit.text().strip() if hasattr(self, "tray_icon_edit") else ""
        path = Path(raw) if raw else None
        if path is not None and not path.is_file():
            path = None
        self.tray_preview.setPixmap(make_tray_icon(GREEN, path).pixmap(28, 28))

    def result_settings(self) -> dict:
        data = dict(self._settings)
        data["theme"] = self.theme_combo.currentData()
        data["accent_color"] = self._theme_manager.accent
        data["ui_scale"] = self.scale_spin.value()
        data["tint_strength"] = self.tint_slider.value()
        data["zapret_dir"] = self.path_edit.text().strip() or r"C:\zapret"
        data["custom_icon"] = self.icon_edit.text().strip()
        data["custom_tray_icon"] = self.tray_icon_edit.text().strip()
        data["custom_gif"] = self.gif_edit.text().strip()
        data["check_interval_hours"] = self.interval.value()
        data["watch_service"] = self.watch_enabled.isChecked()
        data["watch_service_seconds"] = self.watch_seconds.value()
        data["auto_restart_service"] = self.auto_restart.isChecked()
        data["auto_update"] = self.auto_update.isChecked()
        data["full_check_after_update"] = self.full_check_after_update.isChecked()
        data["refresh_network_lists"] = self.refresh_network_lists.isChecked()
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

