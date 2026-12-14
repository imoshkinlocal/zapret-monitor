"""UI regression tests with no service, network or user-config operations.

Run: QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
Optional: ZAPRET_UI_SCREENSHOTS=/path/to/output saves rendered test windows.
"""

import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform != "win32":
    # Only the Windows process sampler loads DLLs at import time. Do not change
    # production Windows modules just to render widgets on Linux CI.
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))
    sys.modules.setdefault("core.sysmon", types.ModuleType("core.sysmon"))

import core
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QTimer, Qt
from PySide6.QtGui import QAction, QColor, QPalette, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSystemTrayIcon,
)
from core import (
    appupdate,
    config,
    listmerge,
    logging_setup,
    maintenance,
    results,
    safeupdate,
    strategies,
    versions,
    winutil,
)
from ui import state as ui_state
from ui.color_wheel import AccentSwatches, ColorWheel
from ui.envcheck import EnvironmentDialog
from ui.hosts_preview import HostsPreviewDialog
from ui.listmerge import ListChangesDialog
from ui.lists_dialog import ListsDialog
from ui.main_window import MainWindow
from ui.maintenance_dialog import MaintenanceDialog
from ui.settings_dialog import SettingsDialog
from ui.strategy_help import StrategyHelpDialog
from ui.theme import COLORS, apply_theme, build_colors, contrast_ratio, theme_colors
from ui.usage import UsageDialog


class PreviewWindow(MainWindow):
    """Build real widgets but never start workers, timers or the service watcher."""

    def __init__(self, root):
        QMainWindow.__init__(self)
        self.admin = True
        self.cfg = dict(config.DEFAULTS, zapret_dir=str(root))
        self.root = root
        self.local_version = "v1.0"
        self.strategy = "general (ALT1)"
        self.service_state = "RUNNING"
        self.winws = True
        self.movie = None
        self.update_info = None
        self.worker = None
        self._cancellable = False
        self._build_ui()
        self.theme_manager = QApplication.instance()._zapret_theme_manager
        self.theme_manager.changed.connect(self._theme_changed)
        self.tray = QSystemTrayIcon(self)
        self._reload_history()
        self._apply_status_view()
        self._refresh_strategy_table()
        self._refresh_schedule_label()
        self._set_busy(False)
        self.resize(1060, 760)

    def closeEvent(self, event):
        self._stop_gif()
        event.accept()


class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])
        apply_theme(cls.qt)

    def setUp(self):
        apply_theme(self.qt, "dark", scale=100, tint=100)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "service.bat").write_text("rem test fixture", encoding="utf-8")
        now = datetime.now()
        self.names = ["general (ALT1)", "general (ALT2)", "general (ALT3)"]
        for name in self.names:
            (self.root / f"{name}.bat").write_text(
                "rem fixture --dpi-desync=fake,multisplit --dpi-desync-split-pos=1\n",
                encoding="utf-8",
            )
        self.history = [{
            "ts": (now + timedelta(seconds=1)).isoformat(), "version": "v1.0",
            "strategy": self.names[0], "ok": 23, "total": 25, "health": .92,
            "mode": "quick", "verdict": "OK",
        }]
        self.snapshots = {
            self.names[0]: results.StrategySnapshot(
                results.StrategyScore(ok=23, fail=2), now + timedelta(seconds=1), self.root / "results.txt"
            ),
            self.names[1]: results.StrategySnapshot(
                results.StrategyScore(ok=25), now - timedelta(days=1), self.root / "old.txt"
            ),
        }
        patches = [
            patch.object(config, "load_history", side_effect=lambda: self.history),
            # Never let a test run rewrite the real user config or history.
            patch.object(config, "save_config"),
            patch.object(config, "append_history"),
            patch.object(strategies, "strategy_names", return_value=self.names),
            patch.object(results, "latest_snapshots", side_effect=lambda *a: self.snapshots),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.window = PreviewWindow(self.root)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def tearDown(self):
        # Dispose hidden dialogs while Qt is still alive, not at interpreter exit.
        self.doCleanups()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_overview_and_activity_are_separate(self):
        self.assertEqual(self.window.tabs.count(), 3)
        self.assertIsInstance(self.window.tabs.widget(0), QScrollArea)
        self.assertTrue(self.window.tabs.widget(2).isAncestorOf(self.window.log))
        self.assertIn("92%", self.window.lbl_last_result.text())
        self.assertIn("202", self.window.lbl_last_result_sub.text())

    def test_empty_results(self):
        self.history.clear()
        self.window._reload_history()
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertFalse(self.window.lbl_history_empty.isHidden())
        self.assertTrue(self.window.result_bar.isHidden())
        self.assertEqual(self.window.lbl_last_result.text(), "Нет результатов")

    def test_historical_result_is_marked_stale(self):
        entry = dict(self.history[0], version="v0.9")
        self.window._update_result_summary(entry)
        self.assertIn("устарели", self.window.lbl_last_result_sub.text())
        self.assertEqual(self.window.result_bar.property("tone"), "muted")
        entry = dict(self.history[0], ts=(datetime.now() - timedelta(days=2)).isoformat())
        self.window._update_result_summary(entry)
        self.assertIn("устарели", self.window.lbl_last_result_sub.text())

    def test_result_sorting_is_numeric_and_selection_survives_refresh(self):
        table = self.window.strat_table
        table.sortItems(1, Qt.SortOrder.DescendingOrder)
        self.assertEqual(table.item(0, 0).text(), self.names[1])
        self.assertEqual(table.item(1, 0).text(), self.names[0])
        table.selectRow(0)
        self.window._refresh_strategy_table()
        self.assertEqual(self.window._selected_strategy_name(), self.names[1])
        self.assertEqual(table.item(0, 0).text(), self.names[1])

    def test_statuses_are_independent(self):
        self.window.strategy = self.names[1]
        self.window._refresh_strategy_table()
        table = self.window.strat_table
        for row in range(table.rowCount()):
            if table.item(row, 0).text() == self.names[1]:
                self.assertEqual(
                    table.item(row, 3).data(Qt.ItemDataRole.UserRole),
                    ["Текущая", "Лучшая", "Устарело"],
                )

    def test_operation_visible_on_every_tab(self):
        self.window._cancellable = True
        self.window._set_busy(True)
        self.window._set_test_progress(8, 22)
        self.window.tabs.setCurrentIndex(1)
        self.assertFalse(self.window.operation.isHidden())
        self.assertFalse(self.window.btn_cancel.isHidden())
        self.assertEqual(self.window.progress.value(), 36)
        self.assertFalse(self.window.btn_full.isEnabled())
        self.window._set_busy(False)
        self.assertTrue(self.window.operation.isHidden())
        self.assertTrue(self.window.btn_full.isEnabled())

    def test_update_offer_buttons_are_disabled_while_updating(self):
        self.window.local_version = "1.10.4"
        self.window.update_info = versions.UpdateInfo(
            local="1.10.4", remote="2.0.0", available=True
        )
        self.window._apply_status_view()
        self.window._update_active = True
        self.window._set_busy(True)
        self.assertFalse(self.window.btn_zapret_offer.isEnabled())
        self.assertFalse(self.window.btn_monitor_offer.isEnabled())
        self.assertEqual(
            self.window.btn_zapret_offer.text(), "Обновляется…"
        )
        self.window._update_active = False
        self.window._set_busy(False)
        self.assertTrue(self.window.btn_zapret_offer.isEnabled())
        self.assertTrue(self.window.btn_monitor_offer.isEnabled())
        self.assertEqual(
            self.window.btn_zapret_offer.text(), "Обновить zapret"
        )

    def test_monitor_download_disables_offer_button(self):
        release = appupdate.MonitorRelease(
            tag="v1.3.0",
            html_url="https://example.invalid/v1.3.0",
            setup=appupdate.SetupAsset(
                name=appupdate.SETUP_NAME,
                url="https://example.invalid/setup.exe",
            ),
        )
        update = appupdate.MonitorUpdate(
            local="1.2.1", remote="1.3.0", available=True, release=release
        )
        self.window._monitor_download_running = False
        with patch.object(sys, "frozen", True, create=True), patch(
            "ui.main_window.threading.Thread"
        ) as thread:
            self.window._download_monitor_update(update)
        self.assertFalse(self.window.btn_monitor_offer.isEnabled())
        self.assertEqual(
            self.window.btn_monitor_offer.text(), "Скачивается…"
        )
        thread.return_value.start.assert_called_once()
        with patch.object(QMessageBox, "warning"):
            self.window._on_monitor_download_done(None, "network")
        self.assertTrue(self.window.btn_monitor_offer.isEnabled())
        self.assertEqual(
            self.window.btn_monitor_offer.text(), "Обновить Zapret Monitor"
        )

    def test_read_only_mode(self):
        self.window.admin = False
        self.window._set_busy(False)
        self.assertFalse(self.window.btn_quick.isEnabled())
        self.assertFalse(self.window.btn_strat_switch.isEnabled())
        self.assertTrue(self.window.btn_check.isEnabled())

    def test_missing_folder_has_actionable_state(self):
        self.window.root = self.root / "does-not-exist"
        with patch.object(winutil, "service_state") as service:
            self.window.refresh_status()
        service.assert_not_called()
        self.assertIn("Укажите папку", self.window.lbl_service.text())
        self.assertTrue(self.window.result_bar.isHidden())

    def test_disable_strategy_confirmation_and_worker(self):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No), \
             patch.object(self.window, "_start_task") as task:
            self.window.disable_strategy()
            task.assert_not_called()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.window, "_start_task") as task:
            self.window.disable_strategy()
        work = task.call_args.args[1]
        with patch.object(winutil, "stop_service", return_value=True) as stop, \
             patch.object(winutil, "winws_running", side_effect=[True, False]), \
             patch.object(winutil, "kill_winws") as kill:
            work(lambda text: None, None)
            stop.assert_called_once()
            kill.assert_called_once()
        with patch.object(winutil, "stop_service", return_value=False), \
             patch.object(winutil, "kill_winws") as kill:
            with self.assertRaises(RuntimeError):
                work(lambda text: None, None)
            kill.assert_not_called()

    def test_disable_button_state_and_watcher_during_stop(self):
        self.window.strat_table.setCurrentCell(-1, -1)
        self.window._update_strategy_actions()
        self.assertTrue(self.window.btn_strat_disable.isEnabled())
        self.window._set_busy(True)
        self.assertFalse(self.window.btn_strat_disable.isEnabled())
        self.window._quitting = False
        self.window._watch_expected_running = True
        self.window.worker = object()
        with patch.object(self.window, "_start_watch_restart") as restart:
            self.window._on_watch_result("STOPPED", False)
            restart.assert_not_called()
        self.window.worker = None
        self.window.service_state = "STOPPED"
        self.window.winws = False
        self.window._watch_expected_running = False
        self.window._set_busy(False)
        self.assertFalse(self.window.btn_strat_disable.isEnabled())
        self.window._watch_epoch = 1
        self.window._on_watch_result("RUNNING", True, 0)
        self.assertFalse(self.window._watch_expected_running)
        self.assertEqual(self.window.service_state, "STOPPED")
        with patch.object(self.window, "_start_watch_restart") as restart:
            self.window._on_watch_result("STOPPED", False)
            restart.assert_not_called()
        self.window.admin = False
        self.window.service_state = "RUNNING"
        self.window._update_strategy_actions()
        self.assertFalse(self.window.btn_strat_disable.isEnabled())

    def test_guidance_and_busy_controls(self):
        self.window._update_guidance()
        self.assertIn("Быстрая проверка", self.window.lbl_next_step.text())
        self.window.strategy = ""
        self.window._update_guidance()
        self.assertIn("Первый запуск", self.window.lbl_next_step.text())
        self.window._set_busy(True)
        self.assertFalse(self.window.btn_list_changes.isEnabled())
        self.window._set_busy(False)
        self.window.admin = False
        self.window._set_busy(False)
        self.assertFalse(self.window.btn_list_changes.isEnabled())

    def test_log_keeps_check_lines_without_overview_copy(self):
        self.assertIsInstance(self.window.btn_list_changes, QAction)
        self.window.append_log("[monitor] тестовая строка")
        self.assertIn("тестовая строка", self.window.log.toPlainText())
        self.assertFalse(hasattr(self.window, "overview_log"))

    def test_version_label_shows_installed_build(self):
        self.window.local_version = "2.0.0-rc2"
        self.window.update_info = None
        self.window._apply_status_view()
        self.assertEqual(self.window.lbl_version.text(), "2.0.0-rc2")
        self.assertNotIn("1.10.4", self.window.lbl_version.text())

    def test_tray_icon_keeps_custom_picture_and_state_badge(self):
        from ui.constants import GREEN
        from ui.icons import make_tray_icon

        path = self.root / "tray.png"
        pixmap = QPixmap(64, 64)
        pixmap.fill(QColor("#1e90ff"))
        self.assertTrue(pixmap.save(str(path)))

        image = make_tray_icon(GREEN, path).pixmap(64, 64).toImage()
        picture = image.pixelColor(12, 32)
        self.assertGreater(picture.blue(), picture.red())
        badge = image.pixelColor(50, 50)
        self.assertGreater(badge.green(), badge.blue())

    def test_window_tray_uses_custom_icon_when_configured(self):
        from ui.constants import GREEN

        path = self.root / "tray_custom.png"
        pixmap = QPixmap(64, 64)
        pixmap.fill(QColor("#1e90ff"))
        self.assertTrue(pixmap.save(str(path)))

        self.window.cfg["custom_tray_icon"] = str(path)
        self.window._set_tray_state(GREEN)
        image = self.window.tray.icon().pixmap(64, 64).toImage()
        picture = image.pixelColor(12, 32)
        self.assertGreater(picture.blue(), picture.red())
        badge = image.pixelColor(50, 50)
        self.assertGreater(badge.green(), badge.blue())

    def test_custom_tray_icon_is_copied_to_assets(self):
        path = self.root / "tray_source.png"
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor("#1e90ff"))
        self.assertTrue(pixmap.save(str(path)))

        assets = self.root / "assets"
        self.window.cfg["custom_tray_icon"] = str(path)
        with patch.object(config, "ASSETS_DIR", assets):
            self.window._import_custom_assets()
        destination = assets / "tray.png"
        self.assertTrue(destination.is_file())
        self.assertEqual(self.window.cfg["custom_tray_icon"], str(destination))

    def test_settings_round_trip_custom_tray_icon(self):
        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        path = self.root / "tray.png"
        dialog.tray_icon_edit.setText(str(path))
        self.assertEqual(
            dialog.result_settings()["custom_tray_icon"], str(path)
        )

    def test_tray_exit_asks_and_stops_running_service(self):
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ) as ask, patch.object(
            winutil, "service_state", return_value="RUNNING"
        ), patch.object(
            winutil, "stop_service", return_value=True
        ) as stop, patch.object(
            self.window, "_show_window"
        ), patch.object(
            self.window, "_quit"
        ) as quit_app:
            self.window._quit_from_tray()
        ask.assert_called_once()
        stop.assert_called_once()
        quit_app.assert_called_once()

    def test_tray_exit_cancel_keeps_app_and_service(self):
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.No
        ), patch.object(
            winutil, "service_state", return_value="RUNNING"
        ), patch.object(
            winutil, "stop_service"
        ) as stop, patch.object(
            self.window, "_show_window"
        ), patch.object(
            self.window, "_quit"
        ) as quit_app:
            self.window._quit_from_tray()
        stop.assert_not_called()
        quit_app.assert_not_called()

    def test_tray_exit_failed_stop_keeps_app_open(self):
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ), patch.object(QMessageBox, "warning") as warning, patch.object(
            winutil, "service_state", return_value="RUNNING"
        ), patch.object(
            winutil, "stop_service", return_value=False
        ), patch.object(
            self.window, "_show_window"
        ), patch.object(
            self.window, "_quit"
        ) as quit_app:
            self.window._quit_from_tray()
        warning.assert_called_once()
        quit_app.assert_not_called()

    def test_update_error_is_not_reported_as_success(self):
        with patch.object(QMessageBox, "warning") as warning, \
             patch.object(self.window, "refresh_status"), \
             patch.object(config, "save_config") as save:
            self.window._update_finished({
                "error": "Проверка не удалась",
                "outcome": types.SimpleNamespace(mode="zip", version="v2", list_conflicts=[]),
                "info": versions.UpdateInfo("v1", "v2", True),
            })
        warning.assert_called_once()
        text = warning.call_args.args[2]
        self.assertIn("Новая версия установлена", text)
        self.assertIn("не прошла", text)
        self.assertNotIn("Копия", text)
        save.assert_called()

    def test_update_not_started_is_reported_without_backup_hint(self):
        with patch.object(QMessageBox, "warning") as warning, \
             patch.object(self.window, "refresh_status"):
            self.window._update_finished({
                "error": "Не удалось остановить службу",
                "outcome": None,
                "info": versions.UpdateInfo("v1", "v2", True),
            })
        text = warning.call_args.args[2]
        self.assertIn("не завершено", text)
        self.assertNotIn("Копия", text)

    def test_usage_dialog_renders_in_both_themes(self):
        for mode in ("dark", "light"):
            apply_theme(self.qt, mode)
            dialog = UsageDialog(self.window)
            dialog.show()
            self.qt.processEvents()
            self.assertFalse(dialog.grab().isNull())
            output = os.environ.get("ZAPRET_UI_SCREENSHOTS")
            if output:
                Path(output).mkdir(parents=True, exist_ok=True)
                dialog.grab().save(str(Path(output) / f"{mode}-usage.png"))
            dialog.close()
            dialog.deleteLater()

    def test_list_changes_dialog_shows_diff_without_changing_files(self):
        folder = self.root / "lists"
        folder.mkdir()
        path = folder / "list-general.txt"
        path.write_bytes(b"local.example\n")
        state = {"version": 1, "files": {"lists/list-general.txt": {
            "base": None, "pending": listmerge.encode(b"upstream.example\n"),
            "reason": "Нет подтверждённой исходной версии списка",
        }}}
        for mode in ("light", "dark"):
            apply_theme(self.qt, mode)
            dialog = ListChangesDialog(self.root, state, self.window)
            dialog.show()
            self.qt.processEvents()
            self.assertIn("local.example", dialog.local.toPlainText())
            self.assertIn("+upstream.example", dialog.diff.toPlainText())
            output = os.environ.get("ZAPRET_UI_SCREENSHOTS")
            if output:
                Path(output).mkdir(parents=True, exist_ok=True)
                dialog.grab().save(str(Path(output) / f"{mode}-list-changes.png"))
            dialog.reject()
            dialog.deleteLater()
            self.assertEqual(path.read_bytes(), b"local.example\n")

    def test_update_passes_mandatory_check_and_phase_callback(self):
        self.window.cfg["full_check_after_update"] = False
        with patch.object(self.window, "_save_ui_state"), \
             patch.object(self.window, "_start_task") as task:
            self.window.start_update(versions.UpdateInfo("v1", "v2", True))
        self.assertFalse(task.call_args.kwargs["cancellable"])
        with patch.object(safeupdate, "update", return_value={}) as update:
            data = task.call_args.args[1](lambda text: None, None)
        self.assertEqual(data["info"].remote, "v2")
        self.assertFalse(update.call_args.kwargs["full_check"])
        self.assertTrue(update.call_args.kwargs["refresh_network_lists"])
        self.assertEqual(update.call_args.kwargs["run_tests"], self.window._run_tests)
        self.assertNotIn("cleanup_backup", update.call_args.kwargs)
        self.window._update_active = False

    def test_update_options_round_trip(self):
        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.refresh_network_lists.isChecked())
        dialog.refresh_network_lists.setChecked(False)
        data = dialog.result_settings()
        self.assertFalse(data["refresh_network_lists"])
        self.assertNotIn("cleanup_update_backup", data)
        dialog.reject()

    def test_success_notice_has_no_backup_mentions(self):
        result = results.TestResult(Path("fixture.txt"), best=self.names[0],
                                    scores={self.names[0]: results.StrategyScore(ok=10)})
        data = {
            "info": versions.UpdateInfo("v1", "v2", True),
            "run": types.SimpleNamespace(result=result), "full_check": False,
            "old_strategy": self.names[0], "old_exists": True, "was_running": True,
            "network_lists_refreshed": True,
            "outcome": types.SimpleNamespace(mode="zip", version="v2", list_conflicts=[]),
        }
        with patch.object(config, "save_config"), patch.object(self.window, "refresh_status"), \
             patch.object(self.window, "_record"), patch.object(self.window, "_maybe_switch"):
            self.window._update_finished(data)
        text = self.window.notice.text.text()
        self.assertIn("Проверка доступности выполнена", text)
        self.assertNotIn("Резервная", text)
        self.assertNotIn("Восстановить", text)
        self.assertNotIn("копи", text.lower())

    def test_update_report_does_not_claim_hosts_when_option_is_off(self):
        result = results.TestResult(Path("fixture.txt"), best=self.names[0],
                                    scores={self.names[0]: results.StrategyScore(ok=10)})
        data = {
            "info": versions.UpdateInfo("v1", "v2", True),
            "run": types.SimpleNamespace(result=result), "full_check": False,
            "old_strategy": self.names[0], "old_exists": True, "was_running": True,
            "network_lists_refreshed": False,
            "hosts_state": "missing",
            "outcome": types.SimpleNamespace(mode="zip", version="v2", list_conflicts=[]),
        }
        with patch.object(config, "save_config"), patch.object(self.window, "refresh_status"), \
             patch.object(self.window, "_record"), patch.object(self.window, "_maybe_switch"):
            self.window._update_finished(data)
        text = self.window.notice.text.text()
        self.assertIn("Системный hosts не менялся", text)
        self.assertIn("Блока zapret в hosts нет", text)
        self.assertNotIn("обновлён и проверен", text)

    def test_double_click_opens_help_without_switching_service(self):
        with patch("ui.main_window.StrategyHelpDialog") as dialog_type:
            dialog = dialog_type.return_value
            dialog.list.count.return_value = len(self.names)
            dialog.list.item.side_effect = lambda row: types.SimpleNamespace(text=lambda: self.names[row])
            with patch.object(self.window, "switch_selected_strategy") as switch:
                self.window.strat_table.doubleClicked.emit(self.window.strat_table.model().index(0, 0))
            switch.assert_not_called()
            dialog.exec.assert_called_once()
            dialog.list.setCurrentRow.assert_called_once_with(0)

    def test_schedule_summary_shows_disabled_state(self):
        self.window.cfg["schedule_enabled"] = False
        self.window._refresh_schedule_label()
        self.assertIn("отключены", self.window.lbl_schedule.text())

    def test_settings_round_trip_and_service_dependencies(self):
        cfg = dict(config.DEFAULTS, quick_check_hours=7, watch_service=False, custom_gif="custom.gif")
        dialog = SettingsDialog(cfg)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.result_settings(), cfg)
        self.assertEqual(dialog.tabs.count(), 6)
        for index in range(6):
            self.assertIsInstance(dialog.tabs.widget(index), QScrollArea)
        self.assertFalse(dialog.watch_seconds.isEnabled())
        dialog.watch_enabled.setChecked(True)
        self.assertTrue(dialog.watch_seconds.isEnabled())
        dialog.quick_hours.setValue(9)
        self.assertEqual(dialog.result_settings()["quick_check_hours"], 9)

    def test_settings_child_dialogs_are_imported(self):
        from ui import settings_dialog as module

        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.path_edit.setText(str(self.root))
        handlers = (
            ("ListsDialog", dialog._open_lists),
            ("MaintenanceDialog", dialog._open_maintenance),
            ("StrategyHelpDialog", dialog._open_strategy_help),
        )
        for name, handler in handlers:
            with patch.object(module, name) as child:
                handler()
            child.assert_called_once()
            self.assertEqual(child.call_args.args[0], str(self.root))

    def test_render_all_pages(self):
        output = os.environ.get("ZAPRET_UI_SCREENSHOTS")
        if output:
            Path(output).mkdir(parents=True, exist_ok=True)
        self.window.show()
        for index in range(3):
            self.window.tabs.setCurrentIndex(index)
            self.qt.processEvents()
            image = self.window.grab()
            self.assertFalse(image.isNull())
            if output:
                self.assertTrue(image.save(str(Path(output) / f"main-{index}.png")))
        self.window.resize(900, 640)
        self.window.tabs.setCurrentIndex(0)
        self.window._cancellable = True
        self.window._set_busy(True)
        self.window.lbl_operation.setText("Проверка стратегий · обход DPI временно приостановлен")
        self.window._set_test_progress(8, 22)
        self.qt.processEvents()
        if output:
            self.window.grab().save(str(Path(output) / "operation.png"))
        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        dialog.show()
        for index in range(dialog.tabs.count()):
            dialog.tabs.setCurrentIndex(index)
            self.qt.processEvents()
            self.assertFalse(dialog.grab().isNull())
            if output:
                dialog.grab().save(str(Path(output) / f"settings-{index}.png"))
        dialog.close()
        dialog.deleteLater()

    def test_strategy_filters_search_and_clear_hidden_selection(self):
        table = self.window.strat_table
        self.window.strategy_filter.setCurrentIndex(self.window.strategy_filter.findData("stale"))
        visible = [table.item(row, 0).text() for row in range(table.rowCount()) if not table.isRowHidden(row)]
        self.assertEqual(visible, [self.names[1]])
        self.assertEqual(table.currentRow(), -1)
        self.assertFalse(self.window.btn_strat_switch.isEnabled())
        self.window.strategy_search.setText("alt3")
        self.assertFalse(self.window.lbl_strategy_empty.isHidden())
        self.window.strategy_filter.setCurrentIndex(self.window.strategy_filter.findData("untested"))
        self.assertTrue(table.isRowHidden(0))
        self.assertEqual(self.window.strategy_filters.count.text(), "1 из 3")
        self.window.strategy_search.clear()
        self.window.strategy_filter.setCurrentIndex(0)
        self.assertTrue(all(not table.isRowHidden(row) for row in range(table.rowCount())))

    def test_filters_survive_sort_and_data_refresh(self):
        self.window.strategy_filter.setCurrentIndex(self.window.strategy_filter.findData("current"))
        table = self.window.strat_table
        table.sortItems(1, Qt.SortOrder.DescendingOrder)
        self.window._refresh_strategy_table()
        visible = [table.item(row, 0).text() for row in range(table.rowCount()) if not table.isRowHidden(row)]
        self.assertEqual(visible, [self.names[0]])

    def test_service_subtitle_resets_red_tone_when_winws2_is_running(self):
        with patch.object(winutil, "service_binary_missing", return_value=True), \
             patch.object(winutil, "service_binary", return_value=Path("winws.exe")):
            self.window.service_state = "STOPPED"
            self.window.winws = False
            self.window._apply_status_view()
        self.assertEqual(self.window.lbl_service_sub.property("tone"), "error")
        self.assertIn("файл отсутствует", self.window.lbl_service_sub.text())

        with patch.object(winutil, "service_binary_missing", return_value=False):
            self.window.service_state = "RUNNING"
            self.window.winws = True
            self.window.winws_exe = "winws2.exe"
            self.window._apply_status_view()
        self.assertIn("winws2.exe: работает", self.window.lbl_service_sub.text())
        self.assertEqual(self.window.lbl_service_sub.property("tone"), "success")
        self.assertEqual(self.window.lbl_service.property("tone"), "success")

    def test_service_subtitle_is_muted_when_service_is_stopped(self):
        with patch.object(winutil, "service_binary_missing", return_value=False):
            self.window.service_state = "STOPPED"
            self.window.winws = False
            self.window._apply_status_view()
        self.assertEqual(self.window.lbl_service_sub.property("tone"), "muted")
        self.assertEqual(self.window.lbl_service.property("tone"), "warning")

    def test_light_and_dark_palettes_have_live_semantic_colors(self):
        for mode in ("light", "dark"):
            apply_theme(self.qt, mode)
            self.qt.processEvents()
            self.assertEqual(self.qt.palette().color(QPalette.ColorRole.Window).name(), COLORS[mode]["bg"])
            self.assertEqual(self.window.lbl_service.property("tone"), "success")
            self.assertFalse(self.window.btn_settings.icon().isNull())
            self.assertEqual(theme_colors(), COLORS[mode])
            self.assertNotIn("@", self.qt.styleSheet())

    def test_default_dark_theme_is_red_black(self):
        dark = COLORS["dark"]
        background = QColor(dark["bg"])
        accent = QColor(dark["accent"])
        self.assertLess(background.lightness(), 40)
        self.assertGreater(accent.red(), accent.green())
        self.assertGreater(accent.red(), accent.blue())
        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        self.addCleanup(dialog.deleteLater)
        index = dialog.theme_combo.findData("dark")
        self.assertEqual(dialog.theme_combo.itemText(index), "Тёмная")

    def test_accent_text_stays_readable_across_wheel_colors(self):
        import colorsys

        for mode in ("dark", "light"):
            for hue in range(0, 360, 15):
                for saturation in (0.25, 0.6, 0.95):
                    for lightness in (0.2, 0.45, 0.7):
                        red, green, blue = colorsys.hls_to_rgb(hue / 360, lightness, saturation)
                        accent = "#{:02x}{:02x}{:02x}".format(
                            round(red * 255), round(green * 255), round(blue * 255)
                        )
                        colors = build_colors(mode, accent)
                        self.assertGreaterEqual(
                            contrast_ratio(colors["accent"], colors["accent_text"]), 4.5,
                            (mode, accent),
                        )

    def test_custom_accent_tints_theme_and_keeps_text_readable(self):
        manager = apply_theme(self.qt, "dark", "#2fbf71")
        colors = theme_colors()
        self.assertEqual(colors["accent"], "#2fbf71")
        self.assertNotEqual(colors["bg"], COLORS["dark"]["bg"])
        self.assertGreaterEqual(
            contrast_ratio(colors["accent"], colors["accent_text"]), 4.5
        )
        self.assertGreaterEqual(contrast_ratio(colors["text"], colors["bg"]), 7.0)
        manager.set_accent("")
        self.assertEqual(theme_colors(), COLORS["dark"])

    def test_accent_wheel_preview_save_and_cancel(self):
        dialog = SettingsDialog(
            dict(config.DEFAULTS, accent_color="#2fbf71"), self.window
        )
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(theme_colors()["accent"], "#2fbf71")
        self.assertTrue(theme_colors()["accent"])
        dialog.color_wheel.set_color("#7a5cff", emit=True)
        self.assertEqual(dialog.result_settings()["accent_color"], "#7a5cff")
        self.assertEqual(
            theme_colors()["accent"], build_colors("dark", "#7a5cff")["accent"]
        )
        dialog.reject()
        self.assertEqual(theme_colors()["accent"], "#2fbf71")
        self.assertEqual(dialog.result_settings()["accent_color"], "#2fbf71")

    def test_accent_wheel_keyboard_changes_hue(self):
        wheel = ColorWheel("#c22633")
        self.addCleanup(wheel.deleteLater)
        start = wheel.color().hue()
        QTest.keyClick(wheel, Qt.Key.Key_Right)
        self.assertNotEqual(wheel.color().hue(), start)
        self.assertEqual(wheel.accessibleName(), "Круг выбора акцентного цвета")

    def test_accent_wheel_click_picks_color_at_point(self):
        wheel = ColorWheel("#c22633")
        self.addCleanup(wheel.deleteLater)
        wheel.resize(160, 160)
        emitted = []
        wheel.colorChanged.connect(emitted.append)
        QTest.mouseClick(wheel, Qt.MouseButton.LeftButton, pos=QPoint(152, 80))
        self.assertTrue(emitted)
        self.assertGreater(wheel.color().saturationF(), 0.9)

    def test_accent_swatches_pick_and_track(self):
        swatches = AccentSwatches("#2fbf71")
        self.addCleanup(swatches.deleteLater)
        self.assertEqual(swatches.current_index(), 2)
        picked = []
        swatches.colorPicked.connect(picked.append)
        QTest.mouseClick(swatches, Qt.MouseButton.LeftButton, pos=QPoint(14, 13))
        self.assertEqual(picked, ["#c22633"])
        self.assertEqual(swatches.current_index(), 0)
        swatches.set_current("#7a5cff")
        self.assertEqual(swatches.current_index(), 5)
        QTest.keyClick(swatches, Qt.Key.Key_Left)
        QTest.keyClick(swatches, Qt.Key.Key_Return)
        self.assertEqual(picked[-1], "#2563bf")

    def test_ui_scale_changes_font_and_qss(self):
        apply_theme(self.qt, "dark", scale=125)
        self.addCleanup(apply_theme, self.qt, "dark", scale=100, tint=100)
        self.assertAlmostEqual(self.qt.font().pointSizeF(), 12.5)
        self.assertIn("font-size: 18px", self.qt.styleSheet())
        apply_theme(self.qt, "dark", scale=100)
        self.assertIn("font-size: 14px", self.qt.styleSheet())

    def test_tint_strength_zero_keeps_base_surfaces(self):
        neutral = build_colors("dark", "#2fbf71", 0.0)
        self.assertEqual(neutral["bg"], COLORS["dark"]["bg"])
        self.assertEqual(neutral["selection"], COLORS["dark"]["selection"])
        self.assertEqual(neutral["accent"], "#2fbf71")
        tinted = build_colors("dark", "#2fbf71", 1.0)
        self.assertNotEqual(tinted["bg"], COLORS["dark"]["bg"])

    def test_scale_and_tint_preview_cancel_and_save(self):
        dialog = SettingsDialog(
            dict(config.DEFAULTS, ui_scale=115, tint_strength=40), self.window
        )
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(self.qt._zapret_theme_manager.scale, 115)
        self.assertEqual(self.qt._zapret_theme_manager.tint, 40)
        self.assertEqual(dialog.tint_value.text(), "40 %")
        dialog.scale_spin.setValue(130)
        dialog.tint_slider.setValue(0)
        settings = dialog.result_settings()
        self.assertEqual(settings["ui_scale"], 130)
        self.assertEqual(settings["tint_strength"], 0)
        dialog.reject()
        self.assertEqual(self.qt._zapret_theme_manager.scale, 115)
        self.assertEqual(self.qt._zapret_theme_manager.tint, 40)

    def test_appearance_defaults(self):
        self.assertEqual(config.DEFAULTS["ui_scale"], 100)
        self.assertEqual(config.DEFAULTS["tint_strength"], 100)

    def test_status_bar_shows_app_version(self):
        self.assertEqual(
            self.window.lbl_app_version.text(),
            f"Zapret Monitor {core.__version__}",
        )

    def test_strategy_help_reads_winws2_lua_flags(self):
        path = self.root / "general (ALT4).bat"
        path.write_text(
            "--lua-desync=fake:blob=tls_google:tls_mod=rnd,sni=ya.ru:"
            "tcp_ts=-600000:ip_id=zero:repeats=6\n"
            "--lua-desync=multisplit:pos=1,sld+1:seqovl=620\n",
            encoding="utf-8",
        )
        dialog = StrategyHelpDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        row = next(
            index
            for index in range(dialog.list.count())
            if dialog.list.item(index).text() == "general (ALT4)"
        )
        dialog.list.setCurrentRow(row)
        text = dialog.text.toPlainText()
        for label in ("Приёмы", "Подменяет", "Маскировка"):
            self.assertIn(label, text)
        self.assertIn("фейковый пакет", text)
        self.assertIn("дробление TLS", text)
        self.assertIn("TCP timestamp", text)

    def test_system_theme_tracks_changes_and_explicit_theme_ignores_them(self):
        manager = apply_theme(self.qt, "system")
        original_scheme = manager._scheme
        self.addCleanup(setattr, manager, "_scheme", original_scheme)
        manager._system_changed(Qt.ColorScheme.Light)
        self.assertEqual(theme_colors(), COLORS["light"])
        manager._system_changed(Qt.ColorScheme.Dark)
        self.assertEqual(theme_colors(), COLORS["dark"])
        manager.set_mode("light")
        manager._system_changed(Qt.ColorScheme.Dark)
        self.assertEqual(theme_colors(), COLORS["light"])
        manager.set_mode("invalid")
        self.assertEqual(manager.mode, "dark")

    def test_theme_preview_cancel_and_save(self):
        dialog = SettingsDialog(dict(config.DEFAULTS), self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("light"))
        self.assertEqual(theme_colors(), COLORS["light"])
        dialog.reject()
        self.assertEqual(theme_colors(), COLORS["dark"])
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("system"))
        self.assertEqual(dialog.result_settings()["theme"], "system")
        dialog.accept()
        self.assertEqual(self.qt._zapret_theme_manager.mode, "system")

    def test_layout_round_trip_and_invalid_state(self):
        self.window.resize(720, 520)
        self.window.strat_table.setColumnWidth(1, 220)
        self.window.strat_table.sortItems(1, Qt.SortOrder.DescendingOrder)
        self.window.strategy_filter.setCurrentIndex(self.window.strategy_filter.findData("untested"))
        self.window.tabs.setCurrentIndex(2)
        saved = ui_state.capture(self.window)
        self.window.strat_table.setColumnWidth(1, 160)
        self.window.strat_table.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.window.strategy_filter.setCurrentIndex(0)
        self.window.tabs.setCurrentIndex(0)
        ui_state.restore(self.window, saved)
        self.assertEqual(self.window.strat_table.columnWidth(1), 220)
        self.assertEqual(self.window.strat_table.horizontalHeader().sortIndicatorSection(), 1)
        self.assertEqual(self.window.strat_table.horizontalHeader().sortIndicatorOrder(), Qt.SortOrder.DescendingOrder)
        self.assertEqual(self.window.tabs.currentIndex(), 2)
        self.assertEqual(self.window.strategy_filter.currentData(), "untested")
        for state in (None, [], "broken", {"version": 1, "geometry": "!!!", "tab": -1}, {"version": 999}):
            ui_state.restore(self.window, state)
        self.assertTrue(ui_state.decode("not base64").isEmpty())

    def test_layout_save_does_not_replace_operational_settings(self):
        self.window.cfg["quick_check_hours"] = 9
        with patch.object(config, "save_config") as save:
            self.window._save_ui_state()
        self.assertEqual(save.call_args.args[0]["quick_check_hours"], 9)
        self.assertEqual(save.call_args.args[0]["ui_state"]["version"], 1)

    def test_real_window_startup_restores_theme_and_layout_without_services(self):
        self.window.strat_table.setColumnWidth(1, 230)
        cfg = dict(config.DEFAULTS, zapret_dir=str(self.root), theme="light",
                   ui_state=ui_state.capture(self.window))
        with patch.object(config, "load_config", return_value=cfg), \
             patch.object(MainWindow, "_build_tray", lambda window: setattr(window, "tray", QSystemTrayIcon(window))), \
             patch.object(MainWindow, "_setup_timer"), \
             patch.object(MainWindow, "_setup_scheduler"), \
             patch.object(MainWindow, "_setup_watcher"), \
             patch.object(winutil, "installed_strategy", return_value=self.names[0]), \
             patch.object(winutil, "service_state", return_value="RUNNING"), \
             patch.object(winutil, "winws_running", return_value=True), \
             patch.object(MainWindow, "_schedule_startup_checks") as schedule, \
             patch.object(QTimer, "singleShot"):
            window = MainWindow(admin=True)
        schedule.assert_called_once_with()
        self.assertEqual(theme_colors(), COLORS["light"])
        self.assertEqual(window.strat_table.columnWidth(1), 230)
        self.qt.aboutToQuit.disconnect(window._save_ui_state)
        window._stop_gif()
        window.deleteLater()

    def test_list_editor_preserves_unsaved_changes_on_cancel(self):
        folder = self.root / "lists"
        folder.mkdir()
        file = folder / "list-general-user.txt"
        file.write_text("example.org\n", encoding="utf-8")
        dialog = ListsDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.editor.setPlainText("changed.example\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            dialog.reject()
        self.assertTrue(dialog._dirty)
        self.assertEqual(file.read_text(encoding="utf-8"), "example.org\n")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            dialog.reject()
        self.assertEqual(file.read_text(encoding="utf-8"), "changed.example\n")
        self.assertFalse(dialog._dirty)

    def test_success_notice_does_not_block_or_steal_focus(self):
        self.window.show()
        self.window.tabs.setCurrentIndex(1)
        self.window.strategy_search.setFocus()
        self.qt.processEvents()
        with patch.object(QMessageBox, "information") as message:
            self.window.notice.show_message("Готово", "<b>буквальный текст</b>", duration=0)
            self.qt.processEvents()
        message.assert_not_called()
        self.assertFalse(self.window.notice.isHidden())
        self.assertIn("<b>", self.window.notice.text.text())
        self.assertEqual(self.qt.focusWidget(), self.window.strategy_search)
        self.assertFalse(self.window.notice.timer.isActive())
        self.window.notice.show_message("Готово", "Обновлено", duration=5000)
        self.assertTrue(self.window.notice.timer.isActive())
        self.window.notice.dismiss()
        self.assertTrue(self.window.notice.isHidden())
        self.assertFalse(self.window.notice.timer.isActive())

    def test_actual_success_handlers_use_notices_but_degradation_is_a_dialog(self):
        with patch.object(self.window, "refresh_status"), \
             patch.object(self.window, "_record"), \
             patch.object(self.window, "_mark_quick_done"), \
             patch.object(QMessageBox, "information") as info, \
             patch.object(QMessageBox, "warning") as warning:
            self.window._update_checked(versions.UpdateInfo("v1", "v1", False), silent=False)
            self.assertIn("Обновлений нет", self.window.notice.text.text())
            self.window._quick_finished({
                "run": types.SimpleNamespace(result=None), "name": self.names[0],
                "score": results.StrategyScore(ok=23, fail=2),
            })
            self.assertIn("Быстрая проверка", self.window.notice.text.text())
            info.assert_not_called()
            warning.assert_not_called()
            self.window._quick_finished({
                "run": types.SimpleNamespace(result=None), "name": self.names[0],
                "score": results.StrategyScore(ok=2, fail=23),
            })
            warning.assert_called_once()

    def test_auxiliary_windows_render_in_both_themes(self):
        (self.root / "lists").mkdir()
        (self.root / "lists" / "list-general-user.txt").write_text("example.org\n", encoding="utf-8")
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialogs = [ListsDialog(str(self.root), self.window),
                       StrategyHelpDialog(str(self.root), self.window),
                       MaintenanceDialog(str(self.root), self.window)]
            maintenance_dialog = dialogs[2]
            maintenance_dialog._diagnostic_report = [("ok", "Служба работает"), ("warn", "Проверить hosts")]
            for mode in ("light", "dark"):
                apply_theme(self.qt, mode)
                for index, dialog in enumerate(dialogs):
                    dialog.show()
                    self.qt.processEvents()
                    self.assertFalse(dialog.grab().isNull())
                    output = os.environ.get("ZAPRET_UI_SCREENSHOTS")
                    if output:
                        Path(output).mkdir(parents=True, exist_ok=True)
                        dialog.grab().save(str(Path(output) / f"{mode}-dialog-{index}.png"))
                for index in range(maintenance_dialog.tabs.count()):
                    maintenance_dialog.tabs.setCurrentIndex(index)
                    self.qt.processEvents()
                    self.assertIsInstance(maintenance_dialog.tabs.widget(index), QScrollArea)
                    if output:
                        maintenance_dialog.grab().save(str(Path(output) / f"{mode}-maintenance-{index}.png"))
                settings = SettingsDialog(dict(config.DEFAULTS, theme=mode), self.window)
                settings.show()
                for index in range(settings.tabs.count()):
                    settings.tabs.setCurrentIndex(index)
                    self.qt.processEvents()
                    if output:
                        settings.grab().save(str(Path(output) / f"{mode}-settings-{index}.png"))
                settings.close()
                settings.deleteLater()
                self.window.show()
                for index in range(3):
                    self.window.tabs.setCurrentIndex(index)
                    self.qt.processEvents()
                    if output:
                        self.window.grab().save(str(Path(output) / f"{mode}-main-{index}.png"))
            for dialog in dialogs:
                dialog.close()
                dialog.deleteLater()

    def test_startup_checks_cover_zapret_and_monitor(self):
        scheduled = []
        with patch.object(
            QTimer,
            "singleShot",
            side_effect=lambda delay, callback: scheduled.append((delay, callback)),
        ), patch.object(self.window, "check_updates") as zapret, patch.object(
            self.window, "check_monitor_update"
        ) as monitor:
            self.window._schedule_startup_checks()
            for _delay, callback in scheduled:
                callback()
        self.assertEqual([delay for delay, _ in scheduled], [600, 4000])
        zapret.assert_called_once_with(silent=True)
        monitor.assert_called_once_with(silent=True)

    def test_overflow_menu_has_no_monitor_update_entry(self):
        menus = [
            menu
            for menu in self.window.findChildren(QMenu)
            if any(
                action.text() == "Изменения списков…"
                for action in menu.actions()
            )
        ]
        self.assertEqual(len(menus), 1)
        texts = [action.text() for action in menus[0].actions()]
        self.assertNotIn("Обновление Zapret Monitor…", texts)

    def test_monitor_update_notification_is_quiet_at_startup(self):
        release = appupdate.MonitorRelease(
            tag="v1.1.0",
            html_url="https://example.invalid/v1.1.0",
        )
        update = appupdate.MonitorUpdate(
            local="1.0.8", remote="1.1.0", available=True, release=release
        )
        self.window._monitor_check_silent = True
        with patch.object(config, "save_config"), \
             patch.object(self.window, "_notify") as notify, \
             patch.object(self.window, "notice") as notice:
            self.window._on_monitor_update_ready(update)
        notify.assert_called_once()
        notice.show_message.assert_not_called()
        self.assertEqual(self.window.monitor_update.remote, "1.1.0")
        self.assertIn("1.1.0", self.window.log.toPlainText())

    def test_manual_monitor_check_reports_latest_version(self):
        update = appupdate.MonitorUpdate(
            local="1.1.0", remote="1.1.0", available=False
        )
        self.window._monitor_check_silent = False
        with patch.object(self.window, "notice") as notice:
            self.window._on_monitor_update_ready(update)
        notice.show_message.assert_called_once()
        self.assertIn("последняя версия", notice.show_message.call_args.args[1])

    def test_monitor_update_is_offered_on_the_overview(self):
        release = appupdate.MonitorRelease(
            tag="v1.3.0",
            html_url="https://example.invalid/v1.3.0",
        )
        update = appupdate.MonitorUpdate(
            local="1.2.1", remote="1.3.0", available=True, release=release
        )
        self.window._monitor_check_silent = True
        with patch.object(config, "save_config"), \
             patch.object(self.window, "_notify"), \
             patch.object(self.window, "notice"):
            self.window._on_monitor_update_ready(update)
        self.assertFalse(self.window.monitor_card.isHidden())
        self.assertIn("1.3.0", self.window.lbl_monitor_offer.text())
        self.assertIn("1.2.1", self.window.lbl_monitor_offer.text())
        self.assertIn("1.3.0", self.window.lbl_monitor_version.text())
        self.assertEqual(
            self.window.btn_check.text(), "Проверить обновления"
        )
        self.assertFalse(hasattr(self.window, "btn_monitor_check"))

    def test_zapret_update_is_offered_on_the_overview(self):
        info = versions.UpdateInfo(
            local="1.10.4", remote="2.0.0", available=True
        )
        self.window.local_version = "1.10.4"
        self.window.update_info = info
        self.window._apply_status_view()
        self.assertFalse(self.window.zapret_card.isHidden())
        self.assertIn("2.0.0", self.window.lbl_zapret_offer.text())
        self.assertIn("1.10.4", self.window.lbl_zapret_offer.text())
        self.assertEqual(self.window.btn_zapret_offer.text(), "Обновить zapret")
        self.assertEqual(
            self.window.btn_monitor_offer.text(), "Обновить Zapret Monitor"
        )

    def test_zapret_update_button_installs_even_with_auto_update_off(self):
        info = versions.UpdateInfo(
            local="1.10.4", remote="2.0.0", available=True
        )
        self.window.update_info = info
        self.window.cfg["auto_update"] = False
        self.window._apply_status_view()
        with patch.object(
            QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as question, patch.object(self.window, "start_update") as start:
            self.window.btn_zapret_offer.click()
        question.assert_called_once()
        start.assert_called_once_with(info)

    def test_zapret_update_banner_disappears_without_update(self):
        self.window.update_info = versions.UpdateInfo(
            local="2.0.0", remote="2.0.0", available=False
        )
        self.window._apply_status_view()
        self.assertTrue(self.window.zapret_card.isHidden())

    def test_monitor_update_banner_disappears_without_update(self):
        update = appupdate.MonitorUpdate(
            local="1.3.0", remote="1.3.0", available=False
        )
        self.window._monitor_check_silent = True
        with patch.object(self.window, "notice"):
            self.window._on_monitor_update_ready(update)
        self.assertTrue(self.window.monitor_card.isHidden())
        self.assertIn("обновлений нет", self.window.lbl_monitor_sub.text())

    def test_one_button_checks_both_updates(self):
        with patch.object(self.window, "check_monitor_update") as monitor, \
             patch.object(self.window, "check_updates") as zapret:
            self.window.btn_check.click()
        monitor.assert_called_once_with(silent=False)
        zapret.assert_called_once_with(silent=False)

    def test_service_action_result_updates_log_and_tray(self):
        with patch.object(self.window, "refresh_status"), \
             patch.object(self.window, "_set_busy"), \
             patch.object(self.window, "_notify") as notify:
            self.window._on_service_action_done("stop", True, "")
        self.assertIn("остановлена", self.window.log.toPlainText())
        notify.assert_called_once()

    def test_diagnostics_text_includes_version_and_log(self):
        with patch.object(logging_setup, "tail", return_value="line one"):
            text = self.window._diagnostics_text()
        self.assertIn(core.__version__, text)
        self.assertIn(str(self.root), text)
        self.assertIn("line one", text)


    def test_hosts_permission_error_offers_elevated_restart(self):
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        error = maintenance.HostsPermissionError("Нет прав на запись hosts.")
        with patch.object(maintenance.winutil, "is_admin", return_value=False), \
             patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(maintenance.winutil, "relaunch_as_admin", return_value=True), \
             patch.object(QApplication, "quit") as quit_app, \
             patch.object(QMessageBox, "warning") as warning:
            dialog._hosts_error(error)
        quit_app.assert_called_once()
        warning.assert_not_called()

    def test_open_hosts_elevates_notepad_without_write_access(self):
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        with patch.object(maintenance, "hosts_writable", return_value=False), \
             patch.object(maintenance.winutil, "is_admin", return_value=False), \
             patch.object(maintenance.winutil, "run_elevated", return_value=True) as elevated, \
             patch("subprocess.Popen") as popen:
            dialog._open_hosts()
        elevated.assert_called_once_with("notepad.exe", [str(maintenance.HOSTS_PATH)])
        popen.assert_not_called()

    def test_environment_dialog_shows_problems_before_successes(self):
        items = [
            maintenance.CheckItem("ok", "Права администратора есть"),
            maintenance.CheckItem(
                "error", "BFE не запущен", "Без него не выйдет", "Запустите BFE"
            ),
            maintenance.CheckItem("warn", "Не найден curl", action="Установите curl"),
        ]
        with patch.object(QTimer, "singleShot"), \
             patch.object(maintenance, "environment_checks", return_value=items):
            dialog = EnvironmentDialog(str(self.root), self.window)
            dialog._run()
        self.addCleanup(dialog.deleteLater)
        body = dialog.text.toHtml()
        self.assertLess(body.index("Что не так"), body.index("Остальное в порядке"))
        self.assertIn("Запустите BFE", dialog.report_text())
        self.assertIn("[x] BFE не запущен", dialog.report_text())
        self.assertIn("ошибку", dialog.summary.text())

    def test_environment_dialog_reports_clean_state(self):
        items = [maintenance.CheckItem("ok", "Служба zapret работает")]
        with patch.object(QTimer, "singleShot"), \
             patch.object(maintenance, "environment_checks", return_value=items):
            dialog = EnvironmentDialog(str(self.root), self.window)
            dialog._run()
        self.addCleanup(dialog.deleteLater)
        self.assertIn("Всё в порядке", dialog.summary.text())
        self.assertNotIn("Что не так", dialog.text.toHtml())

    def test_hosts_preview_shows_diff_and_accepts(self):
        current = "127.0.0.1 localhost\n1.1.1.1 old.site\n"
        proposed = "127.0.0.1 localhost\n2.2.2.2 new.site\n"
        dialog = HostsPreviewDialog(current, proposed, parent=self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.before.toPlainText(), current)
        self.assertEqual(dialog.after.toPlainText(), proposed)
        self.assertIn("-1.1.1.1 old.site", dialog.diff.toPlainText())
        self.assertIn("+2.2.2.2 new.site", dialog.diff.toPlainText())
        dialog.accept_button.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_apply_hosts_waits_for_the_preview(self):
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        dialog._hosts_payload = "2.2.2.2 new.site"
        with patch.object(maintenance, "read_hosts", return_value="old\n"), \
             patch.object(maintenance, "merged_hosts_text", return_value="new\n"), \
             patch.object(maintenance, "save_extra_hosts"), \
             patch.object(maintenance, "apply_hosts") as apply_hosts, \
             patch.object(maintenance, "flush_dns"), \
             patch.object(maintenance, "hosts_state", return_value="current"), \
             patch.object(
                 HostsPreviewDialog, "exec", return_value=QDialog.DialogCode.Rejected
             ):
            dialog._apply_hosts()
        apply_hosts.assert_not_called()

        with patch.object(maintenance, "read_hosts", return_value="old\n"), \
             patch.object(maintenance, "merged_hosts_text", return_value="new\n"), \
             patch.object(maintenance, "save_extra_hosts") as save_extra, \
             patch.object(maintenance, "apply_hosts") as apply_hosts, \
             patch.object(maintenance, "flush_dns"), \
             patch.object(maintenance, "hosts_state", return_value="current"), \
             patch.object(
                 HostsPreviewDialog, "exec", return_value=QDialog.DialogCode.Accepted
             ):
            dialog._apply_hosts()
        save_extra.assert_called_once()
        apply_hosts.assert_called_once_with("2.2.2.2 new.site")

    def test_maintenance_youtube_ws_saves_selected_mode(self):
        (self.root / "service.bat").write_text(
            "set \"YoutubeWSFile=%~dp0utils\\youtube_ws.enabled\"",
            encoding="utf-8",
        )
        (self.root / "utils").mkdir()
        flag = self.root / "utils" / "youtube_ws.enabled"
        flag.write_text("mode=ws-fake\n", encoding="utf-8")
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.youtube_ws_mode.isEnabled())
        self.assertTrue(dialog.youtube_ws_save.isEnabled())
        self.assertEqual(dialog.youtube_ws_mode.currentData(), "ws-fake")
        self.assertIn("ws-fake", dialog.youtube_ws_status.text())
        index = dialog.youtube_ws_mode.findData("ws-disorder2")
        dialog.youtube_ws_mode.setCurrentIndex(index)
        with patch.object(QMessageBox, "warning") as warning:
            dialog._apply_youtube_ws()
        warning.assert_not_called()
        self.assertEqual(
            flag.read_text(encoding="utf-8").strip(), "mode=ws-disorder2"
        )
        self.assertIn("ws-disorder2", dialog.youtube_ws_status.text())
        self.assertIn("Перезапустите службу", dialog.notice.text.text())

    def test_maintenance_youtube_ws_disabled_for_old_zapret(self):
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.youtube_ws_mode.isEnabled())
        self.assertFalse(dialog.youtube_ws_save.isEnabled())
        self.assertIn("не поддерживает YouTube WS", dialog.youtube_ws_status.text())

    def test_apply_hosts_skips_unchanged_file(self):
        with patch.object(maintenance, "read_extra_hosts", return_value=""), \
             patch.object(maintenance, "hosts_state", return_value="current"):
            dialog = MaintenanceDialog(str(self.root), self.window)
        self.addCleanup(dialog.deleteLater)
        dialog._hosts_payload = "2.2.2.2 new.site"
        with patch.object(maintenance, "read_hosts", return_value="same\n"), \
             patch.object(maintenance, "merged_hosts_text", return_value="same\n"), \
             patch.object(maintenance, "apply_hosts") as apply_hosts, \
             patch.object(HostsPreviewDialog, "exec") as preview:
            dialog._apply_hosts()
        preview.assert_not_called()
        apply_hosts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
