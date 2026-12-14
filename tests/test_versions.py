"""Update discovery: pre-releases must count as updates."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import versions


def _payload(tag, prerelease=False, draft=False, zip_asset=True):
    return {
        "tag_name": tag,
        "name": tag,
        "prerelease": prerelease,
        "draft": draft,
        "published_at": "2026-11-28T18:01:23Z",
        "html_url": f"https://github.com/Flowseal/zapret-discord-youtube/releases/tag/{tag}",
        "body": "",
        "assets": (
            [
                {
                    "name": f"zapret-discord-youtube-{tag}.zip",
                    "browser_download_url": (
                        "https://example.invalid/zapret-discord-youtube-"
                        f"{tag}.zip"
                    ),
                }
            ]
            if zip_asset
            else []
        ),
    }


class FakeGitHub:
    """Serves a canned release list and version.txt to ``versions.http_get``."""

    def __init__(self, releases, version_txt):
        self.releases = releases
        self.version_txt = version_txt
        self.calls = []

    def __call__(self, url, timeout=15, headers=None):
        self.calls.append(url)
        if url == versions.RELEASES_API:
            return json.dumps(self.releases).encode("utf-8")
        if url == versions.RAW_VERSION_URL:
            return self.version_txt.encode("utf-8")
        raise versions.VersionError(f"unexpected url {url}")


class VersionKeyTests(unittest.TestCase):
    def test_final_release_is_newer_than_its_pre_release(self):
        self.assertGreater(versions.version_key("2.0.0"), versions.version_key("2.0.0-rc2"))
        self.assertGreater(versions.version_key("2.0.0-rc3"), versions.version_key("2.0.0-rc2"))
        self.assertTrue(versions.is_newer("2.0.0", "2.0.0-rc2"))
        self.assertFalse(versions.is_newer("2.0.0-rc2", "2.0.0"))

    def test_prerelease_is_newer_than_previous_stable(self):
        self.assertTrue(versions.is_newer("2.0.0-rc2", "1.10.4"))

    def test_lettered_upstream_builds_still_compare(self):
        self.assertTrue(versions.is_newer("1.9.9d", "1.9.9"))
        self.assertTrue(versions.is_newer("1.9.10", "1.9.9d"))
        self.assertFalse(versions.is_newer("1.10.4", "1.10.4"))
        self.assertTrue(versions.is_newer("1.10.4", "1.10.3"))


class ReleasesTests(unittest.TestCase):
    def test_drafts_are_ignored_and_order_is_by_version(self):
        fake = FakeGitHub(
            [
                _payload("1.10.4"),
                _payload("2.0.0-rc2", prerelease=True),
                _payload("1.10.3"),
                _payload("2.0.1", draft=True),
            ],
            "1.10.4",
        )
        with patch.object(versions, "http_get", side_effect=fake):
            items = versions.releases()
            newest = versions.latest_release()
        self.assertEqual([item.tag for item in items], ["2.0.0-rc2", "1.10.4", "1.10.3"])
        self.assertEqual(newest.tag, "2.0.0-rc2")
        self.assertTrue(newest.prerelease)
        self.assertTrue(newest.zip_url.endswith("2.0.0-rc2.zip"))


class InstalledVersionTests(unittest.TestCase):
    def test_prerelease_tag_overrides_stale_local_version(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "service.bat").write_text(
                'set "LOCAL_VERSION=1.10.4"\n', encoding="utf-8"
            )
            self.assertEqual(
                versions.installed_version(root, "2.0.0-rc2"), "2.0.0-rc2"
            )
            self.assertEqual(versions.installed_version(root, "1.9.9"), "1.10.4")
            self.assertEqual(versions.installed_version(root), "1.10.4")
            (root / "service.bat").unlink()
            self.assertEqual(
                versions.installed_version(root, "2.0.0-rc2"), "2.0.0-rc2"
            )

    def test_files_replaced_after_install_win_over_tag(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "service.bat").write_text(
                'set "LOCAL_VERSION=1.10.4"\n', encoding="utf-8"
            )
            self.assertEqual(
                versions.installed_version(
                    root, "2.0.0", installed_file_version="2.0.0"
                ),
                "1.10.4",
            )
            self.assertEqual(
                versions.installed_version(
                    root, "2.0.0-rc2", installed_file_version="1.10.4"
                ),
                "2.0.0-rc2",
            )
            self.assertEqual(
                versions.installed_version(root, "2.0.0", tag_file_version="2.0.0"),
                "1.10.4",
            )
            self.assertEqual(
                versions.installed_version(
                    root, "2.0.0-rc2", tag_file_version="1.10.4"
                ),
                "2.0.0-rc2",
            )


class TagFileVersionTests(unittest.TestCase):
    def setUp(self):
        versions._TAG_VERSION_CACHE.clear()
        self.addCleanup(versions._TAG_VERSION_CACHE.clear)

    def test_reads_local_version_from_the_tag(self):
        result = subprocess.CompletedProcess(
            [], 0, 'set "LOCAL_VERSION=2.0.0"\n', ""
        )
        with tempfile.TemporaryDirectory() as temp, patch.object(
            versions.subprocess, "run", return_value=result
        ):
            self.assertEqual(versions.tag_file_version(temp, "2.0.0"), "2.0.0")
            self.assertIsNone(versions.tag_file_version(temp, ""))

    def test_missing_tag_is_unknown(self):
        result = subprocess.CompletedProcess([], 1, "", "fatal: bad revision")
        with tempfile.TemporaryDirectory() as temp, patch.object(
            versions.subprocess, "run", return_value=result
        ):
            self.assertIsNone(versions.tag_file_version(temp, "9.9.9"))


class CheckForUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.root = root
        (root / "service.bat").write_text(
            'set "LOCAL_VERSION=1.10.4"\n', encoding="utf-8"
        )

    def check(self, releases, version_txt, installed_tag="", installed_file_version=""):
        fake = FakeGitHub(releases, version_txt)
        with patch.object(versions, "http_get", side_effect=fake):
            return versions.check_for_update(
                self.root,
                installed_tag=installed_tag,
                installed_file_version=installed_file_version,
            )

    def test_prerelease_is_reported_as_update(self):
        info = self.check(
            [_payload("2.0.0-rc2", prerelease=True), _payload("1.10.4")], "1.10.4"
        )
        self.assertTrue(info.available)
        self.assertEqual(info.remote, "2.0.0-rc2")
        self.assertTrue(info.remote_is_prerelease)
        self.assertIn("pre-release", info.remote_label)

    def test_installed_prerelease_is_not_offered_again(self):
        info = self.check(
            [_payload("2.0.0-rc2", prerelease=True), _payload("1.10.4")],
            "1.10.4",
            installed_tag="2.0.0-rc2",
        )
        self.assertFalse(info.available)
        self.assertEqual(info.remote, "2.0.0-rc2")
        # The UI must report the build actually installed, not the stale
        # LOCAL_VERSION left in service.bat by upstream.
        self.assertEqual(info.local, "2.0.0-rc2")

    def test_manual_downgrade_is_offered_again(self):
        info = self.check(
            [_payload("2.0.0"), _payload("1.10.4")],
            "2.0.0",
            installed_tag="2.0.0",
            installed_file_version="2.0.0",
        )
        self.assertEqual(info.local, "1.10.4")
        self.assertTrue(info.available)
        self.assertEqual(info.remote, "2.0.0")

    def test_installed_tag_older_than_files_is_ignored(self):
        info = self.check(
            [_payload("2.0.0-rc2", prerelease=True), _payload("1.10.4")],
            "1.10.4",
            installed_tag="1.9.9",
        )
        self.assertEqual(info.local, "1.10.4")
        self.assertTrue(info.available)

    def test_next_prerelease_is_offered(self):
        info = self.check(
            [
                _payload("2.0.0-rc3", prerelease=True),
                _payload("2.0.0-rc2", prerelease=True),
                _payload("1.10.4"),
            ],
            "1.10.4",
            installed_tag="2.0.0-rc2",
        )
        self.assertEqual(info.local, "2.0.0-rc2")
        self.assertTrue(info.available)
        self.assertEqual(info.remote, "2.0.0-rc3")

    def test_stable_only_installation_reports_no_update(self):
        info = self.check([_payload("1.10.4"), _payload("1.10.3")], "1.10.4",
                          installed_tag="1.10.4")
        self.assertFalse(info.available)
        self.assertEqual(info.remote, "1.10.4")
        self.assertFalse(info.remote_is_prerelease)

    def test_version_txt_ahead_of_releases_still_counts(self):
        info = self.check([_payload("1.10.4")], "1.10.5")
        self.assertTrue(info.available)
        self.assertEqual(info.remote, "1.10.5")

    def test_version_txt_without_matching_release_borrows_no_flags(self):
        # version.txt can be ahead of the published tags; a pre-release flag
        # from an unrelated release must not leak into the label.
        info = self.check([_payload("2.0.0-rc2", prerelease=True)], "2.0.1")
        self.assertTrue(info.available)
        self.assertEqual(info.remote, "2.0.1")
        self.assertIsNone(info.release)
        self.assertFalse(info.remote_is_prerelease)
        self.assertEqual(info.remote_label, "2.0.1")

    def test_network_failure_raises_version_error(self):
        def broken(url, timeout=15, headers=None):
            raise versions.VersionError("offline")

        with patch.object(versions, "http_get", side_effect=broken):
            with self.assertRaises(versions.VersionError):
                versions.check_for_update(self.root)


if __name__ == "__main__":
    unittest.main()
