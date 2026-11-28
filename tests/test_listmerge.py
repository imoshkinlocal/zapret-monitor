"""Three-way lists and integration with both upstream update transports."""

import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform != "win32":
    sys.modules.setdefault("winreg", types.ModuleType("winreg"))

from core import listmerge, updater


class MergeTests(unittest.TestCase):
    def test_local_and_upstream_additions_without_duplicates(self):
        result, conflict = listmerge.merge(b"a\n", b"a\nlocal\nshared\n", b"a\nremote\nshared\n")
        self.assertFalse(conflict)
        self.assertEqual(result, b"a\nlocal\nshared\nremote\n")

    def test_local_deletion_and_upstream_addition(self):
        result, conflict = listmerge.merge(b"a\nb\nc\n", b"a\nc\n", b"a\nb\nc\nd\n")
        self.assertFalse(conflict)
        self.assertEqual(result, b"a\nc\nd\n")

    def test_remote_deletion_and_local_addition(self):
        result, conflict = listmerge.merge(b"a\nb\nc\n", b"a\nb\nc\nlocal\n", b"a\nc\n")
        self.assertFalse(conflict)
        self.assertEqual(result, b"a\nc\nlocal\n")

    def test_conflicting_replacement_preserves_local_bytes(self):
        local = b"a\r\nmy-edit\r\nc\r\n"
        result, conflict = listmerge.merge(b"a\nb\nc\n", local, b"a\nremote-edit\nc\n")
        self.assertTrue(conflict)
        self.assertEqual(result, local)

    def test_file_deletion_conflicts_only_with_local_edits(self):
        self.assertEqual(listmerge.merge(b"a\n", b"a\n", None), (None, False))
        self.assertEqual(listmerge.merge(b"a\n", b"a\nlocal\n", None), (b"a\nlocal\n", True))
        self.assertEqual(listmerge.merge(b"a\n", None, b"a\n"), (None, False))
        self.assertEqual(listmerge.merge(b"a\n", None, b"new\n"), (None, True))

    def test_non_utf8_changes_require_review(self):
        self.assertEqual(listmerge.merge(b"old", b"\xff", b"new"), (b"\xff", True))

    def test_hosts_and_ipsets_are_not_merge_candidates(self):
        for rel in ("hosts", "lists/hosts.txt", "lists/ipset-all.txt", "lists/IPSet-user.txt", "utils/test.ps1"):
            self.assertFalse(listmerge.is_list(rel))
        self.assertTrue(listmerge.is_list("lists/list-general.txt"))
        self.assertTrue(listmerge.is_list("lists/list-general-user.txt"))


class UpdateListsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/tmp/opencode" if Path("/tmp/opencode").is_dir() else None)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "zapret"
        self.root.mkdir()
        (self.root / "lists").mkdir()
        (self.root / "service.bat").write_bytes(b"service")
        self.rel = "lists/list-general.txt"
        self.path = self.root / self.rel
        self.path.write_bytes(b"a\nb\n")
        listmerge.save(self.root, {"version": 1, "files": {
            self.rel: {"base": listmerge.encode(b"a\nb\n")}
        }})

    def test_repeat_updates_preserve_local_additions_and_deletions(self):
        self.path.write_bytes(b"a\nlocal\n")
        first = listmerge.ListMerge(self.root)
        first.apply({self.rel: b"a\nb\nremote\n"}, Mock())
        # Replacing b and adding after b is an unambiguous adjacent edit.
        self.assertEqual(self.path.read_bytes(), b"a\nlocal\nremote\n")
        second = listmerge.ListMerge(self.root)
        second.apply({self.rel: b"a\nb\nremote\nnew\n"}, Mock())
        self.assertEqual(self.path.read_bytes(), b"a\nlocal\nremote\nnew\n")

    def test_missing_baseline_preserves_local_until_explicit_resolution(self):
        (self.root / listmerge.STATE_FILE).unlink()
        merge = listmerge.ListMerge(self.root)
        merge.apply({self.rel: b"a\nb\nnew\n"}, Mock())
        self.assertEqual(merge.report, [self.rel])
        self.assertEqual(self.path.read_bytes(), b"a\nb\n")
        # Repeating the update must not invent a trustworthy baseline.
        repeat = listmerge.ListMerge(self.root)
        repeat.apply({self.rel: b"a\nb\nnew\nnext\n"}, Mock())
        self.assertEqual(repeat.report, [self.rel])
        listmerge.resolve(self.root, self.rel, use_incoming=False)
        self.assertNotIn("pending", listmerge.load(self.root)["files"][self.rel])
        final = listmerge.ListMerge(self.root)
        final.apply({self.rel: b"a\nb\nnew\nnext\nlast\n"}, Mock())
        self.assertEqual(self.path.read_bytes(), b"a\nb\nlast\n")

    def test_accept_upstream_and_deleted_file(self):
        self.path.write_bytes(b"edited\n")
        merge = listmerge.ListMerge(self.root)
        merge.apply({}, Mock())
        self.assertEqual(merge.report, [self.rel])
        listmerge.resolve(self.root, self.rel, use_incoming=True)
        self.assertFalse(self.path.exists())

    def test_deleted_local_file_stays_deleted_when_upstream_unchanged(self):
        self.path.unlink()
        merge = listmerge.ListMerge(self.root)
        merge.apply({self.rel: b"a\nb\n"}, Mock())
        self.assertFalse(self.path.exists())
        self.assertFalse(merge.report)

    def test_local_only_file_is_kept(self):
        local = self.root / "lists/custom.txt"
        local.write_bytes(b"mine\n")
        merge = listmerge.ListMerge(self.root)
        merge.apply({self.rel: b"a\nb\n"}, Mock())
        self.assertEqual(local.read_bytes(), b"mine\n")
        self.assertFalse(merge.report)

    def test_verification_detects_tampering(self):
        merge = listmerge.ListMerge(self.root)
        merge.apply({self.rel: b"a\nb\nc\n"}, Mock())
        listmerge.verify(self.root, merge.expected)
        self.path.write_bytes(b"lost")
        with self.assertRaises(RuntimeError):
            listmerge.verify(self.root, merge.expected)

    def test_corrupt_state_blocks_update_before_file_changes(self):
        (self.root / listmerge.STATE_FILE).write_bytes(b"{bad json")
        with self.assertRaises(RuntimeError):
            listmerge.ListMerge(self.root)
        self.assertEqual(self.path.read_bytes(), b"a\nb\n")

    def test_zip_merges_normal_lists_replaces_hosts_ipsets(self):
        self.path.write_bytes(b"a\nb\nlocal\n")
        for name in ("hosts.txt", "ipset-all.txt", "ipset-all.txt.backup"):
            (self.root / "lists" / name).write_bytes(b"old")
        archive = Path(self.temp.name) / "release.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("release/service.bat", b"new service")
            z.writestr("release/" + self.rel, b"a\nb\nremote\n")
            z.writestr("release/lists/hosts.txt", b"new hosts")
            z.writestr("release/lists/ipset-all.txt", b"new ipset")
        with patch.object(updater, "_resolve_zip_url", return_value="fixture"), \
             patch.object(updater, "_download", side_effect=lambda url, dest, *args: shutil.copy2(archive, dest)):
            updater.zip_update(self.root, "v2", Mock())
        self.assertEqual(self.path.read_bytes(), b"a\nb\nlocal\nremote\n")
        self.assertEqual((self.root / "lists/hosts.txt").read_bytes(), b"new hosts")
        self.assertEqual((self.root / "lists/ipset-all.txt").read_bytes(), b"new ipset")
        self.assertEqual((self.root / "lists/ipset-all.txt.backup").read_bytes(), b"new ipset")

    def test_git_checkout_merges_from_pre_checkout_snapshot(self):
        (self.root / ".git").mkdir()
        self.path.write_bytes(b"a\nb\nlocal\n")
        (self.root / "lists/ipset-all.txt").write_bytes(b"old ipset")
        def git(executable, root, args, **kwargs):
            if args[0] == "checkout":
                self.path.write_bytes(b"a\nb\nremote\n")
                (self.root / "lists/ipset-all.txt").write_bytes(b"new ipset")
            if args[0] == "ls-tree":
                return "service.bat\n" + self.rel + "\nlists/ipset-all.txt\n"
            return ""
        with patch.object(updater, "find_git", return_value="git"), patch.object(updater, "_git", side_effect=git):
            updater.git_update(self.root, "v2", Mock())
        self.assertEqual(self.path.read_bytes(), b"a\nb\nlocal\nremote\n")
        self.assertEqual((self.root / "lists/ipset-all.txt").read_bytes(), b"new ipset")

    def test_git_failure_zip_fallback_uses_original_local_changes(self):
        self.path.write_bytes(b"a\nb\nlocal\n")
        def git(*args, **kwargs):
            self.path.write_bytes(b"partially checked out")
            raise updater.UpdaterError("checkout failed")
        def zip_update(root, target, log, progress, lists):
            lists.apply({self.rel: b"a\nb\nremote\n"}, log)
            return target
        with patch.object(updater, "find_git", return_value="git"), \
             patch.object(updater, "git_update", side_effect=git), \
             patch.object(updater, "zip_update", side_effect=zip_update), \
             patch.object(updater, "_verify_version"), \
             patch.object(updater.winutil, "stop_driver", return_value=False):
            outcome = updater.update_files(self.root, "v2", backup=self.root / "fixture.zip", log=Mock())
        self.assertEqual(self.path.read_bytes(), b"a\nb\nlocal\nremote\n")
        self.assertEqual(outcome.mode, "zip")
        listmerge.verify(self.root, outcome.list_hashes)

    def test_failed_resolution_write_restores_previous_local_file(self):
        (self.root / listmerge.STATE_FILE).unlink()
        listmerge.ListMerge(self.root).apply({self.rel: b"remote\n"}, Mock())
        with patch.object(listmerge, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                listmerge.resolve(self.root, self.rel, use_incoming=True)
        self.assertEqual(self.path.read_bytes(), b"a\nb\n")
        self.assertIn("pending", listmerge.load(self.root)["files"][self.rel])


if __name__ == "__main__":
    unittest.main()
