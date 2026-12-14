"""Service/binary handling: upstream 2.x renamed winws.exe to winws2.exe."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))

from PySide6.QtWidgets import QMessageBox
from core import config, testrunner, versions, winutil
from ui.main_window import MainWindow


class ServiceBinaryTests(unittest.TestCase):
    def test_quoted_image_path(self):
        image = '"C:\\zapret\\bin\\winws2.exe" --wf-tcp 80,443'
        with patch.object(winutil, "service_image_path", return_value=image):
            self.assertEqual(
                winutil.service_binary(), Path(r"C:\zapret\bin\winws2.exe")
            )

    def test_unquoted_image_path(self):
        image = r"C:\zapret\bin\winws.exe --wf-tcp 80,443"
        with patch.object(winutil, "service_image_path", return_value=image):
            self.assertEqual(winutil.service_binary(), Path(r"C:\zapret\bin\winws.exe"))

    def test_unquoted_image_path_with_spaces(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "zapret tools" / "bin"
            folder.mkdir(parents=True)
            exe = folder / "winws2.exe"
            exe.write_bytes(b"binary")
            with patch.object(
                winutil, "service_image_path", return_value=f"{exe} --wf-tcp 80"
            ):
                self.assertEqual(winutil.service_binary(), exe)

    def test_missing_image_path(self):
        with patch.object(winutil, "service_image_path", return_value=None):
            self.assertIsNone(winutil.service_binary())

    def test_absent_service_is_not_broken(self):
        with patch.object(winutil, "service_state", return_value="ABSENT"):
            self.assertFalse(winutil.service_binary_missing())

    def test_binary_present_is_not_broken(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "winws2.exe"
            exe.write_bytes(b"binary")
            with patch.object(winutil, "service_state", return_value="STOPPED"), patch.object(
                winutil, "service_image_path", return_value=f'"{exe}" --wf-tcp 80'
            ):
                self.assertFalse(winutil.service_binary_missing())

    def test_stale_binary_path_is_broken(self):
        # This is exactly the live failure: a 1.x service keeps pointing at
        # bin\winws.exe after a 2.x update removed that file.
        with tempfile.TemporaryDirectory() as temp, patch.object(
            winutil, "service_state", return_value="STOPPED"
        ), patch.object(
            winutil, "service_binary", return_value=Path(temp) / "winws.exe"
        ):
            self.assertTrue(winutil.service_binary_missing())

    def test_candidate_prefers_new_binary_name(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bin").mkdir()
            (root / "bin" / "winws.exe").write_bytes(b"old")
            self.assertEqual(
                winutil.service_candidate_binary(root), root / "bin" / "winws.exe"
            )
            (root / "bin" / "winws2.exe").write_bytes(b"new")
            self.assertEqual(
                winutil.service_candidate_binary(root), root / "bin" / "winws2.exe"
            )

    def test_reinstall_needed_when_binary_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bin").mkdir()
            (root / "bin" / "winws2.exe").write_bytes(b"new")
            with patch.object(winutil, "service_state", return_value="STOPPED"), patch.object(
                winutil,
                "service_image_path",
                return_value='"C:\\zapret\\bin\\winws.exe" --wf-tcp 80',
            ):
                self.assertTrue(winutil.service_needs_reinstall(root))

    def test_reinstall_needed_when_service_runs_old_binary(self):
        # A ZIP update cannot delete bin\winws.exe, so the 1.x service would
        # keep running it with the old command line unless it is reinstalled.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bin").mkdir()
            old = root / "bin" / "winws.exe"
            old.write_bytes(b"old")
            (root / "bin" / "winws2.exe").write_bytes(b"new")
            with patch.object(winutil, "service_state", return_value="RUNNING"), patch.object(
                winutil, "service_image_path", return_value=f'"{old}" --wf-tcp 80'
            ):
                self.assertTrue(winutil.service_needs_reinstall(root))

    def test_nothing_to_do_when_service_matches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bin").mkdir()
            exe = root / "bin" / "winws2.exe"
            exe.write_bytes(b"new")
            with patch.object(winutil, "service_state", return_value="RUNNING"), patch.object(
                winutil, "service_image_path", return_value=f'"{exe}" --wf-tcp 80'
            ):
                self.assertFalse(winutil.service_needs_reinstall(root))

    def test_nothing_to_do_without_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(winutil, "service_state", return_value="STOPPED"):
                self.assertFalse(winutil.service_needs_reinstall(Path(temp)))

    def test_absent_service_never_needs_reinstall(self):
        with patch.object(winutil, "service_state", return_value="ABSENT"):
            self.assertFalse(winutil.service_needs_reinstall(Path(r"C:\zapret")))


class FakeWindow:
    """Just the attributes ``_repair_service_binary`` touches."""

    def __init__(self, admin=True, strategy="general (ALT1)"):
        self.admin = admin
        self.strategy = strategy
        self.root = Path(r"C:\zapret")
        self._repair_attempted = False


class ServiceRepairTests(unittest.TestCase):
    def test_repair_reinstalls_strategy_once(self):
        window = FakeWindow()
        calls = []

        def install(root, name, log):
            calls.append((root, name))

        with patch.object(
            winutil, "service_needs_reinstall", return_value=True
        ), patch.object(
            winutil,
            "service_binary",
            return_value=Path(r"C:\zapret\bin\winws.exe"),
        ), patch.object(testrunner, "install_strategy", side_effect=install):
            note = MainWindow._repair_service_binary(window)
            again = MainWindow._repair_service_binary(window)

        self.assertIn("winws.exe", note)
        self.assertEqual(again, "")
        self.assertEqual(calls, [(window.root, "general (ALT1)")])

    def test_repair_skipped_without_admin(self):
        window = FakeWindow(admin=False)
        with patch.object(winutil, "service_needs_reinstall") as needs, patch.object(
            testrunner, "install_strategy"
        ) as install:
            self.assertEqual(MainWindow._repair_service_binary(window), "")
        needs.assert_not_called()
        install.assert_not_called()

    def test_repair_skipped_without_strategy(self):
        window = FakeWindow(strategy="")
        with patch.object(winutil, "service_needs_reinstall") as needs, patch.object(
            testrunner, "install_strategy"
        ) as install:
            self.assertEqual(MainWindow._repair_service_binary(window), "")
        needs.assert_not_called()
        install.assert_not_called()

    def test_repair_reports_failure(self):
        window = FakeWindow()
        with patch.object(
            winutil, "service_needs_reinstall", return_value=True
        ), patch.object(
            winutil, "service_binary", return_value=None
        ), patch.object(
            testrunner, "install_strategy", side_effect=RuntimeError("boom")
        ):
            note = MainWindow._repair_service_binary(window)
        self.assertIn("boom", note)
        self.assertIn("не удалось", note)


class UpdateTagBookkeepingTests(unittest.TestCase):
    """The recorded release tag must follow the files actually on disk."""

    def _window(self, tag):
        window = FakeWindow()
        window.cfg = {"installed_release_tag": tag}
        window.update_info = object()
        window._repair_attempted = True
        window.refresh_status = lambda *args, **kwargs: None
        window._store_installed_release = (
            lambda new_tag: MainWindow._store_installed_release(window, new_tag)
        )
        return window

    def test_failed_check_with_installed_files_records_new_tag(self):
        window = self._window("1.10.4")
        data = {
            "error": "Проверка не удалась",
            "outcome": types.SimpleNamespace(mode="zip", version="2.0.0-rc2", list_conflicts=[]),
            "info": versions.UpdateInfo("1.10.4", "2.0.0-rc2", True),
        }
        with patch.object(QMessageBox, "warning"), patch.object(
            config, "save_config"
        ) as save, patch.object(versions, "local_version", return_value="1.10.4"):
            MainWindow._update_finished(window, data)
        self.assertEqual(window.cfg["installed_release_tag"], "2.0.0-rc2")
        self.assertEqual(window.cfg["installed_release_file_version"], "1.10.4")
        save.assert_called()

    def test_failed_update_before_install_keeps_previous_tag(self):
        window = self._window("1.10.4")
        data = {
            "error": "Не удалось остановить службу",
            "outcome": None,
            "info": versions.UpdateInfo("1.10.4", "2.0.0-rc2", True),
        }
        with patch.object(QMessageBox, "warning"), patch.object(
            config, "save_config"
        ) as save:
            MainWindow._update_finished(window, data)
        self.assertEqual(window.cfg["installed_release_tag"], "1.10.4")
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
