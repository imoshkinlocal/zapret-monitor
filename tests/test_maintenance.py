"""Hosts merging preview and environment checks."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))
    sys.modules.setdefault("core.sysmon", types.ModuleType("core.sysmon"))

from core import maintenance, updater, winutil


class HostsTextFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.hosts = base / "hosts"
        self.extra = base / "hosts-extra.txt"
        self.hosts.write_text(
            "127.0.0.1 localhost\n"
            f"{maintenance.HOSTS_BEGIN}\n1.1.1.1 old.site\n"
            f"{maintenance.HOSTS_END}\n",
            encoding="utf-8",
        )
        self.extra.write_text("9.9.9.9 custom.site\n", encoding="utf-8")
        for item in (
            patch.object(maintenance, "HOSTS_PATH", self.hosts),
            patch.object(maintenance, "EXTRA_HOSTS_FILE", self.extra),
        ):
            item.start()
            self.addCleanup(item.stop)


class MergedHostsTextTests(HostsTextFixture):
    def test_preview_does_not_touch_the_file(self):
        before = self.hosts.read_bytes()
        text = maintenance.merged_hosts_text("2.2.2.2 new.site")
        self.assertEqual(self.hosts.read_bytes(), before)
        self.assertIn("2.2.2.2 new.site", text)
        self.assertIn("9.9.9.9 custom.site", text)
        self.assertNotIn("1.1.1.1 old.site", text)

    def test_preview_uses_unsaved_extra_entries(self):
        text = maintenance.merged_hosts_text(
            "2.2.2.2 new.site", extra="3.3.3.3 draft.site"
        )
        self.assertIn("3.3.3.3 draft.site", text)
        self.assertNotIn("9.9.9.9 custom.site", text)

    def test_removed_extra_entry_leaves_hosts(self):
        self.hosts.write_text(
            "127.0.0.1 localhost\n"
            f"{maintenance.HOSTS_BEGIN}\n9.9.9.9 custom.site\n{maintenance.HOSTS_END}\n",
            encoding="utf-8",
        )
        maintenance.apply_extra_hosts("1.1.1.1 keep.site")
        text = maintenance.read_hosts()
        self.assertNotIn("custom.site", text)
        self.assertIn("1.1.1.1 keep.site", text)

    def test_empty_content_removes_the_block(self):
        text = maintenance.merged_hosts_text("", extra="")
        self.assertNotIn(maintenance.HOSTS_BEGIN, text)
        self.assertNotIn("old.site", text)
        self.assertIn("127.0.0.1 localhost", text)

    def test_apply_hosts_writes_the_previewed_text(self):
        expected = maintenance.merged_hosts_text("2.2.2.2 new.site")
        maintenance.apply_hosts("2.2.2.2 new.site")
        self.assertEqual(maintenance.read_hosts(), expected)

    def test_remove_block_preview_matches_write(self):
        expected = maintenance.hosts_without_block_text()
        self.assertNotIn("old.site", expected)
        self.assertTrue(maintenance.remove_hosts_block())
        self.assertEqual(maintenance.read_hosts(), expected)

    def test_without_block_keeps_plain_lines(self):
        self.hosts.write_text("127.0.0.1 localhost\n", encoding="utf-8")
        self.assertEqual(
            maintenance.hosts_without_block_text(), "127.0.0.1 localhost\n"
        )


class EnvironmentChecksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "service.bat").write_text("rem fixture", encoding="utf-8")
        (self.root / "bin").mkdir()
        (self.root / "bin" / "winws.exe").write_bytes(b"")
        (self.root / "bin" / "WinDivert.dll").write_bytes(b"")
        (self.root / "bin" / "WinDivert64.sys").write_bytes(b"")

    def _run_checks(self, **patches):
        defaults = {
            "is_admin": True,
            "service_state": "RUNNING",
            "service_binary_missing": False,
            "tcp_timestamps": True,
            "ipset_status": "loaded",
            "hosts_state": "current",
            "hosts_writable": True,
            "curl": r"C:\Windows\System32\curl.exe",
            "git": r"C:\Program Files\Git\cmd\git.exe",
        }
        defaults.update(patches)

        def run(command, timeout=30):
            return 0, "RUNNING" if "BFE" in command else ""

        with patch.object(winutil, "is_admin", return_value=defaults["is_admin"]), \
             patch.object(winutil, "service_state", return_value=defaults["service_state"]), \
             patch.object(
                 winutil,
                 "service_binary_missing",
                 return_value=defaults["service_binary_missing"],
             ), \
             patch.object(maintenance, "_run", side_effect=run), \
             patch.object(
                 maintenance, "tcp_timestamps_enabled", return_value=defaults["tcp_timestamps"]
             ), \
             patch.object(
                 maintenance, "ipset_status", return_value=defaults["ipset_status"]
             ), \
             patch.object(maintenance, "hosts_state", return_value=defaults["hosts_state"]), \
             patch.object(
                 maintenance, "hosts_writable", return_value=defaults["hosts_writable"]
             ), \
             patch.object(maintenance.shutil, "which", return_value=defaults["curl"]), \
             patch.object(updater, "find_git", return_value=defaults["git"]):
            return maintenance.environment_checks(self.root)

    def titles(self, items):
        return {item.title: item for item in items}

    def test_clean_environment_has_no_errors(self):
        items = self._run_checks()
        levels = {item.level for item in items}
        self.assertIn("ok", levels)
        self.assertNotIn("error", levels)

    def test_missing_admin_rights_is_a_warning(self):
        items = self.titles(self._run_checks(is_admin=False))
        item = items["Нет прав администратора"]
        self.assertEqual(item.level, "warn")
        self.assertIn("администратора", item.action)

    def test_missing_curl_is_a_warning(self):
        items = self.titles(self._run_checks(curl=None))
        self.assertEqual(items["Не найден curl"].level, "warn")

    def test_hosts_without_write_access_is_a_warning(self):
        items = self.titles(self._run_checks(hosts_writable=False))
        self.assertEqual(items["hosts защищён от записи"].level, "warn")

    def test_missing_winws_is_an_error(self):
        (self.root / "bin" / "winws.exe").unlink()
        items = self.titles(self._run_checks())
        self.assertEqual(items["Не найдены файлы zapret"].level, "error")

    def test_diagnostics_returns_plain_pairs(self):
        with patch.object(
            maintenance,
            "environment_checks",
            return_value=[maintenance.CheckItem("warn", "Проверить hosts", "нет прав")],
        ):
            report = maintenance.diagnostics(self.root)
        self.assertEqual(report, [("warn", "Проверить hosts. нет прав.")])

    def test_check_item_text_skips_empty_parts(self):
        self.assertEqual(maintenance.CheckItem("ok", "Всё хорошо").text, "Всё хорошо.")
        self.assertEqual(
            maintenance.CheckItem("warn", "Служба", action="Запустите её").text,
            "Служба. Запустите её.",
        )

    def test_enabled_youtube_ws_warns_about_video_redirect_tests(self):
        (self.root / "service.bat").write_text(
            "set \"YoutubeWSFile=%~dp0utils\\youtube_ws.enabled\"",
            encoding="utf-8",
        )
        (self.root / "utils").mkdir()
        (self.root / "utils" / "youtube_ws.enabled").write_text(
            "mode=ws-disorder\n", encoding="utf-8"
        )
        items = self.titles(self._run_checks())
        item = items["YouTube WS включён"]
        self.assertEqual(item.level, "warn")
        self.assertIn("ws-disorder", item.detail)
        self.assertIn("YouTube Video Redirect", item.detail)
        self.assertIn("вручную", item.action)

    def test_disabled_youtube_ws_is_reported_as_ok(self):
        (self.root / "service.bat").write_text(
            "set \"YoutubeWSFile=%~dp0utils\\youtube_ws.enabled\"",
            encoding="utf-8",
        )
        (self.root / "utils").mkdir()
        (self.root / "utils" / "youtube_ws.enabled").write_text(
            "mode=disabled\n", encoding="utf-8"
        )
        items = self.titles(self._run_checks())
        self.assertEqual(items["YouTube WS выключен"].level, "ok")

    def test_youtube_ws_check_is_hidden_for_old_zapret(self):
        items = self.titles(self._run_checks())
        self.assertNotIn("YouTube WS включён", items)
        self.assertNotIn("YouTube WS выключен", items)


class YoutubeWsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.flag = self.root / "utils" / "youtube_ws.enabled"

    def test_missing_file_matches_upstream_default(self):
        self.assertEqual(maintenance.youtube_ws_status(self.root), "ws-disorder")

    def test_round_trip_all_modes(self):
        for mode in maintenance.YOUTUBE_WS_MODES:
            with self.subTest(mode=mode):
                maintenance.set_youtube_ws_mode(self.root, mode)
                self.assertEqual(
                    self.flag.read_text(encoding="utf-8").strip(),
                    f"mode={mode}",
                )
                self.assertEqual(maintenance.youtube_ws_status(self.root), mode)

    def test_empty_or_unknown_value_falls_back_to_disabled(self):
        self.flag.parent.mkdir(parents=True)
        for text in ("", "mode=unknown\n", "enabled\n"):
            with self.subTest(text=text):
                self.flag.write_text(text, encoding="utf-8")
                self.assertEqual(
                    maintenance.youtube_ws_status(self.root), "disabled"
                )

    def test_parser_is_case_insensitive_and_uses_last_mode_line(self):
        self.flag.parent.mkdir(parents=True)
        self.flag.write_text(
            "MODE=WS-FAKE\r\n# comment\r\nmode=ws-disorder2\r\n",
            encoding="utf-8",
        )
        self.assertEqual(
            maintenance.youtube_ws_status(self.root), "ws-disorder2"
        )

    def test_rejects_unknown_mode(self):
        with self.assertRaises(maintenance.MaintenanceError):
            maintenance.set_youtube_ws_mode(self.root, "bogus")
        self.assertFalse(self.flag.exists())

    def test_support_is_detected_from_service_bat(self):
        (self.root / "service.bat").write_text("rem fixture", encoding="utf-8")
        self.assertFalse(maintenance.youtube_ws_supported(self.root))
        (self.root / "service.bat").write_text(
            "set \"YoutubeWSFile=%~dp0utils\\youtube_ws.enabled\"",
            encoding="utf-8",
        )
        self.assertTrue(maintenance.youtube_ws_supported(self.root))


class PortRangeTests(unittest.TestCase):
    def test_accepts_ports_and_ranges(self):
        for value in ("80", "1024-65535", "443,1000-2000", "1-1"):
            with self.subTest(value=value):
                self.assertTrue(maintenance.valid_port_range(value))

    def test_rejects_leading_zeros_and_bad_ranges(self):
        for value in ("080", "0", "70000", "2000-1000", "1-", "abc", ""):
            with self.subTest(value=value):
                self.assertFalse(maintenance.valid_port_range(value))


if __name__ == "__main__":
    unittest.main()
