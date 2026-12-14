"""Monitor update discovery, download checks and installer hand-off."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import appupdate


def _release_payload(tag="v1.1.0", prerelease=False, draft=False, digest=""):
    asset = {
        "name": "ZapretMonitorSetup.exe",
        "browser_download_url": f"https://example.invalid/{tag}/setup.exe",
        "size": 4,
        "digest": digest,
    }
    return {
        "tag_name": tag,
        "name": f"Zapret Monitor {tag}",
        "html_url": f"https://github.com/imoshkinlocal/zapret-monitor/releases/tag/{tag}",
        "body": "notes",
        "published_at": "2026-11-29T10:00:00Z",
        "prerelease": prerelease,
        "draft": draft,
        "assets": [asset],
    }


class ReleaseParsingTests(unittest.TestCase):
    def test_parse_release_reads_setup_asset_and_digest(self):
        release = appupdate._parse_release(
            _release_payload(digest="sha256:abcd")
        )
        self.assertIsNotNone(release)
        assert release is not None
        self.assertEqual(release.version, "1.1.0")
        self.assertEqual(release.setup.name, "ZapretMonitorSetup.exe")
        self.assertEqual(release.setup.digest, "sha256:abcd")

    def test_parse_release_without_tag_is_ignored(self):
        self.assertIsNone(appupdate._parse_release({"assets": []}))

    def test_prerelease_label_is_marked(self):
        release = appupdate._parse_release(_release_payload(prerelease=True))
        update = appupdate.MonitorUpdate(
            local="1.0.8", remote=release.version, available=True, release=release
        )
        self.assertTrue(update.remote_is_prerelease)
        self.assertIn("pre-release", update.remote_label)

    def test_releases_skip_drafts_and_sort_newest_first(self):
        payload = [
            _release_payload(tag="v1.0.9"),
            _release_payload(tag="v1.1.0"),
            _release_payload(tag="v1.2.0", draft=True),
        ]
        with patch.object(
            appupdate, "_get", return_value=json.dumps(payload).encode("utf-8")
        ):
            releases = appupdate.releases()
        self.assertEqual([item.tag for item in releases], ["v1.1.0", "v1.0.9"])

    def test_check_for_update_compares_versions(self):
        release = appupdate._parse_release(_release_payload(tag="v1.1.0"))
        with patch.object(appupdate, "latest_release", return_value=release):
            update = appupdate.check_for_update("1.0.8")
        self.assertTrue(update.available)
        self.assertEqual(update.remote, "1.1.0")

    def test_check_for_update_handles_network_errors(self):
        with patch.object(
            appupdate,
            "latest_release",
            side_effect=appupdate.UpdateError("нет сети"),
        ):
            update = appupdate.check_for_update("1.0.8")
        self.assertFalse(update.available)
        self.assertIn("нет сети", update.error)

    def test_latest_release_uses_latest_endpoint_when_list_is_stale(self):
        stale = [_release_payload(tag="v1.2.0")]
        fresh = _release_payload(tag="v1.3.0")

        def fake_get(url, timeout=20):
            if url == appupdate.LATEST_RELEASE_API:
                return json.dumps(fresh).encode("utf-8")
            return json.dumps(stale).encode("utf-8")

        with patch.object(appupdate, "_get", side_effect=fake_get):
            release = appupdate.latest_release()
        self.assertEqual(release.tag, "v1.3.0")

    def test_latest_release_keeps_newer_prerelease_from_list(self):
        latest = _release_payload(tag="v1.2.0")
        prerelease = _release_payload(tag="v1.3.0-rc1", prerelease=True)

        def fake_get(url, timeout=20):
            if url == appupdate.LATEST_RELEASE_API:
                return json.dumps(latest).encode("utf-8")
            return json.dumps([latest, prerelease]).encode("utf-8")

        with patch.object(appupdate, "_get", side_effect=fake_get):
            release = appupdate.latest_release()
        self.assertEqual(release.tag, "v1.3.0-rc1")

    def test_latest_release_falls_back_to_list(self):
        payload = [_release_payload(tag="v1.2.0")]

        def fake_get(url, timeout=20):
            if url == appupdate.LATEST_RELEASE_API:
                raise appupdate.UpdateError("404")
            return json.dumps(payload).encode("utf-8")

        with patch.object(appupdate, "_get", side_effect=fake_get):
            release = appupdate.latest_release()
        self.assertEqual(release.tag, "v1.2.0")

    def test_latest_release_reports_error_when_both_requests_fail(self):
        with patch.object(
            appupdate, "_get", side_effect=appupdate.UpdateError("нет сети")
        ):
            with self.assertRaisesRegex(appupdate.UpdateError, "нет сети"):
                appupdate.latest_release()


class FakeResponse:
    def __init__(self, body: bytes, length: int | None = None):
        self._body = body
        self.headers = {"Content-Length": str(length if length is not None else len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self, _size=-1):
        body, self._body = self._body, b""
        return body


class DownloadTests(unittest.TestCase):
    def _release(self, digest=""):
        return appupdate._parse_release(_release_payload(digest=digest))

    def test_download_verifies_sha256_digest(self):
        body = b"test"
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        release = self._release(digest)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.urllib.request, "urlopen", return_value=FakeResponse(body)
        ):
            path = appupdate.download_setup(release, tmp)
            self.assertEqual(path.read_bytes(), body)

    def test_download_rejects_wrong_digest(self):
        release = self._release("sha256:" + "0" * 64)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.urllib.request, "urlopen", return_value=FakeResponse(b"test")
        ):
            with self.assertRaisesRegex(appupdate.UpdateError, "контрольной сумме"):
                appupdate.download_setup(release, tmp)
            self.assertFalse((Path(tmp) / "ZapretMonitorSetup.exe").exists())

    def test_download_rejects_incomplete_file(self):
        release = self._release()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.urllib.request,
            "urlopen",
            return_value=FakeResponse(b"te", length=4),
        ):
            with self.assertRaisesRegex(appupdate.UpdateError, "неполный"):
                appupdate.download_setup(release, tmp)

    def test_download_cleans_up_when_connection_breaks(self):
        release = self._release()
        broken = FakeResponse(b"te", length=4)
        broken.read = Mock(side_effect=http.client.IncompleteRead(b"te", 2))
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.urllib.request, "urlopen", return_value=broken
        ):
            with self.assertRaisesRegex(appupdate.UpdateError, "Не удалось скачать"):
                appupdate.download_setup(release, tmp)
            self.assertFalse((Path(tmp) / "ZapretMonitorSetup.exe").exists())


class InstallHandoffTests(unittest.TestCase):
    def test_schedule_install_waits_for_pid_and_runs_setup(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.tempfile, "gettempdir", return_value=tmp
        ), patch.object(appupdate.subprocess, "Popen") as popen:
            script = appupdate.schedule_install(
                Path(tmp) / "setup.exe",
                r"C:\Apps\ZapretMonitor",
                r"C:\zapret",
                pid=4242,
            )
            text = script.read_text(encoding="utf-8")
        self.assertIn('tasklist /FI "PID eq 4242"', text)
        self.assertIn("--install-dir", text)
        self.assertIn("--no-download-zapret", text)
        popen.assert_called_once()

    def test_schedule_install_hides_helper_console(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.tempfile, "gettempdir", return_value=tmp
        ), patch.object(appupdate.subprocess, "Popen") as popen:
            appupdate.schedule_install(
                Path(tmp) / "setup.exe",
                r"C:\Apps\ZapretMonitor",
                r"C:\zapret",
                pid=4242,
            )
        flags = popen.call_args.kwargs["creationflags"]
        if os.name == "nt":
            self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)
            self.assertFalse(flags & subprocess.DETACHED_PROCESS)

    def test_schedule_install_without_pid_uses_timeout(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            appupdate.tempfile, "gettempdir", return_value=tmp
        ), patch.object(appupdate.subprocess, "Popen"):
            script = appupdate.schedule_install(
                Path(tmp) / "setup.exe",
                r"C:\Apps\ZapretMonitor",
                r"C:\zapret",
            )
            text = script.read_text(encoding="utf-8")
        self.assertIn("timeout /t 3", text)
        self.assertNotIn("tasklist", text)


if __name__ == "__main__":
    unittest.main()
