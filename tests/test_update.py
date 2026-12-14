"""Update regression tests with temporary files and mocked Windows APIs."""

import io
import os
import stat
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform != "win32":
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))

from core import config, maintenance, paths, results, safeupdate, testrunner, updater


class UpdateFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp/opencode" if Path("/tmp/opencode").is_dir() else None)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / "zapret"
        self.root.mkdir()
        self.data = base / "monitor"
        self.data.mkdir()
        self.hosts = base / "hosts"
        self.hosts.write_text(
            "127.0.0.1 localhost\n"
            + maintenance.HOSTS_BEGIN + "\n1.1.1.1 old.site\n" + maintenance.HOSTS_END + "\n",
            encoding="utf-8",
        )
        for item in (
            patch.object(maintenance, "HOSTS_PATH", self.hosts),
            patch.object(maintenance, "EXTRA_HOSTS_FILE", self.data / "hosts-extra.txt"),
            patch.object(maintenance, "flush_dns"),
        ):
            item.start()
            self.addCleanup(item.stop)
        for name, value in {
            "DATA_DIR": self.data,
            "ASSETS_DIR": self.data / "assets",
            "LOG_DIR": self.data / "logs",
            "CONFIG_FILE": self.data / "config.json",
            "HISTORY_FILE": self.data / "history.json",
        }.items():
            item = patch.object(config, name, value)
            item.start()
            self.addCleanup(item.stop)
        self.write("service.bat", b"old service")
        self.write("general (ALT1).bat", b"old strategy")
        self.write("lists/list-general-user.txt", b"my.site\r\n")
        self.write("bin/winws.exe", b"old binary")
        self.write(".git/HEAD", b"keep metadata")
        self.write("utils/test results/test.txt", b"keep results")
        self.write("debug.log", b"keep log")
        config.save_config(dict(config.DEFAULTS, zapret_dir=str(self.root), theme="light"))
        (self.data / "hosts-extra.txt").write_bytes(b"1.2.3.4 custom.site\r\n")
        config.ASSETS_DIR.mkdir(exist_ok=True)
        (config.ASSETS_DIR / "icon.png").write_bytes(b"custom icon")

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


class SafeUpdateTests(UpdateFixture):
    def setUp(self):
        super().setUp()
        self.running = True
        self.installed = "general (ALT1)"
        mocks = {
            "service_state": lambda: "RUNNING" if self.running else "STOPPED",
            "stop_service": self.stop,
            "start_service": self.start,
            "winws_running": lambda: self.running,
            "kill_winws": lambda: None,
            "stop_driver": lambda: False,
            "start_driver": lambda: True,
            "installed_strategy": lambda: self.installed,
            # Never touch the real Windows service from unit tests.
            "service_binary_missing": lambda *args, **kwargs: False,
            "service_needs_reinstall": lambda *args, **kwargs: False,
        }
        for name, func in mocks.items():
            item = patch.object(safeupdate.winutil, name, side_effect=func)
            item.start()
            self.addCleanup(item.stop)
        self.cancel = threading.Event()
        self.phases = []
        self.run = testrunner.TestRun(
            results.TestResult(
                self.root / "result.txt",
                best="general (ALT1)",
                scores={"general (ALT1)": results.StrategyScore(ok=5, fail=1)},
            ),
            exit_code=0,
        )
        self.check = Mock(return_value=self.run)
        item = patch.object(updater, "update_files", side_effect=self.apply_update)
        self.update_files = item.start()
        self.addCleanup(item.stop)

    def stop(self):
        self.running = False
        return True

    def start(self):
        self.running = True
        return True

    def apply_update(self, root, target, **kwargs):
        self.write("service.bat", b"new service")
        self.write("bin/new.exe", b"new")
        return updater.UpdateOutcome("zip", target)

    def update(self, full_check=False, **kwargs):
        return safeupdate.update(
            self.root, "v2", strategy=self.installed, full_check=full_check,
            run_tests=self.check, log=Mock(), cancel=self.cancel,
            phase=self.phases.append, **kwargs,
        )

    def test_applies_update_checks_and_restarts_service(self):
        data = self.update()
        self.assertIsNone(data["error"])
        self.assertEqual(data["outcome"].mode, "zip")
        self.assertTrue(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")
        self.assertTrue((self.root / "bin/new.exe").exists())
        self.assertEqual(self.check.call_args.args[2:4], ("select", [self.installed]))
        self.assertEqual(len(self.phases), 3)
        self.assertFalse((self.data / "backups").exists())

    def test_online_hosts_ipset_updated_before_strategy_test(self):
        def download(url):
            return "2.2.2.2 new.site" if url == maintenance.HOSTS_URL else "10.0.0.0/8\n192.0.2.0/24\n"

        def check(*args, **kwargs):
            self.assertIn("new.site", maintenance.read_hosts())
            self.assertIn("custom.site", maintenance.read_hosts())
            self.assertIn("10.0.0.0/8", (self.root / "lists/ipset-all.txt").read_text())
            return self.run

        self.check.side_effect = check
        with patch.object(maintenance, "_download_text", side_effect=download):
            data = self.update(refresh_network_lists=True)
        self.assertIsNone(data["error"])
        self.assertTrue(data["network_lists_refreshed"])
        self.assertTrue(data["hosts_checked"])
        self.assertEqual(data["hosts_state"], "current")
        self.assertEqual(len(self.phases), 4)

    def test_update_without_refresh_reports_actual_hosts_state(self):
        data = self.update(refresh_network_lists=False)
        self.assertFalse(data["network_lists_refreshed"])
        self.assertFalse(data["hosts_checked"])
        self.assertEqual(data["hosts_state"], "current")

    def test_hosts_write_clears_read_only_attribute(self):
        os.chmod(self.hosts, stat.S_IREAD)
        self.assertFalse(maintenance.hosts_writable())
        with patch.object(maintenance, "_run") as run:
            maintenance.apply_hosts("2.2.2.2 new.site")
        run.assert_not_called()
        self.assertIn("new.site", maintenance.read_hosts())
        self.assertTrue(maintenance.hosts_writable())

    def test_hosts_write_reports_missing_rights_without_admin(self):
        with patch.object(maintenance, "_repair_hosts_access", return_value=False), \
             patch.object(maintenance.winutil, "is_admin", return_value=False), \
             patch.object(Path, "write_bytes", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(maintenance.HostsPermissionError):
                maintenance.apply_hosts("2.2.2.2 new.site")

    def test_hosts_write_reports_blocking_software_when_admin(self):
        with patch.object(maintenance, "_repair_hosts_access", return_value=False), \
             patch.object(maintenance.winutil, "is_admin", return_value=True), \
             patch.object(Path, "write_bytes", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(maintenance.MaintenanceError) as ctx:
                maintenance.apply_hosts("2.2.2.2 new.site")
        self.assertNotIsInstance(ctx.exception, maintenance.HostsPermissionError)
        self.assertIn("антивирус", str(ctx.exception))

    def test_failed_test_keeps_new_version_and_resumes_service(self):
        old_hosts = maintenance.snapshot_hosts_block()
        self.write("lists/ipset-all.txt", b"old ipset")
        self.run.result = None
        with patch.object(
            maintenance, "_download_text",
            side_effect=["2.2.2.2 new.site", "10.0.0.0/8\n192.0.2.0/24"],
        ):
            data = self.update(refresh_network_lists=True)
        self.assertIsNotNone(data["error"])
        self.assertIn("Проверка", data["error"])
        self.assertTrue(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")
        self.assertNotEqual(maintenance.snapshot_hosts_block(), old_hosts)

    def test_online_download_failure_keeps_installed_files(self):
        with patch.object(
            maintenance, "fetch_hosts",
            side_effect=maintenance.MaintenanceError("network failed"),
        ):
            data = self.update(refresh_network_lists=True)
        self.assertIsNotNone(data["error"])
        self.assertIsNotNone(data["outcome"])
        self.assertTrue(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")

    def test_rollback_restores_old_bytes_and_drops_new_files(self):
        kept = self.root / "service.bat"
        added = self.root / "bin" / "new.exe"
        added.parent.mkdir(exist_ok=True)
        kept.write_bytes(b"new service")
        added.write_bytes(b"new binary")
        updater._rollback_files([(kept, b"old service"), (added, None)])
        self.assertEqual(kept.read_bytes(), b"old service")
        self.assertFalse(added.exists())

    def test_file_update_error_reports_and_resumes_service(self):
        self.update_files.side_effect = updater.UpdaterError("download failed")
        data = self.update()
        self.assertIn("download failed", data["error"])
        self.assertIsNone(data["outcome"])
        self.assertTrue(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")

    def test_missing_current_strategy_reports_error_without_rollback(self):
        def missing(*args, **kwargs):
            outcome = self.apply_update(*args, **kwargs)
            (self.root / f"{self.installed}.bat").unlink()
            return outcome

        self.update_files.side_effect = missing
        data = self.update()
        self.assertIn("отсутствует", data["error"])
        self.assertFalse(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")
        self.check.assert_not_called()

    def test_failed_service_start_reports_error(self):
        with patch.object(safeupdate.winutil, "start_service", return_value=False):
            data = self.update()
        self.assertIn("Служба не восстановлена", data["error"])
        self.assertFalse(self.running)

    def test_cancellation_after_update_keeps_files(self):
        def cancel(*args, **kwargs):
            outcome = self.apply_update(*args, **kwargs)
            self.cancel.set()
            return outcome

        self.update_files.side_effect = cancel
        data = self.update()
        self.assertIn("отменено", data["error"])
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")
        self.assertTrue(self.running)

    def test_backup_restore_api_is_gone(self):
        self.assertFalse(hasattr(updater, "make_backup"))
        self.assertFalse(hasattr(updater, "restore_backup"))
        self.assertFalse(hasattr(safeupdate, "manual_restore"))
        self.assertFalse(hasattr(safeupdate, "restore_point"))
        self.assertFalse(hasattr(config, "BACKUP_DIR"))
        self.assertNotIn("cleanup_update_backup", config.DEFAULTS)

    def test_preservation_covers_control_flags_not_upstream_ipsets(self):
        self.write("utils/game_filter.enabled", b"enabled")
        self.write("utils/youtube_ws.enabled", b"mode=ws-disorder")
        self.write("lists/ipset-all.txt", b"old ipset")
        snapshot = updater._snapshot_preserved(self.root)
        self.write("utils/game_filter.enabled", b"changed")
        self.write("utils/youtube_ws.enabled", b"mode=disabled")
        self.write("lists/ipset-all.txt", b"new ipset")
        updater._restore_preserved(self.root, snapshot)
        self.assertEqual((self.root / "utils/game_filter.enabled").read_bytes(), b"enabled")
        self.assertEqual(
            (self.root / "utils/youtube_ws.enabled").read_bytes(),
            b"mode=ws-disorder",
        )
        self.assertEqual((self.root / "lists/ipset-all.txt").read_bytes(), b"new ipset")


class WinUtilTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows shell API")
    def test_run_elevated_reports_shell_result(self):
        from core import winutil

        with patch.object(
            winutil.ctypes.windll.shell32, "ShellExecuteW", return_value=42
        ):
            self.assertTrue(winutil.run_elevated("notepad.exe", [r"C:\hosts"]))
        with patch.object(
            winutil.ctypes.windll.shell32, "ShellExecuteW", return_value=5
        ):
            self.assertFalse(winutil.run_elevated("notepad.exe", [r"C:\hosts"]))


class PathSafetyTests(unittest.TestCase):
    def test_traversal_and_windows_paths_rejected(self):
        for name in (
            "../escape", "C:/escape", "zapret/../../escape", "zapret/a\\b",
            "zapret/CON.txt", "zapret/a. ",
        ):
            self.assertFalse(paths.safe_name(name), name)
        self.assertTrue(paths.safe_name("lists/list-general.txt"))

    def test_archive_members_are_checked_before_extraction(self):
        destination = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(destination, ignore_errors=True))
        for name in ("../escape", "C:/escape", "folder/../../escape", "folder/CON.txt"):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                archive.writestr(name, b"bad")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive, self.assertRaises(updater.UpdaterError):
                updater._extract_zip(archive, destination)


if __name__ == "__main__":
    unittest.main()
