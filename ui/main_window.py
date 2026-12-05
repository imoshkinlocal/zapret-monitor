"""Main window: overview, strategies, history, tray and scheduling."""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QSize, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QMovie
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import core
from core import (
    appupdate,
    config,
    logging_setup,
    listmerge,
    safeupdate,
    results,
    strategies,
    testrunner,
    versions,
    winutil,
)
from ui.theme import apply_theme, set_tone, theme_colors
from ui.delegates import ResultDelegate, SortableItem, StatusDelegate, ThemeItemDelegate
from ui.components import NoticeBar, scroll_page
from ui.filters import StrategyFilters
from ui.usage import UsageDialog
from ui.listmerge import ListChangesDialog
from ui import state as ui_state
from ui.constants import (
    APP_TITLE,
    GREEN,
    AMBER,
    RED,
    GRAY,
    DEFAULT_ICON_PATH,
    DEFAULT_GIF_PATH,
    GIF_SIZE,
    SNOOZE_HOURS,
)
from ui.timeutil import fmt_date, parse_iso, iso_now, parse_hhmm, human_delta
from ui.icons import make_tray_icon, make_gear_icon, window_icon, convert_to_ico
from ui.worker import Worker
from ui.settings_dialog import SettingsDialog
from ui.strategy_help import StrategyHelpDialog
from ui.envcheck import EnvironmentDialog


class MainWindow(QMainWindow):
    operation_phase = Signal(str)
    # Emitted from the worker thread; Qt queues it to the GUI thread.
    test_progress = Signal(int, int)
    watcher_result = Signal(str, bool, int, str)
    restart_result = Signal(bool, str, str)
    service_action_done = Signal(str, bool, str)
    monitor_update_ready = Signal(object)
    monitor_download_done = Signal(object, str)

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
        self.monitor_update: appupdate.MonitorUpdate | None = None
        self._monitor_check_running = False
        self._monitor_check_silent = True
        self._monitor_download_running = False

        self.setWindowTitle(APP_TITLE)
        available = self.screen().availableGeometry()
        self.resize(min(1060, available.width() - 40), min(760, available.height() - 60))
        self.setWindowIcon(window_icon(self._icon_path()))

        self._build_ui()
        theme_manager = apply_theme(
            QApplication.instance(),
            self.cfg.get("theme", "dark"),
            self.cfg.get("accent_color", ""),
            self.cfg.get("ui_scale", 100),
            self.cfg.get("tint_strength", 100),
        )
        theme_manager.changed.connect(self._theme_changed)
        self._theme_changed()
        self.test_progress.connect(self._set_test_progress)
        self.watcher_result.connect(self._on_watch_result)
        self.restart_result.connect(self._on_restart_result)
        self.service_action_done.connect(self._on_service_action_done)
        self.monitor_update_ready.connect(self._on_monitor_update_ready)
        self.monitor_download_done.connect(self._on_monitor_download_done)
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

        self._schedule_startup_checks()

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

        self.lbl_app_version = QLabel(f"Zapret Monitor {core.__version__}")
        self.lbl_app_version.setObjectName("sub")
        self.statusBar().addPermanentWidget(self.lbl_app_version)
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
        self.lbl_monitor_version, self.lbl_monitor_sub = self._add_stat(
            details_layout, "Zapret Monitor"
        )
        self.lbl_monitor_version.setText(core.__version__)
        self.lbl_monitor_sub.setText("обновления ещё не проверены")
        set_tone(self.lbl_monitor_sub, "muted")
        layout.addWidget(details)

        self.monitor_card = QFrame()
        self.monitor_card.setObjectName("card")
        monitor_layout = QHBoxLayout(self.monitor_card)
        monitor_layout.setContentsMargins(22, 14, 22, 14)
        monitor_layout.setSpacing(14)
        self.lbl_monitor_offer = QLabel()
        self.lbl_monitor_offer.setWordWrap(True)
        monitor_layout.addWidget(self.lbl_monitor_offer, 1)
        self.btn_monitor_offer = QPushButton("Обновить Zapret Monitor")
        self.btn_monitor_offer.setObjectName("primary")
        self.btn_monitor_offer.clicked.connect(self._offer_monitor_update)
        monitor_layout.addWidget(self.btn_monitor_offer)
        self.monitor_card.hide()
        layout.addWidget(self.monitor_card)

        actions = QHBoxLayout()
        self.btn_check = QPushButton("Проверить обновление zapret")
        self.btn_check.clicked.connect(lambda: self.check_updates(silent=False))
        self.btn_monitor_check = QPushButton("Проверить обновление Zapret Monitor")
        self.btn_monitor_check.clicked.connect(
            lambda: self.check_monitor_update(silent=False)
        )
        self.btn_quick = QPushButton("Быстрая проверка")
        self.btn_quick.setObjectName("primary")
        self.btn_quick.clicked.connect(lambda: self.quick_check())
        self.btn_full = QPushButton("Полная проверка")
        self.btn_full.clicked.connect(self.full_check)
        self.btn_quick.setToolTip("Проверить доступность целей с текущей установленной стратегией")
        self.btn_full.setToolTip("Сравнить все стратегии и предложить лучшую; займёт несколько минут")
        self.btn_check.setToolTip("Найти новую версию zapret; установка — только после подтверждения")
        self.btn_monitor_check.setToolTip(
            "Найти новую версию самого Zapret Monitor; установка — только после подтверждения"
        )
        more = QPushButton("Ещё…")
        more_menu = QMenu(more)
        self.btn_folder = more_menu.addAction("Открыть папку zapret")
        self.btn_folder.triggered.connect(self._open_folder)
        more_menu.addSeparator()
        self.btn_list_changes = more_menu.addAction("Изменения списков…")
        self.btn_list_changes.setToolTip("Сравнить списки, которые не удалось объединить автоматически")
        self.btn_list_changes.triggered.connect(self.review_list_changes)
        log_action = more_menu.addAction("Открыть журнал")
        log_action.triggered.connect(self._open_log)
        diag_action = more_menu.addAction("Скопировать диагностику")
        diag_action.triggered.connect(self._copy_diagnostics)
        env_action = more_menu.addAction("Проверка окружения…")
        env_action.triggered.connect(self._open_environment)
        help_action = more_menu.addAction("Как пользоваться…")
        help_action.triggered.connect(self._open_usage)
        more.setMenu(more_menu)

        for button in (
            self.btn_quick,
            self.btn_full,
            more,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        updates_row = QHBoxLayout()
        updates_label = QLabel("Обновления:")
        updates_label.setObjectName("sub")
        updates_row.addWidget(updates_label)
        updates_row.addWidget(self.btn_check)
        updates_row.addWidget(self.btn_monitor_check)
        updates_row.addStretch(1)
        layout.addLayout(updates_row)

        warning = QLabel("Во время проверки обход DPI временно приостанавливается.")
        warning.setObjectName("sub")
        warning.setWordWrap(True)
        layout.addWidget(warning)

        log_card = QFrame()
        log_card.setObjectName("card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(18, 14, 18, 14)
        log_layout.addWidget(self._section_label("ЖУРНАЛ ПРОВЕРКИ"))
        self.overview_log = QPlainTextEdit()
        self.overview_log.setReadOnly(True)
        self.overview_log.setPlaceholderText(
            "Журнал появится здесь после запуска быстрой или полной проверки."
        )
        self.overview_log.setMaximumBlockCount(2000)
        self.overview_log.setFont(QFont("Consolas", 9))
        self.overview_log.setFixedHeight(190)
        log_layout.addWidget(self.overview_log)
        layout.addWidget(log_card)
        self._overview_logging = False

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
        if getattr(self, "_update_active", False):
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

    def _tray_icon_path(self) -> Path | None:
        custom = str(self.cfg.get("custom_tray_icon") or "").strip()
        if custom:
            candidate = Path(custom)
            if candidate.is_file():
                return candidate
        return None

    def _set_tray_state(self, color: str) -> None:
        self._last_status_color = color
        self.tray.setIcon(make_tray_icon(color, self._tray_icon_path()))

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
        apply_theme(
            QApplication.instance(),
            self.cfg.get("theme", "dark"),
            self.cfg.get("accent_color", ""),
            self.cfg.get("ui_scale", 100),
            self.cfg.get("tint_strength", 100),
        )
        self.setWindowIcon(window_icon(self._icon_path()))
        if hasattr(self, "tray"):
            self._set_tray_state(self._last_status_color)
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
        for key, stem in (
            ("custom_icon", "icon"),
            ("custom_gif", "gif"),
            ("custom_tray_icon", "tray"),
        ):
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
        self.tray = QSystemTrayIcon(
            make_tray_icon(GRAY, self._tray_icon_path()), self
        )
        self.tray.setToolTip(APP_TITLE)
        menu = QMenu()
        show_action = QAction("Показать", self)
        show_action.triggered.connect(self._show_window)
        quick_action = QAction("Быстрая проверка", self)
        quick_action.triggered.connect(lambda: self.quick_check())
        full_action = QAction("Полная проверка", self)
        full_action.triggered.connect(self.full_check)
        start_action = QAction("Запустить службу zapret", self)
        start_action.triggered.connect(lambda: self._tray_service_action("start"))
        stop_action = QAction("Остановить службу zapret", self)
        stop_action.triggered.connect(lambda: self._tray_service_action("stop"))
        restart_action = QAction("Перезапустить службу zapret", self)
        restart_action.triggered.connect(lambda: self._tray_service_action("restart"))
        monitor_update_action = QAction("Обновление Zapret Monitor…", self)
        monitor_update_action.triggered.connect(
            lambda: self.check_monitor_update(silent=False)
        )
        log_action = QAction("Открыть журнал", self)
        log_action.triggered.connect(self._open_log)
        copy_log_action = QAction("Скопировать диагностику", self)
        copy_log_action.triggered.connect(self._copy_diagnostics)
        folder_action = QAction("Папка zapret", self)
        folder_action.triggered.connect(self._open_folder)
        settings_action = QAction("Настройки", self)
        settings_action.triggered.connect(self._open_settings)
        shortcut_action = QAction("Создать ярлык на рабочем столе", self)
        shortcut_action.triggered.connect(self._create_shortcut)
        quit_action = QAction("Выход", self)
        quit_action.triggered.connect(self._quit_from_tray)
        menu.addAction(show_action)
        menu.addAction(quick_action)
        menu.addAction(full_action)
        menu.addSeparator()
        menu.addAction(start_action)
        menu.addAction(stop_action)
        menu.addAction(restart_action)
        menu.addSeparator()
        menu.addAction(folder_action)
        menu.addAction(settings_action)
        menu.addAction(shortcut_action)
        menu.addSeparator()
        menu.addAction(monitor_update_action)
        menu.addAction(log_action)
        menu.addAction(copy_log_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _schedule_startup_checks(self) -> None:
        """Check zapret and the monitor once at every launch."""
        QTimer.singleShot(600, lambda: self.check_updates(silent=True))
        QTimer.singleShot(4000, lambda: self.check_monitor_update(silent=True))

    def _setup_timer(self) -> None:
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._background_check)
        self._restart_timer()
        self._monitor_timer = QTimer(self)
        self._monitor_timer.timeout.connect(
            lambda: self.check_monitor_update(silent=True)
        )
        self._monitor_timer.start(12 * 3600 * 1000)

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
            if getattr(self, "_overview_logging", False):
                self._append_overview_log(line)

    def _begin_check_log(self, title: str) -> None:
        """Start a fresh journal on the overview tab for the upcoming check."""
        self._overview_logging = True
        self.overview_log.clear()

    def _append_overview_log(self, text: str) -> None:
        if not hasattr(self, "overview_log"):
            return
        for line in str(text).rstrip("\r\n").splitlines():
            self.overview_log.appendPlainText(line)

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
        check_running = getattr(self, "_overview_logging", False)
        self._cleanup_worker()
        if was_cancelled:
            return
        if check_running:
            first_line = message.splitlines()[0] if message else "неизвестная ошибка"
            self._append_overview_log(f"[ERROR] {first_line}")
        if kind is not None:
            self.append_log(f"[ERROR] Плановая проверка не удалась: {message}")
            logging_setup.get_logger().error(
                "Scheduled check failed: %s", message
            )
            self._notify(
                "Zapret: плановая проверка не удалась",
                message.splitlines()[0] if message else "неизвестная ошибка",
                True,
            )
            self._snooze(kind)
            return
        logging_setup.get_logger().error("Operation failed: %s", message)
        QMessageBox.critical(self, "Ошибка", message)

    def _cleanup_worker(self) -> None:
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None
        self._cancellable = False
        self._update_active = False
        self._overview_logging = False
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
        if getattr(self, "_update_active", False):
            QMessageBox.warning(self, "Дождитесь завершения", "Идёт обновление. Дождитесь результата, чтобы не повредить файлы.")
            return
        self._quitting = True
        if hasattr(self, "_scheduler_timer"):
            self._scheduler_timer.stop()
        if hasattr(self, "_monitor_timer"):
            self._monitor_timer.stop()
        if self._watch_timer is not None:
            self._watch_timer.stop()
        self._shutdown_worker()
        self._stop_gif()
        self.tray.hide()
        QApplication.quit()

    def _quit_from_tray(self) -> None:
        """Exit from the tray menu: confirm and stop the zapret service."""
        if getattr(self, "_update_active", False):
            QMessageBox.warning(self, "Дождитесь завершения", "Идёт обновление. Дождитесь результата, чтобы не повредить файлы.")
            self._show_window()
            return
        running = winutil.service_state() == "RUNNING"
        self._show_window()
        if running:
            text = (
                "Вы уверены, что хотите выйти из Zapret Monitor?\n\n"
                "Активная служба zapret будет остановлена: обход DPI отключится, "
                "пока вы не запустите службу снова."
            )
        else:
            text = (
                "Вы уверены, что хотите выйти из Zapret Monitor?\n\n"
                "Служба zapret сейчас не запущена."
            )
        answer = QMessageBox.question(
            self,
            "Выход из Zapret Monitor",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if running and not self._stop_service_for_exit():
            return
        self._quit()

    def _stop_service_for_exit(self) -> bool:
        """Stop zapret before exiting; keep the app open if that fails."""
        if not self.admin:
            QMessageBox.warning(
                self,
                "Служба не остановлена",
                "Чтобы остановить службу zapret при выходе, запустите приложение "
                "от имени администратора.\n\nВыход отменён.",
            )
            return False
        self.append_log("[monitor] Останавливаю службу zapret перед выходом…")
        self.statusBar().showMessage("Останавливаю службу zapret…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        error = ""
        try:
            ok = winutil.stop_service()
        except Exception as exc:  # noqa: BLE001
            ok = False
            error = str(exc)
        finally:
            QApplication.restoreOverrideCursor()
        if not ok:
            reason = error or "служба не перешла в состояние «остановлена»"
            self.append_log(f"[ERROR] Не удалось остановить службу перед выходом: {reason}")
            QMessageBox.warning(
                self,
                "Служба не остановлена",
                f"Не удалось остановить службу zapret: {reason}\n\n"
                "Приложение осталось запущенным. Остановите службу вручную "
                "или повторите выход.",
            )
            self.statusBar().showMessage("Готово")
            return False
        self.service_state = "STOPPED"
        self.append_log("[monitor] Служба zapret остановлена при выходе.")
        return True

    # ------------------------------------------------------- tray actions
    def _tray_service_action(self, action: str) -> None:
        """Start, stop or restart the service from the tray menu."""
        if self.worker is not None:
            self._notify(APP_TITLE, "Дождитесь окончания текущей операции.", True)
            return
        if not self.admin:
            self._show_window()
            QMessageBox.warning(
                self,
                "Нужны права администратора",
                "Управление службой доступно только при запуске "
                "от имени администратора.",
            )
            return
        running = winutil.service_state() == "RUNNING"
        if action == "start" and running:
            self._notify(APP_TITLE, "Служба zapret уже запущена.")
            return
        if action == "stop" and not running:
            self._notify(APP_TITLE, "Служба zapret уже остановлена.")
            return
        prompts = {
            "start": (
                "Запустить службу zapret?",
                "Обход DPI включится для всех приложений, которые использует zapret.",
                "Запускаю службу zapret…",
            ),
            "stop": (
                "Остановить службу zapret?",
                "Обход DPI отключится, пока вы не запустите службу снова.",
                "Останавливаю службу zapret…",
            ),
            "restart": (
                "Перезапустить службу zapret?",
                "Обход DPI прервётся на несколько секунд, затем служба запустится снова.",
                "Перезапускаю службу zapret…",
            ),
        }
        title, detail, status = prompts[action]
        answer = QMessageBox.question(
            self,
            title,
            f"{detail}\n\nПродолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.append_log(f"[monitor] {status}")
        self.statusBar().showMessage(status)
        self._set_busy(True)

        def run() -> None:
            error = ""
            ok = False
            try:
                if action == "start":
                    ok = winutil.start_service()
                elif action == "stop":
                    ok = winutil.stop_service()
                else:
                    stopped = winutil.stop_service()
                    ok = stopped and winutil.start_service()
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            self.service_action_done.emit(action, ok, error)

        threading.Thread(target=run, daemon=True).start()

    def _on_service_action_done(self, action: str, ok: bool, error: str) -> None:
        labels = {
            "start": "запущена",
            "stop": "остановлена",
            "restart": "перезапущена",
        }
        self._set_busy(False)
        self.refresh_status()
        if ok:
            self.append_log(f"[monitor] Служба zapret {labels[action]}.")
            self.statusBar().showMessage(f"Служба zapret {labels[action]}.", 8000)
            self._notify(APP_TITLE, f"Служба zapret {labels[action]}.")
            return
        reason = error or "служба не перешла в нужное состояние"
        self.append_log(f"[ERROR] Не удалось выполнить действие со службой: {reason}")
        self.statusBar().showMessage("Готово")
        logging_setup.get_logger().error(
            "Service action %s failed: %s", action, reason
        )
        QMessageBox.warning(
            self,
            "Служба zapret",
            f"Не удалось выполнить действие: {reason}\n\n"
            "Подробности есть в журнале приложения.",
        )

    # ----------------------------------------------------------- monitor
    def check_monitor_update(self, silent: bool = False) -> None:
        """Look for a newer Zapret Monitor release on GitHub."""
        if self._monitor_check_running:
            if not silent:
                self.notice.show_message(
                    "Обновление Zapret Monitor",
                    "Проверка уже выполняется.",
                )
            return
        self._monitor_check_running = True
        self._monitor_check_silent = silent
        if not silent:
            self.statusBar().showMessage("Проверяю обновления Zapret Monitor…")

        def run() -> None:
            try:
                result = appupdate.check_for_update(core.__version__)
            except Exception as exc:  # noqa: BLE001
                result = appupdate.MonitorUpdate(
                    local=core.__version__,
                    remote="",
                    available=False,
                    error=str(exc),
                )
            self.monitor_update_ready.emit(result)

        threading.Thread(target=run, daemon=True).start()

    def _on_monitor_update_ready(self, update: appupdate.MonitorUpdate) -> None:
        self._monitor_check_running = False
        self.statusBar().clearMessage()
        logger = logging_setup.get_logger()
        if update.error:
            logger.warning("Monitor update check failed: %s", update.error)
            self.append_log(f"[monitor] Не удалось проверить обновление: {update.error}")
            self.lbl_monitor_sub.setText("не удалось проверить обновление")
            set_tone(self.lbl_monitor_sub, "error")
            self.monitor_card.hide()
            if not self._monitor_check_silent:
                self.notice.show_message(
                    "Проверка обновления Zapret Monitor",
                    update.error,
                )
            return
        self.monitor_update = update
        if not update.available:
            logger.info(
                "Проверка обновления Zapret Monitor: установлена последняя версия %s",
                update.local,
            )
            self.lbl_monitor_version.setText(update.local)
            self.lbl_monitor_sub.setText("обновлений нет")
            set_tone(self.lbl_monitor_sub, "muted")
            self.monitor_card.hide()
            self.append_log(
                f"[monitor] Zapret Monitor {update.local} обновлён до последней версии."
            )
            if not self._monitor_check_silent:
                self.notice.show_message(
                    "Обновление Zapret Monitor",
                    f"Установлена последняя версия: {update.local}.",
                )
            return
        logger.info(
            "Доступно обновление Zapret Monitor: %s → %s",
            update.local,
            update.remote_label,
        )
        self.lbl_monitor_version.setText(
            f"{update.local} → {update.remote_label}"
        )
        self.lbl_monitor_sub.setText("доступно обновление")
        set_tone(self.lbl_monitor_sub, "warning")
        self.lbl_monitor_offer.setText(
            f"Доступна версия Zapret Monitor {update.remote_label}. "
            f"Установлена {update.local}."
        )
        self.monitor_card.show()
        self.append_log(
            f"[monitor] Доступна новая версия Zapret Monitor: "
            f"{update.local} → {update.remote_label}"
        )
        if self.cfg.get("monitor_notified_version") != update.remote:
            self.cfg["monitor_notified_version"] = update.remote
            config.save_config(self.cfg)
            self._notify(
                "Доступно обновление Zapret Monitor",
                f"{update.local} → {update.remote_label}. "
                "Кнопка «Обновить Zapret Monitor» есть на главном экране.",
            )
        if not self._monitor_check_silent:
            self._prompt_monitor_update(update)

    def _offer_monitor_update(self) -> None:
        update = getattr(self, "monitor_update", None)
        if update is not None and update.available:
            self._prompt_monitor_update(update)
        else:
            self.check_monitor_update(silent=False)
    def _prompt_monitor_update(self, update: appupdate.MonitorUpdate) -> None:
        if update.release is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Обновление Zapret Monitor")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            f"Вышла версия {update.remote_label}.\n"
            f"Установлена {update.local}."
        )
        box.setInformativeText(
            "Можно скачать установщик и обновить приложение. "
            "Во время установки Zapret Monitor закроется, служба zapret продолжит работу."
        )
        install_button = box.addButton(
            "Скачать и установить", QMessageBox.ButtonRole.AcceptRole
        )
        page_button = box.addButton(
            "Страница релиза", QMessageBox.ButtonRole.ActionRole
        )
        box.addButton("Позже", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is install_button:
            self._download_monitor_update(update)
        elif clicked is page_button:
            self._open_release_page(update)

    def _open_release_page(self, update: appupdate.MonitorUpdate) -> None:
        if update.release is None:
            return
        try:
            appupdate.open_release(update.release)
        except OSError as exc:
            QMessageBox.warning(self, "Страница релиза", str(exc))

    def _download_monitor_update(self, update: appupdate.MonitorUpdate) -> None:
        if self._monitor_download_running:
            return
        release = update.release
        if release is None or release.setup is None:
            QMessageBox.information(
                self,
                "Обновление Zapret Monitor",
                "В этом релизе нет файла ZapretMonitorSetup.exe. "
                "Откройте страницу релиза и скачайте установщик вручную.",
            )
            self._open_release_page(update)
            return
        if not getattr(sys, "frozen", False):
            QMessageBox.information(
                self,
                "Обновление Zapret Monitor",
                "Приложение запущено из исходников. Скачайте установщик "
                "со страницы релиза.",
            )
            self._open_release_page(update)
            return
        self._monitor_download_running = True
        self.statusBar().showMessage("Скачиваю установщик Zapret Monitor…")
        self.append_log(
            f"[monitor] Скачиваю установщик {update.remote_label}…"
        )
        destination = Path(tempfile.gettempdir()) / "ZapretMonitorUpdate"

        def run() -> None:
            error = ""
            path: Path | None = None
            try:
                path = appupdate.download_setup(release, destination)
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            self.monitor_download_done.emit(path, error)

        threading.Thread(target=run, daemon=True).start()

    def _on_monitor_download_done(self, path: Path | None, error: str) -> None:
        self._monitor_download_running = False
        self.statusBar().clearMessage()
        if error or path is None:
            self.append_log(f"[ERROR] Установщик не скачан: {error}")
            logging_setup.get_logger().error("Monitor setup download failed: %s", error)
            QMessageBox.warning(
                self,
                "Обновление Zapret Monitor",
                f"Не удалось скачать установщик:\n{error}\n\n"
                "Можно скачать его со страницы релиза вручную.",
            )
            return
        self.append_log(f"[monitor] Установщик скачан: {path}")
        answer = QMessageBox.question(
            self,
            "Обновление Zapret Monitor",
            "Установщик скачан и проверен.\n\n"
            "Закрыть Zapret Monitor и запустить установку? "
            "Служба zapret останется работать.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            winutil.open_folder(path.parent)
            return
        try:
            appupdate.schedule_install(
                path,
                winutil.app_dir(),
                self.root,
                pid=os.getpid(),
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Обновление Zapret Monitor",
                f"Не удалось запустить установщик:\n{exc}",
            )
            return
        self._quit()

    def _open_log(self) -> None:
        try:
            logging_setup.open_log()
        except OSError as exc:
            QMessageBox.warning(self, "Журнал", f"Не удалось открыть журнал:\n{exc}")

    def _copy_diagnostics(self) -> None:
        text = self._diagnostics_text()
        QApplication.clipboard().setText(text)
        self.notice.show_message(
            "Диагностика",
            "Сведения скопированы в буфер обмена.",
        )
        self.append_log("[monitor] Диагностика скопирована в буфер обмена.")

    def _diagnostics_text(self) -> str:
        state_label = winutil.SERVICE_LABELS.get(self.service_state, self.service_state)
        lines = [
            f"Zapret Monitor {core.__version__}",
            f"Windows: {platform.platform()}",
            f"Python: {sys.version.split()[0]}",
            f"Папка zapret: {self.root}",
            f"Версия zapret: {self.local_version}",
            f"Стратегия: {self.strategy or 'не определена'}",
            f"Служба: {state_label}",
            f"winws: {'работает' if self.winws else 'не найден'}",
            f"Тема: {self.cfg.get('theme', 'dark')}",
            f"Журнал: {logging_setup.log_path()}",
            "",
            "Последние строки журнала:",
            logging_setup.tail(80) or "(журнал пуст)",
        ]
        return "\n".join(lines)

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
            self._set_tray_state(RED)
            return

        try:
            file_version = versions.local_version(self.root)
        except versions.VersionError:
            self.local_version = "?"
        else:
            self.local_version = versions.installed_version(
                self.root,
                str(self.cfg.get("installed_release_tag") or ""),
                file_version=file_version,
            )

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
        if self.update_info and self.update_info.available:
            self.lbl_version.setText(
                f"{self.local_version} → {self.update_info.remote_label}"
            )
            self.lbl_version_sub.setText(
                "доступно обновление"
                + (" (pre-release)" if self.update_info.remote_is_prerelease else "")
            )
            set_tone(self.lbl_version_sub, "warning")
        else:
            self.lbl_version.setText(self.local_version)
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

        self._set_tray_state(tray_color)
        tooltip = (
            f"{APP_TITLE}\nВерсия: {self.local_version}\n"
            f"Стратегия: {self.strategy or '—'}\nСлужба: {state_label}"
        )
        if self.update_info and self.update_info.available:
            tooltip += f"\nДоступно обновление: {self.update_info.remote_label}"
        self.tray.setToolTip(tooltip)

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

        def work(log, cancel):
            listmerge.resolve(self.root, rel, use_incoming)

        self._start_task("Сохранение решения по списку", work,
                         lambda _result: self.notice.show_message(
                             "Решение сохранено",
                             f"{rel}: {'принята версия обновления' if use_incoming else 'оставлена ваша версия'}.\n"
                             "Для применения изменённых списков выберите текущую стратегию и нажмите «Сделать текущей». "
                             "Остальные спорные файлы — «Ещё… → Изменения списков…».", duration=0),
                         cancellable=False)

    def _open_usage(self) -> None:
        dialog = UsageDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _open_environment(self) -> None:
        dialog = EnvironmentDialog(self.root, self)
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
                "Нажмите «Проверить обновление zapret», чтобы установить.",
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
            + "1. Остановим службу и установим новую версию. Обычные списки объединим с вашими правками; "
            "hosts и IPSet заменим версиями из обновления (включая режим IPSet). "
            + ("Также загрузим свежие hosts и IPSet, обновим блок zapret в системном hosts.\n"
               if self.cfg.get("refresh_network_lists", True) else "Блок системного hosts не меняется.\n")
            + (
                "2. Проверим все стратегии (несколько минут).\n"
                if self.cfg.get("full_check_after_update", True)
                else "2. Проверим текущую стратегию.\n"
            )
            + "3. Вернём службу в прежнее состояние.\n\n"
            "Резервная копия не создаётся, автоматического отката нет. "
            "Если проверка не пройдёт, новая версия останется установленной, "
            "а служба будет возвращена в прежнее состояние, если это возможно. "
            "Во время операции обход DPI будет временно выключен. "
            "Не закрывайте приложение до завершения.\n\n"
            "Продолжить?",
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
        full_check = bool(self.cfg.get("full_check_after_update", True))
        self._save_ui_state()
        self._watch_epoch = getattr(self, "_watch_epoch", 0) + 1
        self._update_active = True

        def work(log, cancel):
            data = safeupdate.update(
                self.root, info.remote, strategy=old_strategy, full_check=full_check,
                run_tests=self._run_tests, log=log, cancel=cancel,
                phase=self.operation_phase.emit,
                refresh_network_lists=bool(self.cfg.get("refresh_network_lists", True)),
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
        info = data.get("info")
        outcome = data.get("outcome")
        error = data.get("error")
        if error:
            self.update_info = None
            self._repair_attempted = False
            if outcome is not None and info is not None:
                # Files were installed, so remember the new release tag even
                # though the checks failed; otherwise it would be offered again.
                self.cfg["notified_version"] = ""
                release_tag = (info.release.tag if info.release is not None else "") or info.remote
                if release_tag:
                    self.cfg["installed_release_tag"] = release_tag
                self.cfg["last_update_iso"] = datetime.now().isoformat(timespec="seconds")
                config.save_config(self.cfg)
            self.refresh_status()
            if outcome is None:
                text = (
                    "Обновление не завершено. Новая версия могла установиться частично.\n"
                    f"\nПричина: {error}\n"
                    "Проверьте версию и состояние службы на вкладке «Обзор»."
                )
            else:
                text = (
                    "Новая версия установлена, но проверка не прошла.\n"
                    f"\nПричина: {error}\n"
                    "Резервная копия не создавалась, поэтому прежняя версия не возвращается. "
                    "Служба возвращена в прежнее состояние, если это удалось. "
                    "Проверьте доступность сайтов или выберите другую стратегию."
                )
            QMessageBox.warning(
                self,
                "Обновление не проверено" if outcome is not None else "Обновление не выполнено",
                text,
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
            lines.append(f"Требуют решения: {len(conflicts)} списков. Ваша версия сохранена. Откройте «Ещё… → Изменения списков…».")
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

        self._begin_check_log("Быстрая проверка")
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
        self._append_overview_log(
            f"[monitor] Итог: {name} — {score.ok}/{score.total} ({percent:.0f}%)."
        )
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

        self._begin_check_log("Полная проверка")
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
        self._append_overview_log(
            "[monitor] Полная проверка завершена. " + (" | ".join(lines) or "Нет данных.")
        )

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
        if getattr(self, "_update_active", False):
            event.ignore()
            QMessageBox.warning(self, "Дождитесь завершения", "Идёт обновление. Не закрывайте приложение до результата.")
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
        if hasattr(self, "_monitor_timer"):
            self._monitor_timer.stop()
        if self._watch_timer is not None:
            self._watch_timer.stop()
        self._shutdown_worker()
        self._stop_gif()
        self.tray.hide()
        event.accept()
        QApplication.quit()

