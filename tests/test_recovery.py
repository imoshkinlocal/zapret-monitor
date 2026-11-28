"""Recovery/update regression tests: temporary files and mocked Windows APIs."""

import io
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

from core import config, recovery, results, safeupdate, testrunner, updater, maintenance


class RecoveryFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp/opencode" if Path("/tmp/opencode").is_dir() else None)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / "zapret"
        self.root.mkdir()
        self.data = base / "monitor"
        self.data.mkdir()
        self.hosts = base / "hosts"
        self.hosts.write_text("127.0.0.1 localhost\n" + maintenance.HOSTS_BEGIN + "\n1.1.1.1 old.site\n" + maintenance.HOSTS_END + "\n", encoding="utf-8")
        for item in (patch.object(maintenance, "HOSTS_PATH", self.hosts),
                     patch.object(maintenance, "EXTRA_HOSTS_FILE", self.data / "hosts-extra.txt"),
                     patch.object(maintenance, "flush_dns")):
            item.start()
            self.addCleanup(item.stop)
        for name, value in {
            "DATA_DIR": self.data, "ASSETS_DIR": self.data / "assets",
            "BACKUP_DIR": self.data / "backups", "LOG_DIR": self.data / "logs",
            "CONFIG_FILE": self.data / "config.json", "HISTORY_FILE": self.data / "history.json",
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
        self.version = patch.object(recovery.versions, "local_version", return_value="v1")
        self.version.start()
        self.addCleanup(self.version.stop)

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def snapshot(self, **kwargs):
        return recovery.create(self.root, strategy="general (ALT1)", was_running=True, **kwargs)

class RecoveryTests(RecoveryFixture):
    def test_hosts_snapshot_restores_only_zapret_block(self):
        backup = self.snapshot(capture_hosts=True)
        old = maintenance.snapshot_hosts_block()
        maintenance.apply_hosts("2.2.2.2 new.site")
        with self.hosts.open("a", encoding="utf-8") as handle:
            handle.write("3.3.3.3 unrelated.site\n")
        recovery.restore(backup, self.root, Mock())
        self.assertEqual(maintenance.snapshot_hosts_block(), old)
        self.assertIn("3.3.3.3 unrelated.site", self.hosts.read_text(encoding="utf-8"))
        self.assertNotIn("new.site", self.hosts.read_text(encoding="utf-8"))

    def test_restore_removes_new_hosts_block_if_absent_before(self):
        self.hosts.write_text("127.0.0.1 localhost\n", encoding="utf-8")
        backup = self.snapshot(capture_hosts=True)
        maintenance.apply_hosts("2.2.2.2 new.site")
        recovery.restore(backup, self.root, Mock())
        self.assertEqual(maintenance.snapshot_hosts_block(), "")
        self.assertIn("localhost", self.hosts.read_text(encoding="utf-8"))

    def test_manual_hosts_entries_are_detected_and_repaired_without_duplicates(self):
        # The user copied the upstream hosts file by hand: mappings are there,
        # but the managed markers are not. This is the state that used to be
        # reported as "updated" while the Hosts tab still asked for an update.
        remote = "2.2.2.2 new.site\n3.3.3.3 other.site"
        self.hosts.write_text(
            "127.0.0.1 localhost\n2.2.2.2   new.site\n3.3.3.3 other.site\n",
            encoding="utf-8",
        )
        self.assertEqual(maintenance.hosts_state(remote), "missing")
        self.assertTrue(maintenance.hosts_mappings_without_block(remote))

        maintenance.apply_hosts(remote)

        text = self.hosts.read_text(encoding="utf-8")
        self.assertIn("127.0.0.1 localhost", text)
        self.assertEqual(text.count("new.site"), 1)
        self.assertEqual(text.count("other.site"), 1)
        self.assertEqual(text.count(maintenance.HOSTS_BEGIN), 1)
        self.assertEqual(text.count(maintenance.HOSTS_END), 1)
        self.assertEqual(maintenance.hosts_state(remote), "current")

    def test_hosts_state_ignores_spacing_and_line_order(self):
        self.hosts.write_text(
            "127.0.0.1 localhost\n"
            + maintenance.HOSTS_BEGIN
            + "\n2.2.2.2 new.site\n1.2.3.4 custom.site\n"
            + maintenance.HOSTS_END
            + "\n",
            encoding="utf-8",
        )
        self.assertEqual(
            maintenance.hosts_state("2.2.2.2   new.site"),
            "current",
        )
        self.assertEqual(
            maintenance.hosts_state("9.9.9.9 newer.site"),
            "outdated",
        )

    def test_automatic_delete_refuses_manual_and_safety_copies(self):
        for kind in ("manual", "safety"):
            backup = self.snapshot(kind=kind)
            with self.assertRaises(recovery.RecoveryError):
                recovery.delete_update_copy(backup, self.root)
            self.assertTrue(backup.exists())

    def test_round_trip_restores_all_data_and_removes_new_release_files(self):
        backup = self.snapshot()
        saved = (self.data / "config.json").read_bytes()
        self.write("service.bat", b"new service")
        self.write("bin/new.exe", b"new release")
        self.write("lists/list-general-user.txt", b"overwritten")
        (self.data / "config.json").write_bytes(b"{}")
        (self.data / "hosts-extra.txt").unlink()
        (config.ASSETS_DIR / "icon.png").write_bytes(b"changed")
        self.write("debug.log", b"new log")
        recovery.restore(backup, self.root, Mock())
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")
        self.assertFalse((self.root / "bin/new.exe").exists())
        self.assertEqual((self.root / "lists/list-general-user.txt").read_bytes(), b"my.site\r\n")
        self.assertEqual((self.data / "config.json").read_bytes(), saved)
        self.assertEqual((self.data / "hosts-extra.txt").read_bytes(), b"1.2.3.4 custom.site\r\n")
        self.assertEqual((config.ASSETS_DIR / "icon.png").read_bytes(), b"custom icon")
        self.assertEqual((self.root / "debug.log").read_bytes(), b"new log")
        self.assertTrue((self.root / ".git/HEAD").exists())
        self.assertTrue((self.root / "utils/test results/test.txt").exists())

    def test_absent_monitor_files_are_removed_on_restore(self):
        (self.data / "hosts-extra.txt").unlink()
        backup = self.snapshot()
        (self.data / "hosts-extra.txt").write_text("new", encoding="utf-8")
        recovery.restore(backup, self.root, Mock())
        self.assertFalse((self.data / "hosts-extra.txt").exists())

    def test_wrong_root_and_corrupt_archive_do_not_change_installation(self):
        backup = self.snapshot()
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, self.root.parent / "other", Mock())
        broken = config.BACKUP_DIR / "broken.zip"
        broken.write_bytes(b"not a zip")
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(broken, self.root, Mock())
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")

    def test_corrupted_hash_is_rejected_before_changes(self):
        backup = self.snapshot()
        changed = config.BACKUP_DIR / "bad-hash.zip"
        with zipfile.ZipFile(backup) as src, zipfile.ZipFile(changed, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, b"tampered" if name == "zapret/service.bat" else src.read(name))
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(changed, self.root, Mock())
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")

    def test_traversal_and_windows_paths_rejected(self):
        for name in ("../escape", "C:/escape", "zapret/../../escape", "zapret/a\\b", "zapret/CON.txt", "zapret/a. "):
            self.assertFalse(recovery._safe_name(name), name)
        for name in ("../escape", "C:/escape", "folder/../../escape", "folder/CON.txt"):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as z:
                z.writestr(name, b"bad")
            stream.seek(0)
            with zipfile.ZipFile(stream) as z, self.assertRaises(updater.UpdaterError):
                updater._extract_zip(z, self.root)

    def test_duplicate_members_rejected(self):
        backup = self.snapshot()
        malformed = config.BACKUP_DIR / "duplicates.zip"
        with zipfile.ZipFile(backup) as src, zipfile.ZipFile(malformed, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, src.read(name))
            dst.writestr("ZAPRET/SERVICE.BAT", b"duplicate")
        with self.assertRaises(recovery.RecoveryError):
            recovery.inspect(malformed, self.root)

    def test_available_is_root_specific_and_unique(self):
        first = self.snapshot()
        second = self.snapshot(kind="manual")
        self.assertNotEqual(first, second)
        self.assertEqual(len(recovery.available(self.root)), 2)
        self.assertEqual(recovery.available(self.root.parent / "other"), [])

    def test_user_data_verification_detects_changes(self):
        backup = self.snapshot()
        recovery.verify_user_data(backup, self.root)
        self.write("lists/list-general-user.txt", b"lost")
        with self.assertRaises(recovery.RecoveryError):
            recovery.verify_user_data(backup, self.root)

    def test_preservation_covers_control_flags_not_upstream_ipsets(self):
        self.write("utils/game_filter.enabled", b"enabled")
        self.write("lists/ipset-all.txt", b"old ipset")
        snapshot = updater._snapshot_preserved(self.root)
        self.write("utils/game_filter.enabled", b"changed")
        self.write("lists/ipset-all.txt", b"new ipset")
        updater._restore_preserved(self.root, snapshot)
        self.assertEqual((self.root / "utils/game_filter.enabled").read_bytes(), b"enabled")
        self.assertEqual((self.root / "lists/ipset-all.txt").read_bytes(), b"new ipset")

    def test_backup_failure_leaves_no_partial_archive(self):
        with patch.object(recovery, "inspect", side_effect=recovery.RecoveryError("disk problem")):
            with self.assertRaises(recovery.RecoveryError):
                self.snapshot()
        self.assertEqual(list(config.BACKUP_DIR.glob("*.partial")), [])
        self.assertEqual(list(config.BACKUP_DIR.glob("*.zip")), [])

    @unittest.skipIf(sys.platform == "win32", "Creating symlinks may require privileges")
    def test_destination_symlink_is_rejected(self):
        backup = self.snapshot()
        outside = self.root.parent / "outside"
        outside.mkdir()
        (self.root / "external").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, self.root, Mock())


class SafeUpdateTests(RecoveryFixture):
    # Reuse filesystem fixtures, without inheriting/rerunning the base tests.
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
        self.run = testrunner.TestRun(results.TestResult(
            self.root / "result.txt", best="general (ALT1)",
            scores={"general (ALT1)": results.StrategyScore(ok=5, fail=1)}), exit_code=0)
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
        return updater.UpdateOutcome("zip", kwargs["backup"], target)

    def update(self, full_check=False, **kwargs):
        return safeupdate.update(self.root, "v2", strategy=self.installed,
                                 full_check=full_check, run_tests=self.check, log=Mock(),
                                 cancel=self.cancel, phase=self.phases.append, **kwargs)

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
        self.assertFalse(data["rolled_back"])
        self.assertTrue(data["network_lists_refreshed"])
        self.assertIn("system/zapret-hosts-block.txt", recovery.inspect(data["backup"])["files"])

    def test_update_without_refresh_reports_actual_hosts_state(self):
        data = self.update(refresh_network_lists=False)
        self.assertFalse(data["network_lists_refreshed"])
        self.assertFalse(data["hosts_checked"])
        self.assertEqual(data["hosts_state"], "current")

    def test_failed_test_restores_hosts_and_ipset_after_online_refresh(self):
        old = maintenance.snapshot_hosts_block()
        self.write("lists/ipset-all.txt", b"old ipset")
        self.run.result = None
        with patch.object(maintenance, "_download_text", side_effect=["2.2.2.2 new.site", "10.0.0.0/8\n192.0.2.0/24"]):
            data = self.update(refresh_network_lists=True, cleanup_backup=True)
        self.assertTrue(data["rolled_back"])
        self.assertTrue(data["backup"].exists())
        self.assertEqual(maintenance.snapshot_hosts_block(), old)
        self.assertEqual((self.root / "lists/ipset-all.txt").read_bytes(), b"old ipset")

    def test_online_download_failure_rolls_back_without_cleanup(self):
        with patch.object(maintenance, "fetch_hosts", side_effect=maintenance.MaintenanceError("network failed")):
            data = self.update(refresh_network_lists=True, cleanup_backup=True)
        self.assertTrue(data["rolled_back"])
        self.assertTrue(data["backup"].exists())

    def test_good_update_deletes_only_its_own_copy(self):
        manual = self.snapshot(kind="manual")
        older = self.snapshot()
        self.run.result.scores[self.installed] = results.StrategyScore(ok=9, fail=1)
        data = self.update(cleanup_backup=True)
        self.assertTrue(data["backup_deleted"])
        self.assertFalse(data["backup"].exists())
        self.assertTrue(manual.exists())
        self.assertTrue(older.exists())

    def test_marginal_result_keeps_backup(self):
        data = self.update(cleanup_backup=True)  # 5/6 < 85%
        self.assertFalse(data["rolled_back"])
        self.assertFalse(data["backup_deleted"])
        self.assertTrue(data["backup"].exists())

    def test_conflicting_lists_keep_backup_even_with_good_scores(self):
        self.run.result.scores[self.installed] = results.StrategyScore(ok=10)
        original = self.update_files.side_effect
        def update(*args, **kwargs):
            outcome = original(*args, **kwargs)
            outcome.list_conflicts = ["lists/list-general.txt"]
            return outcome
        self.update_files.side_effect = update
        data = self.update(cleanup_backup=True)
        self.assertFalse(data["backup_deleted"])
        self.assertTrue(data["backup"].exists())

    def test_stopped_service_keeps_backup(self):
        self.running = False
        self.run.result.scores[self.installed] = results.StrategyScore(ok=10)
        data = self.update(cleanup_backup=True)
        self.assertFalse(data["backup_deleted"])
        self.assertTrue(data["backup"].exists())

    def test_cleanup_failure_does_not_undo_successful_update(self):
        self.run.result.scores[self.installed] = results.StrategyScore(ok=10)
        with patch.object(recovery, "delete_update_copy", side_effect=OSError("file locked")):
            data = self.update(cleanup_backup=True)
        self.assertFalse(data["rolled_back"])
        self.assertFalse(data["backup_deleted"])
        self.assertIn("file locked", data["backup_kept_reason"])
        self.assertEqual((self.root / "service.bat").read_bytes(), b"new service")

    def test_update_success_requires_quick_check_even_if_full_disabled(self):
        data = self.update()
        self.assertFalse(data["rolled_back"])
        self.assertTrue(data["backup"].is_file())
        self.assertTrue(self.running)
        self.assertEqual(self.check.call_args.args[2:4], ("select", [self.installed]))
        self.assertEqual(len(self.phases), 4)

    def test_full_check_uses_all_and_keeps_stopped_service_stopped(self):
        self.running = False
        data = self.update(full_check=True)
        self.assertFalse(data["rolled_back"])
        self.assertFalse(self.running)
        self.assertEqual(self.check.call_args.args[2:4], ("all", None))

    def test_no_results_rolls_back_files_settings_and_service(self):
        self.write(".zapret-monitor-lists.json", b'{"version":1,"files":{}}')
        original_update = self.update_files.side_effect
        def update_with_new_baseline(*args, **kwargs):
            outcome = original_update(*args, **kwargs)
            self.write(".zapret-monitor-lists.json", b"new baseline")
            return outcome
        self.update_files.side_effect = update_with_new_baseline
        self.run.result = None
        data = self.update()
        self.assertTrue(data["rolled_back"])
        self.assertTrue(self.running)
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")
        self.assertFalse((self.root / "bin/new.exe").exists())
        self.assertEqual((self.root / ".zapret-monitor-lists.json").read_bytes(), b'{"version":1,"files":{}}')

    def test_all_failed_targets_trigger_rollback(self):
        self.run.result.scores[self.installed] = results.StrategyScore(fail=5)
        self.assertTrue(self.update()["rolled_back"])

    def test_nonzero_test_exit_triggers_rollback(self):
        self.run.exit_code = 1
        self.assertTrue(self.update()["rolled_back"])

    def test_file_update_error_triggers_complete_rollback(self):
        def broken(*args, **kwargs):
            self.apply_update(*args, **kwargs)
            (self.data / "config.json").write_text("{}", encoding="utf-8")
            raise RuntimeError("download failed")
        self.update_files.side_effect = broken
        data = self.update()
        self.assertTrue(data["rolled_back"])
        self.assertEqual(config.load_config()["theme"], "light")

    def test_missing_current_strategy_rolls_back(self):
        def missing(*args, **kwargs):
            outcome = self.apply_update(*args, **kwargs)
            (self.root / f"{self.installed}.bat").unlink()
            return outcome
        self.update_files.side_effect = missing
        self.assertTrue(self.update()["rolled_back"])
        self.assertTrue((self.root / f"{self.installed}.bat").exists())
        self.check.assert_not_called()

    def test_failed_new_service_launch_rolls_back_and_restarts_old(self):
        calls = 0
        def start():
            nonlocal calls
            calls += 1
            return self.start() if calls > 1 else False
        with patch.object(safeupdate.winutil, "start_service", side_effect=start):
            self.assertTrue(self.update()["rolled_back"])
        self.assertTrue(self.running)

    def test_backup_failure_does_not_stop_service_or_update(self):
        with patch.object(recovery, "create", side_effect=OSError("disk full")), \
             patch.object(safeupdate.winutil, "stop_service") as stop:
            with self.assertRaises(OSError):
                self.update()
        stop.assert_not_called()
        self.update_files.assert_not_called()

    def test_cancellation_after_update_restores_old_version(self):
        def cancel(*args, **kwargs):
            outcome = self.apply_update(*args, **kwargs)
            self.cancel.set()
            return outcome
        self.update_files.side_effect = cancel
        self.assertTrue(self.update()["rolled_back"])
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")

    def test_failed_rollback_is_reported_honestly_with_copy_path(self):
        self.run.result = None
        with patch.object(recovery, "restore", side_effect=OSError("file locked")):
            with self.assertRaisesRegex(recovery.RecoveryError, "восстановление не завершено") as error:
                self.update()
        self.assertIn("recovery-", str(error.exception))

    def test_manual_restore_makes_safety_copy(self):
        old = self.snapshot()
        self.write("service.bat", b"current service")
        data = safeupdate.manual_restore(old, self.root, strategy=self.installed, log=Mock())
        self.assertTrue(data["safety"].is_file())
        with zipfile.ZipFile(data["safety"]) as archive:
            self.assertEqual(archive.read("zapret/service.bat"), b"current service")
        self.assertEqual((self.root / "service.bat").read_bytes(), b"old service")

    def test_invalid_manual_restore_never_stops_service(self):
        with patch.object(safeupdate.winutil, "stop_service") as stop:
            with self.assertRaises(recovery.RecoveryError):
                safeupdate.manual_restore(self.root / "absent.zip", self.root,
                                          strategy=self.installed, log=Mock())
            stop.assert_not_called()

    def test_failed_manual_restore_returns_to_safety_copy(self):
        old = self.snapshot()
        self.write("service.bat", b"current service")
        original_restore = recovery.restore
        calls = 0

        def restore(backup, root, log):
            nonlocal calls
            calls += 1
            if calls == 1:
                self.write("service.bat", b"partial restore")
                raise OSError("locked file")
            return original_restore(backup, root, log)

        with patch.object(recovery, "restore", side_effect=restore):
            with self.assertRaisesRegex(recovery.RecoveryError, "Возвращено состояние"):
                safeupdate.manual_restore(old, self.root, strategy=self.installed, log=Mock())
        self.assertEqual((self.root / "service.bat").read_bytes(), b"current service")
        self.assertTrue(self.running)


if __name__ == "__main__":
    unittest.main()
