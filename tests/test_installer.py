"""Installer behaviour without touching the real registry or desktop."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "zapret_installer", ROOT / "installer" / "installer.py"
)
installer = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(installer)


class FakeRegistryKey:
    def __init__(self):
        self.values: dict[str, tuple[int, object]] = {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = object()
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self, values: dict[str, object] | None = None):
        self.key = FakeRegistryKey()
        self.path = ""
        self.values = values or {}

    def CreateKey(self, _root, path):
        self.path = path
        return self.key

    def OpenKey(self, _root, path):
        self.path = path
        return self.key

    def QueryValueEx(self, _key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, _reserved, kind, value):
        key.values[name] = (kind, value)


class InstallerHelpersTests(unittest.TestCase):
    def test_zapret_ready_requires_service_bat(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertFalse(installer.zapret_ready(folder))
            (folder / "service.bat").write_text("@echo off", encoding="utf-8")
            self.assertTrue(installer.zapret_ready(folder))

    def test_ps_quote_escapes_single_quotes(self):
        self.assertEqual(installer.ps_quote(Path(r"C:\O'Brien")), r"'C:\O''Brien'")

    def test_autostart_is_elevated_only_from_program_files(self):
        programs = Path(r"C:\Program Files")
        with patch.dict(installer.os.environ, {"ProgramFiles": str(programs)}):
            self.assertEqual(
                installer.autostart_run_level(programs / "ZapretMonitor"), "Highest"
            )
            self.assertEqual(
                installer.autostart_run_level(Path(r"C:\Users\me\AppData\Local\Programs\ZapretMonitor")),
                "Limited",
            )

    def test_write_config_keeps_existing_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            data_dir.mkdir(exist_ok=True)
            (data_dir / "config.json").write_text(
                json.dumps({"theme": "light", "custom_icon": "x.ico"}),
                encoding="utf-8",
            )
            with patch.object(installer, "CONFIG_DIR", data_dir):
                installer.write_config(Path(r"C:\zapret"), autostart=True)
            saved = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["zapret_dir"], r"C:\zapret")
        self.assertTrue(saved["start_with_windows"])
        self.assertEqual(saved["theme"], "light")
        self.assertEqual(saved["custom_icon"], "x.ico")
        self.assertFalse((data_dir / "config.json.tmp").exists())

    def test_install_dir_rejects_drive_root_and_zapret_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            zapret = Path(tmp) / "zapret"
            zapret.mkdir()
            self.assertEqual(installer.install_dir_problem(Path(""), zapret), "Укажите папку установки.")
            self.assertIn("корень диска", installer.install_dir_problem(Path(Path(tmp).anchor), zapret))
            self.assertIn("совпадает", installer.install_dir_problem(zapret, zapret))
            self.assertIn("внутри", installer.install_dir_problem(zapret / "monitor", zapret))
            self.assertEqual(installer.install_dir_problem(Path(tmp) / "monitor", zapret), "")

    def test_write_config_does_not_enable_autostart_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with patch.object(installer, "CONFIG_DIR", data_dir):
                installer.write_config(Path(r"C:\zapret"), autostart=False)
            saved = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["start_with_windows"])

    def test_uninstaller_script_removes_shortcuts_and_registry_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            installer.write_uninstaller(target)
            raw = (target / "uninstall.ps1").read_bytes()
            text = raw.decode("utf-8-sig")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn("Unregister-ScheduledTask", text)
        self.assertIn("ZapretMonitor", text)
        self.assertIn("rmdir /s /q", text)
        self.assertIn("$PSCommandPath", text)

    def test_register_uninstall_points_to_the_install_folder(self):
        fake = FakeWinreg()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            installer, "winreg", fake
        ):
            install_dir = Path(tmp)
            (install_dir / "core").mkdir()
            (install_dir / "core" / "__init__.py").write_text(
                '__version__ = "1.1.0"\n', encoding="utf-8"
            )
            installer.register_uninstall(install_dir)
        self.assertTrue(fake.path.endswith(r"Uninstall\ZapretMonitor"))
        values = {name: value for name, (_, value) in fake.key.values.items()}
        self.assertEqual(values["DisplayName"], installer.APP_NAME)
        self.assertEqual(values["DisplayVersion"], "1.1.0")
        self.assertEqual(values["InstallLocation"], str(install_dir))
        self.assertIn(str(install_dir / "uninstall.ps1"), values["UninstallString"])
        self.assertEqual(fake.key.values["NoModify"][0], fake.REG_DWORD)

    def test_app_version_reads_marker_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "version.txt").write_text("1.1.0\n", encoding="utf-8")
            self.assertEqual(installer.app_version(Path(tmp)), "1.1.0")

    def test_app_version_falls_back_when_package_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(installer.app_version(Path(tmp)), "1.0")

    def test_find_installed_monitor_uses_registry_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp)
            (install_dir / "ZapretMonitor.exe").write_bytes(b"exe")
            (install_dir / "version.txt").write_text("1.2.0\n", encoding="utf-8")
            fake = FakeWinreg({"InstallLocation": str(install_dir)})
            with patch.object(installer, "winreg", fake), patch.object(
                installer, "default_install_dir", return_value=Path(tmp) / "empty"
            ):
                found = installer.find_installed_monitor()
        self.assertIsNotNone(found)
        self.assertEqual(found.path, install_dir)
        self.assertEqual(found.version, "1.2.0")
        self.assertEqual(fake.path, installer.UNINSTALL_KEY)

    def test_find_installed_monitor_falls_back_to_default_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "ZapretMonitor"
            install_dir.mkdir()
            (install_dir / "ZapretMonitor.exe").write_bytes(b"exe")
            fake = FakeWinreg()
            with patch.object(installer, "winreg", fake), patch.object(
                installer, "default_install_dir", return_value=install_dir
            ):
                found = installer.find_installed_monitor()
        self.assertIsNotNone(found)
        self.assertEqual(found.path, install_dir)

    def test_find_installed_monitor_returns_none_without_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeWinreg()
            with patch.object(installer, "winreg", fake), patch.object(
                installer, "default_install_dir", return_value=Path(tmp) / "missing"
            ):
                found = installer.find_installed_monitor()
        self.assertIsNone(found)

    def test_configured_zapret_dir_reads_saved_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "config.json").write_text(
                json.dumps({"zapret_dir": r"D:\zapret"}), encoding="utf-8"
            )
            with patch.object(installer, "CONFIG_DIR", data_dir):
                configured = installer.configured_zapret_dir()
        self.assertEqual(configured, Path(r"D:\zapret"))

    def test_resolve_install_dir_reuses_existing_copy(self):
        existing = installer.ExistingInstall(Path(r"D:\Apps\ZapretMonitor"), "1.2.1")
        with patch.object(installer, "find_installed_monitor", return_value=existing):
            self.assertEqual(
                installer.resolve_install_dir(),
                Path(r"D:\Apps\ZapretMonitor"),
            )
            self.assertEqual(
                installer.resolve_install_dir(r"C:\Other"),
                Path(r"C:\Other"),
            )


class InstallerFlowTests(unittest.TestCase):
    def _layout(self, root: Path) -> tuple[Path, Path]:
        payload = root / "payload"
        payload.mkdir()
        (payload / "ZapretMonitor.exe").write_bytes(b"exe")
        zapret = root / "zapret"
        zapret.mkdir()
        (zapret / "service.bat").write_text("@echo off", encoding="utf-8")
        return payload, zapret

    def test_install_copies_files_and_writes_uninstaller(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload, zapret = self._layout(root)
            install_dir = root / "installed"
            logs: list[str] = []
            with patch.object(installer, "payload_dir", return_value=payload), \
                 patch.object(installer, "run", return_value=(0, "")), \
                 patch.object(installer, "write_config") as write_config, \
                 patch.object(installer, "ensure_git") as ensure_git, \
                 patch.object(installer, "create_shortcut") as shortcut, \
                 patch.object(installer, "create_autostart") as autostart, \
                 patch.object(installer, "register_uninstall") as register, \
                 patch.object(installer.subprocess, "Popen") as popen:
                installer.install(
                    install_dir,
                    zapret,
                    with_git=False,
                    with_shortcut=False,
                    with_autostart=False,
                    launch=True,
                    log=logs.append,
                )
            self.assertTrue((install_dir / "ZapretMonitor.exe").is_file())
            self.assertTrue((install_dir / "uninstall.ps1").is_file())
            write_config.assert_called_once_with(zapret, False)
            ensure_git.assert_not_called()
            shortcut.assert_not_called()
            autostart.assert_not_called()
            register.assert_called_once_with(install_dir)
            popen.assert_called_once()
            self.assertIn("Установка завершена.", logs)

    def test_install_refuses_folder_without_service_bat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zapret = root / "zapret"
            zapret.mkdir()
            with self.assertRaisesRegex(RuntimeError, "service.bat"):
                installer.install(
                    root / "installed",
                    zapret,
                    with_git=False,
                    with_shortcut=False,
                    with_autostart=False,
                    launch=False,
                    log=lambda _text: None,
                )

    def test_copy_payload_stops_when_monitor_is_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload, _zapret = self._layout(root)
            with patch.object(installer, "payload_dir", return_value=payload), \
                 patch.object(
                     installer,
                     "run",
                     return_value=(0, "ZapretMonitor.exe,1234,Console"),
                 ):
                with self.assertRaisesRegex(RuntimeError, "уже запущен"):
                    installer.copy_payload(root / "installed", lambda _text: None)

    def test_silent_install_uses_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zapret = root / "zapret"
            zapret.mkdir()
            (zapret / "service.bat").write_text("@echo off", encoding="utf-8")
            args = SimpleNamespace(
                install_dir=str(root / "installed"),
                zapret_dir=str(zapret),
                no_git=True,
                no_shortcut=True,
                no_autostart=True,
                no_launch=True,
                no_download_zapret=True,
            )
            with patch.object(installer, "install") as install:
                code = installer.silent_install(args)
        self.assertEqual(code, 0)
        kwargs = install.call_args.kwargs
        self.assertEqual(kwargs["install_dir"], root / "installed")
        self.assertEqual(kwargs["zapret_dir"], zapret)
        self.assertFalse(kwargs["with_git"])
        self.assertFalse(kwargs["launch"])

    def test_silent_install_reuses_existing_install_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zapret = root / "zapret"
            zapret.mkdir()
            (zapret / "service.bat").write_text("@echo off", encoding="utf-8")
            args = SimpleNamespace(
                install_dir="",
                zapret_dir=str(zapret),
                no_git=True,
                no_shortcut=True,
                no_autostart=True,
                no_launch=True,
                no_download_zapret=True,
            )
            existing = installer.ExistingInstall(root / "existing", "1.2.1")
            with patch.object(
                installer, "find_installed_monitor", return_value=existing
            ), patch.object(installer, "install") as install:
                code = installer.silent_install(args)
        self.assertEqual(code, 0)
        self.assertEqual(install.call_args.kwargs["install_dir"], root / "existing")

    def test_silent_install_reports_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(
                install_dir=str(root / "installed"),
                zapret_dir=str(root / "missing"),
                no_git=True,
                no_shortcut=True,
                no_autostart=True,
                no_launch=True,
                no_download_zapret=True,
            )
            with patch("builtins.print"):
                code = installer.silent_install(args)
        self.assertEqual(code, 1)

class FakeDownload:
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
    def test_partial_download_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            installer, "_urlopen", return_value=FakeDownload(b"te", length=4)
        ):
            with self.assertRaisesRegex(RuntimeError, "не полностью"):
                installer._download_file("https://example.invalid/a.zip", Path(tmp) / "a.zip", print)

    def test_release_zip_is_unpacked_from_its_single_folder(self):
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("zapret-1.0/service.bat", "@echo off")
            bundle.writestr("zapret-1.0/bin/winws.exe", "binary")
        release = json.dumps({"tag_name": "v1.0", "assets": []}).encode("utf-8")
        bodies = {
            installer.ZAPRET_RELEASE_API: FakeDownload(release),
        }

        def fake_urlopen(request, timeout):
            url = request.full_url
            if url in bodies:
                return bodies[url]
            return FakeDownload(buffer.getvalue())

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            installer, "_urlopen", side_effect=fake_urlopen
        ):
            target = Path(tmp) / "zapret"
            installer.download_zapret(target, print)
            self.assertTrue((target / "service.bat").is_file())
            self.assertTrue((target / "bin" / "winws.exe").is_file())
            self.assertFalse((target / "zapret-1.0").exists())


if __name__ == "__main__":
    unittest.main()
