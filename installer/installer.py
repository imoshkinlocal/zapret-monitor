"""Zapret Monitor installer.

Builds into a single EXE with PyInstaller:

    python -m PyInstaller --noconfirm --clean --onefile --windowed \
        --uac-admin --name ZapretMonitorSetup --icon assets/app.ico \
        --add-data "installer/payload;payload" installer/installer.py

The EXE copies the bundled application, writes the config with the chosen
zapret folder, installs Git when missing, creates the desktop shortcut and
optionally registers autostart.  When no zapret folder is found it can download
the latest release ZIP from GitHub and unpack it, so passing the setup EXE
alone is enough.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import winreg
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Zapret Monitor"
TASK_NAME = "Zapret Monitor"
SETUP_TITLE = "Установка Zapret Monitor"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ZapretMonitor"
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or Path.home())
CONFIG_DIR = LOCALAPPDATA / "ZapretMonitor"
TOOLS_DIR = CONFIG_DIR / "tools"
CREATE_NO_WINDOW = 0x08000000
ZAPRET_REPO = "Flowseal/zapret-discord-youtube"
ZAPRET_RELEASE_API = f"https://api.github.com/repos/{ZAPRET_REPO}/releases/latest"
SETUP_USER_AGENT = "ZapretMonitorSetup/1.0"


# ------------------------------------------------------------------- https
def _ssl_context() -> ssl.SSLContext:
    """CA store that does not depend on the Windows certificate registry.

    PyInstaller builds sometimes cannot enumerate the Windows root store, which
    ends with ``CERTIFICATE_VERIFY_FAILED: unable to get local issuer
    certificate``.  ``certifi`` ships a copy of the Mozilla bundle, so the
    installer keeps working in that situation.  The system store stays the
    fallback for source runs where certifi is not installed.
    """
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001 - certifi is optional at runtime
        return ssl.create_default_context()


def _download_error_text(exc: BaseException) -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return (
            "Не удалось скачать zapret с GitHub: не проверяется TLS-сертификат.\n\n"
            "Что можно сделать:\n"
            "1. Проверьте дату и время в Windows.\n"
            "2. Отключите VPN/прокси; добавьте api.github.com и github.com\n"
            "   в исключения антивируса/файрвола.\n"
            "3. Если zapret уже установлен — укажите в поле «Папка zapret»\n"
            "   папку с service.bat (например, C:\\zapret) и снимите галочку\n"
            "   «Скачать zapret с GitHub».\n"
            "4. Скачайте вручную:\n"
            "   https://github.com/Flowseal/zapret-discord-youtube/releases/latest\n\n"
            f"Техническая деталь: {reason}"
        )
    return (
        "Не удалось скачать zapret с GitHub.\n"
        "Проверьте подключение к интернету, VPN/прокси и повторите попытку.\n\n"
        f"Техническая деталь: {reason}"
    )


def _urlopen(request, timeout: int):
    """urlopen with the bundled CA store and short retries for flaky links."""
    last: BaseException | None = None
    for attempt in range(3):
        try:
            return urllib.request.urlopen(
                request, timeout=timeout, context=_ssl_context()
            )
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                break
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    if last is None:
        raise RuntimeError("Не удалось открыть соединение с GitHub.")
    raise last



# --------------------------------------------------------------- utilities
def payload_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "payload"
    return Path(__file__).resolve().parents[1] / "dist" / "ZapretMonitor"


def resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[1]


def default_install_dir() -> Path:
    return LOCALAPPDATA / "Programs" / "ZapretMonitor"


def run(args: list[str], timeout: int = 600) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return completed.returncode, ((completed.stdout or "") + (completed.stderr or "")).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def powershell(script: str, timeout: int = 300) -> tuple[int, str]:
    return run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        timeout=timeout,
    )


def ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


# --------------------------------------------------------------------- git
def find_git() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    candidates = [
        TOOLS_DIR / "mingit" / "cmd" / "git.exe",
        TOOLS_DIR / "mingit" / "bin" / "git.exe",
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path(r"C:\Program Files (x86)\Git\cmd\git.exe"),
        LOCALAPPDATA / "Programs" / "Git" / "cmd" / "git.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _install_git_winget(log) -> bool:
    if not shutil.which("winget"):
        log("winget не найден, пробую скачать MinGit…")
        return False
    log("Пробую установить Git через winget (может занять пару минут)…")
    code, output = run(
        [
            "winget",
            "install",
            "--id",
            "Git.Git",
            "-e",
            "--source",
            "winget",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ],
        timeout=900,
    )
    if code != 0:
        tail = "\n".join(output.splitlines()[-3:])
        log(f"winget не смог установить Git: {tail}")
        return False
    return True


def _download_mingit(log) -> bool:
    log("Скачиваю MinGit с GitHub…")
    api = "https://api.github.com/repos/git-for-windows/git/releases/latest"
    try:
        request = urllib.request.Request(
            api, headers={"User-Agent": "ZapretMonitorSetup"}
        )
        with _urlopen(request, timeout=60) as response:
            release = json.load(response)
        asset = None
        for item in release.get("assets", []):
            if re.search(r"MinGit-.*-64-bit\.zip$", item.get("name", "")):
                asset = item
                break
        if asset is None:
            log("В последнем релизе Git for Windows не найден MinGit.")
            return False
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        archive = Path(tempfile.gettempdir()) / asset["name"]
        log(f"Загружаю {asset['name']} ({asset.get('size', 0) // (1024 * 1024)} МБ)…")
        _download_file(asset["browser_download_url"], archive, log)
        target = TOOLS_DIR / "mingit"
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True, exist_ok=True)
        log("Распаковываю MinGit…")
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target)
        archive.unlink(missing_ok=True)
        return (target / "cmd" / "git.exe").is_file() or (target / "bin" / "git.exe").is_file()
    except Exception as exc:  # noqa: BLE001
        log(f"Не удалось скачать MinGit: {exc}")
        return False


def ensure_git(log) -> bool:
    if find_git():
        log("Git уже установлен.")
        return True
    if _install_git_winget(log):
        log("Git установлен через winget.")
        return True
    if _download_mingit(log):
        log("MinGit установлен в папку данных приложения.")
        return True
    log("Git установить не удалось. Обновления через git будут недоступны,")
    log("приложение сможет обновляться через ZIP-архив.")
    return False


# --------------------------------------------------------------- zapret
def zapret_ready(path: Path) -> bool:
    """A usable zapret folder contains ``service.bat``."""
    return (path / "service.bat").is_file()


def find_zapret_dir() -> Path | None:
    """Look for an existing zapret installation in the usual places."""
    candidates = [
        Path(r"C:\zapret"),
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "zapret",
        LOCALAPPDATA / "Programs" / "zapret",
        Path(r"C:\Program Files\zapret"),
        Path(r"C:\Program Files (x86)\zapret"),
        Path.home() / "Desktop" / "zapret",
        Path.home() / "Downloads" / "zapret",
        Path.home() / "Downloads" / "zapret-discord-youtube",
    ]
    configured = configured_zapret_dir()
    if configured is not None and configured not in candidates:
        candidates.insert(0, configured)
    for candidate in candidates:
        if zapret_ready(candidate):
            return candidate
    for drive in ("C", "D", "E", "F", "G"):
        root = Path(f"{drive}:\\")
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if (
                entry.is_dir()
                and "zapret" in entry.name.lower()
                and zapret_ready(entry)
            ):
                return entry
    return None


def _download_file(url: str, target: Path, log) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": SETUP_USER_AGENT}
    )
    try:
        response = _urlopen(request, timeout=120)
    except urllib.error.URLError as exc:
        raise RuntimeError(_download_error_text(exc)) from exc
    with response, target.open("wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        next_marker = 25
        while True:
            chunk = response.read(262144)
            if not chunk:
                break
            handle.write(chunk)
            done += len(chunk)
            if total:
                percent = int(done * 100 / total)
                if percent >= next_marker:
                    log(f"Загрузка: {percent}%")
                    next_marker = percent + 25
    if total and done < total:
        raise RuntimeError("Загрузка прервалась: файл скачан не полностью")


def download_zapret(target: Path, log) -> None:
    """Download the latest release ZIP and unpack it into ``target``."""
    log("Папка zapret не найдена — скачиваю свежий релиз с GitHub…")
    request = urllib.request.Request(
        ZAPRET_RELEASE_API,
        headers={
            "User-Agent": SETUP_USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with _urlopen(request, timeout=60) as response:
            release = json.load(response)
    except urllib.error.URLError as exc:
        raise RuntimeError(_download_error_text(exc)) from exc
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise RuntimeError("GitHub не вернул номер последнего релиза zapret.")

    url = ""
    size = 0
    for item in release.get("assets", []):
        name = str(item.get("name") or "")
        if name.lower().endswith(".zip") and "zapret" in name.lower():
            url = str(item.get("browser_download_url") or "")
            size = int(item.get("size") or 0)
            break
    if not url:
        url = (
            f"https://github.com/{ZAPRET_REPO}/releases/download/{tag}/"
            f"zapret-discord-youtube-{tag}.zip"
        )
    log(
        f"Загружаю zapret {tag}"
        + (f" ({size // (1024 * 1024)} МБ)…" if size else "…")
    )

    work = Path(tempfile.mkdtemp(prefix="zapret-setup-"))
    try:
        archive = work / "zapret.zip"
        _download_file(url, archive, log)
        extract = work / "extract"
        log("Распаковываю архив zapret…")
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extract)

        payload = extract
        entries = list(extract.iterdir())
        if len(entries) == 1 and entries[0].is_dir():
            payload = entries[0]
        if not zapret_ready(payload) and zapret_ready(extract):
            payload = extract
        if not zapret_ready(payload):
            raise RuntimeError("В скачанном архиве zapret нет service.bat.")

        if target.exists() and any(target.iterdir()):
            raise RuntimeError(
                f"Папка {target} уже существует и не пуста, "
                "а service.bat в ней не найден. Укажите другую папку."
            )
        target.mkdir(parents=True, exist_ok=True)
        shutil.copytree(payload, target, dirs_exist_ok=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(f"zapret {tag} распакован в {target}.")


# ------------------------------------------------------- config & shortcuts
def write_config(zapret_dir: Path, autostart: bool) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config_file = CONFIG_DIR / "config.json"
    data: dict = {}
    try:
        loaded = json.loads(config_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        pass
    data["zapret_dir"] = str(zapret_dir)
    if autostart:
        data["start_with_windows"] = True
    elif "start_with_windows" not in data:
        data["start_with_windows"] = False
    tmp = config_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, config_file)


def create_shortcut(install_dir: Path, log) -> str:
    exe = install_dir / "ZapretMonitor.exe"
    icon = install_dir / "assets" / "app.ico"
    script = (
        "$ErrorActionPreference='Stop';"
        "$desktop=[Environment]::GetFolderPath('Desktop');"
        f"$lnk=Join-Path $desktop 'Zapret Monitor.lnk';"
        "$shell=New-Object -ComObject WScript.Shell;"
        "$s=$shell.CreateShortcut($lnk);"
        f"$s.TargetPath={ps_quote(exe)};"
        f"$s.WorkingDirectory={ps_quote(install_dir)};"
        f"$s.IconLocation={ps_quote(icon)};"
        "$s.Description='Zapret Monitor - DPI bypass tracker';"
        "$s.WindowStyle=1;"
        "$s.Save();"
        "Write-Output $lnk"
    )
    code, output = powershell(script, timeout=120)
    if code != 0:
        raise RuntimeError(output or "не удалось создать ярлык")
    log("Ярлык на рабочем столе создан.")
    return output.strip().splitlines()[-1] if output.strip() else ""


def remove_autostart(log) -> None:
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"Unregister-ScheduledTask -TaskName {ps_quote(TASK_NAME)} -Confirm:$false;"
        "$startup=Join-Path ([Environment]::GetFolderPath('Startup')) 'Zapret Monitor.lnk';"
        "Remove-Item -LiteralPath $startup -Force;"
        "Write-Output 'REMOVED'"
    )
    powershell(script, timeout=120)
    log("Автозапуск при входе в Windows отключён.")


def autostart_run_level(install_dir: Path) -> str:
    """Elevate the task only from a folder the current user cannot rewrite.

    A writable folder would let any user-level program swap the exe and run
    as administrator at the next logon. The app asks for elevation itself.
    """
    try:
        resolved = install_dir.resolve()
    except OSError:
        return "Limited"
    protected = os.environ.get("ProgramFiles", r"C:\Program Files")
    try:
        if resolved.is_relative_to(Path(protected).resolve()):
            return "Highest"
    except OSError:
        pass
    return "Limited"


def create_autostart(install_dir: Path, log) -> None:
    exe = install_dir / "ZapretMonitor.exe"
    run_level = autostart_run_level(install_dir)
    script = (
        "$ErrorActionPreference='Stop';"
        "$user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name;"
        f"$action=New-ScheduledTaskAction -Execute {ps_quote(exe)} "
        f"-Argument '--tray' -WorkingDirectory {ps_quote(install_dir)};"
        "$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user;"
        f"$principal=New-ScheduledTaskPrincipal -UserId $user "
        f"-LogonType Interactive -RunLevel {run_level};"
        f"Register-ScheduledTask -TaskName {ps_quote(TASK_NAME)} "
        "-Action $action -Trigger $trigger -Principal $principal "
        "-Description 'Zapret Monitor: запуск при входе в Windows' -Force | Out-Null;"
        "$startup=Join-Path ([Environment]::GetFolderPath('Startup')) 'Zapret Monitor.lnk';"
        "Remove-Item -LiteralPath $startup -Force -ErrorAction SilentlyContinue;"
        "Write-Output 'TASK'"
    )
    code, output = powershell(script, timeout=180)
    if code != 0:
        raise RuntimeError(output or "не удалось зарегистрировать задачу автозапуска")
    log("Автозапуск при входе в Windows включён.")


UNINSTALL_SCRIPT = r"""$ErrorActionPreference = 'SilentlyContinue'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell -Verb RunAs -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`""
    )
    exit
}
$install = Split-Path -Parent $PSCommandPath
if (-not (Test-Path -LiteralPath (Join-Path $install 'ZapretMonitor.exe'))) { exit }
Unregister-ScheduledTask -TaskName 'Zapret Monitor' -Confirm:$false
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Zapret Monitor.lnk'
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Zapret Monitor.lnk'
Remove-Item -LiteralPath $desktop -Force
Remove-Item -LiteralPath $startup -Force
Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ZapretMonitor' -Recurse -Force
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList @(
    '/c', "timeout /t 2 >nul & rmdir /s /q `"$install`""
)
"""


def write_uninstaller(install_dir: Path) -> None:
    script = install_dir / "uninstall.ps1"
    script.write_text(UNINSTALL_SCRIPT, encoding="utf-8-sig")


def register_uninstall(install_dir: Path) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        values = {
            "DisplayName": APP_NAME,
            "DisplayVersion": app_version(install_dir),
            "Publisher": "Zapret Monitor",
            "InstallLocation": str(install_dir),
            "DisplayIcon": str(install_dir / "assets" / "app.ico"),
            "UninstallString": (
                'powershell.exe -NoProfile -ExecutionPolicy Bypass -File '
                f'"{install_dir / "uninstall.ps1"}"'
            ),
            "NoModify": 1,
            "NoRepair": 1,
        }
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD, value)


def app_version(install_dir: Path) -> str:
    """Read the version written next to the bundled executable."""
    marker = install_dir / "version.txt"
    try:
        text = marker.read_text(encoding="utf-8").strip()
        if text:
            return text.splitlines()[0].strip()
    except OSError:
        pass
    path = install_dir / "core" / "__init__.py"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip("\"'")
    except (OSError, IndexError):
        pass
    return "1.0"


class ExistingInstall:
    """An installed copy found on disk."""

    def __init__(self, path: Path, version: str = "") -> None:
        self.path = path
        self.version = version


def monitor_ready(path: Path) -> bool:
    """A folder holds an installed copy when its executable is there."""
    return (path / "ZapretMonitor.exe").is_file()


def _registry_install_dir() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "InstallLocation")
    except OSError:
        return None
    text = str(value).strip()
    return Path(text) if text else None


def configured_zapret_dir() -> Path | None:
    """The zapret folder saved by a previous install, if any."""
    try:
        data = json.loads((CONFIG_DIR / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("zapret_dir") if isinstance(data, dict) else None
    if isinstance(value, str) and value.strip():
        return Path(value.strip())
    return None


def find_installed_monitor() -> ExistingInstall | None:
    """Find an existing Zapret Monitor copy: registry key, then default folder."""
    candidates: list[Path] = []
    registry = _registry_install_dir()
    if registry is not None:
        candidates.append(registry)
    candidates.append(default_install_dir())

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if monitor_ready(candidate):
            return ExistingInstall(candidate, app_version(candidate))
    return None


# -------------------------------------------------------------- installation
def copy_payload(install_dir: Path, log) -> None:
    source = payload_dir()
    if not source.is_dir():
        raise RuntimeError(f"Не найдены файлы приложения: {source}")
    code, output = run(
        ["tasklist.exe", "/FI", "IMAGENAME eq ZapretMonitor.exe", "/FO", "CSV", "/NH"],
        timeout=30,
    )
    if "ZapretMonitor.exe" in output:
        raise RuntimeError(
            "Zapret Monitor уже запущен. Закройте его "
            "(иконка в трее → «Выход») и повторите установку."
        )
    install_dir.mkdir(parents=True, exist_ok=True)
    log(f"Копирую файлы приложения в {install_dir}…")
    shutil.copytree(source, install_dir, dirs_exist_ok=True)


def install(
    install_dir: Path,
    zapret_dir: Path,
    with_git: bool,
    with_shortcut: bool,
    with_autostart: bool,
    launch: bool,
    log,
) -> None:
    if not zapret_dir.is_dir():
        raise RuntimeError(f"Папка zapret не найдена: {zapret_dir}")
    if not zapret_ready(zapret_dir):
        raise RuntimeError(
            f"В папке {zapret_dir} нет service.bat. "
            "Укажите папку с распакованным zapret."
        )

    copy_payload(install_dir, log)
    write_uninstaller(install_dir)
    log("Записываю настройки…")
    write_config(zapret_dir, with_autostart)

    if with_git:
        ensure_git(log)

    if with_shortcut:
        create_shortcut(install_dir, log)
    if with_autostart:
        create_autostart(install_dir, log)

    try:
        register_uninstall(install_dir)
        log("Запись добавлена в «Программы и компоненты».")
    except OSError as exc:
        log(f"Не удалось добавить запись удаления: {exc}")

    if launch:
        exe = install_dir / "ZapretMonitor.exe"
        log("Запускаю Zapret Monitor…")
        subprocess.Popen([str(exe)], cwd=str(install_dir))
    log("Установка завершена.")


# ------------------------------------------------------------------- GUI
class InstallerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.busy = False

        root.title(SETUP_TITLE)
        root.resizable(False, False)
        try:
            root.iconbitmap(default=str(resource_dir() / "assets" / "app.ico"))
        except tk.TclError:
            pass

        frame = ttk.Frame(root, padding=18)
        frame.grid(row=0, column=0, sticky="nsew")

        title = ttk.Label(
            frame,
            text="Zapret Monitor",
            font=("Segoe UI", 16, "bold"),
        )
        title.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(
            frame,
            text="Монитор DPI-обхода с автообновлением и проверками стратегий.",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 10))

        self.existing = find_installed_monitor()
        self.status_label = ttk.Label(
            frame,
            text="",
            wraplength=600,
            justify="left",
        )
        self.status_label.grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(0, 10)
        )

        ttk.Label(frame, text="Папка установки:").grid(row=3, column=0, sticky="w")
        start_dir = self.existing.path if self.existing else default_install_dir()
        self.install_edit = tk.StringVar(value=str(start_dir))
        ttk.Entry(frame, textvariable=self.install_edit, width=52).grid(
            row=3, column=1, sticky="we", padx=8
        )
        ttk.Button(frame, text="Обзор…", command=self.browse_install).grid(
            row=3, column=2, sticky="we"
        )

        ttk.Label(frame, text="Папка zapret:").grid(
            row=4, column=0, sticky="w", pady=(8, 0)
        )
        detected = find_zapret_dir()
        self.zapret_edit = tk.StringVar(
            value=str(detected) if detected else r"C:\zapret"
        )
        ttk.Entry(frame, textvariable=self.zapret_edit, width=52).grid(
            row=4, column=1, sticky="we", padx=8, pady=(8, 0)
        )
        ttk.Button(frame, text="Обзор…", command=self.browse_zapret).grid(
            row=4, column=2, sticky="we", pady=(8, 0)
        )
        ttk.Label(
            frame,
            text=(
                "Папка, где уже лежит распакованный zapret (рядом service.bat, bin, utils), "
                "например C:\\zapret.\n"
                "Не указывайте bin, utils или сам ZIP. Если zapret ещё нет — оставьте "
                "галочку «Скачать zapret с GitHub»."
            ),
            foreground="#555555",
            justify="left",
        ).grid(row=5, column=1, columnspan=2, sticky="w", padx=8)

        options = ttk.LabelFrame(frame, text="Дополнительно", padding=10)
        options.grid(row=6, column=0, columnspan=3, sticky="we", pady=(14, 0))
        self.with_git = tk.BooleanVar(value=True)
        self.with_shortcut = tk.BooleanVar(value=True)
        self.with_autostart = tk.BooleanVar(value=True)
        self.download_zapret = tk.BooleanVar(value=True)
        self.launch = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            options,
            text="Установить Git, если не найден (нужен для git-обновлений)",
            variable=self.with_git,
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text="Создать ярлык на рабочем столе",
            variable=self.with_shortcut,
        ).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text="Запускать при входе в Windows (свёрнутым в трей)",
            variable=self.with_autostart,
        ).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text="Скачать zapret с GitHub, если папка не найдена",
            variable=self.download_zapret,
        ).grid(row=3, column=0, sticky="w")
        ttk.Checkbutton(
            options, text="Запустить после установки", variable=self.launch
        ).grid(row=4, column=0, sticky="w")

        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress.grid(row=7, column=0, columnspan=3, sticky="we", pady=(14, 6))
        self.log_box = tk.Text(
            frame, height=8, width=76, state="disabled", wrap="word", relief="flat",
            background="#14161a", foreground="#c8d2e6", insertbackground="#c8d2e6",
        )
        self.log_box.grid(row=8, column=0, columnspan=3, sticky="we")

        buttons = ttk.Frame(frame)
        buttons.grid(row=9, column=0, columnspan=3, sticky="e", pady=(12, 0))
        self.install_button = ttk.Button(
            buttons, text="Установить", command=self.start_install
        )
        self.install_button.grid(row=0, column=0, padx=(0, 8))
        ttk.Button(buttons, text="Отмена", command=root.destroy).grid(row=0, column=1)

        self.install_edit.trace_add("write", lambda *_args: self._update_install_state())
        self._update_install_state()

        self.root.after(100, self._drain_queue)

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "progress":
                    self.progress["value"] = float(payload)
                elif kind == "done":
                    self.busy = False
                    self.install_button.configure(state="normal")
                elif kind == "error":
                    self.busy = False
                    self.install_button.configure(state="normal")
                    messagebox.showerror(SETUP_TITLE, str(payload), parent=self.root)
                elif kind == "close":
                    self.root.destroy()
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def _append_log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _update_install_state(self) -> None:
        """Show whether the chosen folder already holds a copy."""
        text = self.install_edit.get().strip()
        target = Path(text) if text else None
        if target is not None and monitor_ready(target):
            self.status_label.configure(
                text=(
                    f"В этой папке уже установлен Zapret Monitor "
                    f"{app_version(target)}. Файлы будут обновлены, настройки и "
                    "история проверок сохранятся."
                ),
                foreground="#1a5f2a",
            )
            self.install_button.configure(text="Обновить")
            return
        if self.existing:
            same = False
            if target is not None:
                try:
                    same = target.resolve() == self.existing.path.resolve()
                except OSError:
                    same = False
            if target is None or same:
                message = (
                    f"Найден Zapret Monitor {self.existing.version} в "
                    f"{self.existing.path}."
                )
            else:
                message = (
                    f"Найден Zapret Monitor {self.existing.version} в "
                    f"{self.existing.path}. Выбрана другая папка, там появится "
                    "вторая копия."
                )
            self.status_label.configure(text=message, foreground="#555555")
        else:
            self.status_label.configure(
                text="Zapret Monitor не найден. Будет выполнена новая установка.",
                foreground="#555555",
            )
        self.install_button.configure(text="Установить")

    def browse_install(self) -> None:
        folder = filedialog.askdirectory(
            parent=self.root, title="Папка установки", initialdir=self.install_edit.get()
        )
        if folder:
            self.install_edit.set(folder)

    def browse_zapret(self) -> None:
        folder = filedialog.askdirectory(
            parent=self.root, title="Папка zapret", initialdir=self.zapret_edit.get()
        )
        if folder:
            self.zapret_edit.set(folder)

    def start_install(self) -> None:
        if self.busy:
            return
        install_dir = Path(self.install_edit.get().strip())
        zapret_dir = Path(self.zapret_edit.get().strip())
        allow_download = self.download_zapret.get()
        problem = install_dir_problem(install_dir, zapret_dir)
        if problem:
            messagebox.showerror(SETUP_TITLE, problem, parent=self.root)
            return
        existing = find_installed_monitor()
        if existing is not None and not monitor_ready(install_dir):
            try:
                same = install_dir.resolve() == existing.path.resolve()
            except OSError:
                same = False
            if not same and not messagebox.askyesno(
                SETUP_TITLE,
                f"Zapret Monitor уже установлен в:\n{existing.path} "
                f"({existing.version})\n\nУстановить вторую копию в:\n"
                f"{install_dir}?",
                parent=self.root,
            ):
                return
        if not zapret_ready(zapret_dir) and not allow_download:
            messagebox.showerror(
                SETUP_TITLE,
                f"Папка zapret не найдена:\n{zapret_dir}\n\n"
                "Укажите папку, где лежит service.bat, или включите "
                "«Скачать zapret с GitHub».",
                parent=self.root,
            )
            return
        self.busy = True
        self.install_button.configure(state="disabled")
        options = {
            "with_git": self.with_git.get(),
            "with_shortcut": self.with_shortcut.get(),
            "with_autostart": self.with_autostart.get(),
            "download_zapret": allow_download,
            "launch": self.launch.get(),
        }
        threading.Thread(
            target=self._worker,
            args=(install_dir, zapret_dir, options),
            daemon=True,
        ).start()

    def _worker(self, install_dir: Path, zapret_dir: Path, options: dict) -> None:
        try:
            self.queue.put(("progress", 5))

            def log(message: str) -> None:
                self.queue.put(("log", message))

            log(f"Установка в {install_dir}")
            if not zapret_ready(zapret_dir) and options["download_zapret"]:
                download_zapret(zapret_dir, log)
            self.queue.put(("progress", 30))
            install(
                install_dir,
                zapret_dir,
                options["with_git"],
                options["with_shortcut"],
                options["with_autostart"],
                options["launch"],
                log,
            )
            self.queue.put(("progress", 100))
            log("Готово. Установка завершена.")
            time.sleep(0.6)
            self.queue.put(("done", None))
            self.queue.put(("close", None))
        except Exception as exc:  # noqa: BLE001
            self.queue.put(("error", str(exc)))
            self.queue.put(("done", None))


def install_dir_problem(install_dir: Path, zapret_dir: Path) -> str:
    """Return why the folder cannot hold the monitor, or an empty string."""
    if not str(install_dir).strip() or str(install_dir) == ".":
        return "Укажите папку установки."
    try:
        resolved = install_dir.resolve()
        zapret = zapret_dir.resolve()
    except OSError as exc:
        return f"Не удалось открыть папку установки: {exc}"
    if resolved.parent == resolved:
        return "Нельзя ставить Zapret Monitor в корень диска. Выберите отдельную папку."
    if resolved == zapret or resolved in zapret.parents or zapret in resolved.parents:
        return "Папка установки совпадает с папкой zapret или лежит внутри неё. Выберите другую."
    return ""


def resolve_install_dir(requested: str = "") -> Path:
    """Keep an existing copy in place unless another folder was requested."""
    if requested:
        return Path(requested)
    existing = find_installed_monitor()
    if existing is not None:
        return existing.path
    return default_install_dir()


def silent_install(args: argparse.Namespace) -> int:
    install_dir = resolve_install_dir(args.install_dir)
    zapret_dir = (
        Path(args.zapret_dir)
        if args.zapret_dir
        else (find_zapret_dir() or Path(r"C:\zapret"))
    )

    def log(message: str) -> None:
        print(message, flush=True)

    try:
        if not zapret_ready(zapret_dir) and not args.no_download_zapret:
            download_zapret(zapret_dir, log)
        install(
            install_dir=install_dir,
            zapret_dir=zapret_dir,
            with_git=not args.no_git,
            with_shortcut=not args.no_shortcut,
            with_autostart=not args.no_autostart,
            launch=not args.no_launch,
            log=log,
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"ОШИБКА: {exc}", file=sys.stderr, flush=True)
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=SETUP_TITLE)
    parser.add_argument("--silent", action="store_true", help="установка без окна")
    parser.add_argument("--install-dir", default="")
    parser.add_argument("--zapret-dir", default="")
    parser.add_argument("--no-git", action="store_true")
    parser.add_argument("--no-shortcut", action="store_true")
    parser.add_argument("--no-autostart", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    parser.add_argument(
        "--no-download-zapret",
        action="store_true",
        help="не скачивать zapret, если папка не найдена",
    )
    args = parser.parse_args()
    if args.silent:
        return silent_install(args)

    root = tk.Tk()
    root.configure(background="#f3f3f3")
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    InstallerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
