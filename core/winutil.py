"""Windows helpers: elevation, services, registry, processes."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

from . import sysmon

SERVICE_NAME = "zapret"
STRATEGY_VALUE = "zapret-discord-youtube"
# Upstream 2.x ships bin\winws2.exe, older builds bin\winws.exe.
WINWS_EXE_NAMES = ("winws.exe", "winws2.exe")
CREATE_NO_WINDOW = 0x08000000
AUTOSTART_TASK_NAME = "Zapret Monitor"
_STARTUP_DIR = (
    Path(os.environ.get("APPDATA", ""))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
)
_STARTUP_SHORTCUT = _STARTUP_DIR / "Zapret Monitor.lnk"

_single_instance_handle = None

SERVICE_LABELS = {
    "ABSENT": "не установлена",
    "RUNNING": "работает",
    "STOPPED": "остановлена",
    "START_PENDING": "запускается",
    "STOP_PENDING": "останавливается",
    "PAUSED": "пауза",
    "UNKNOWN": "неизвестно",
}

_SERVICE_STATES = {
    1: "STOPPED",
    2: "START_PENDING",
    3: "STOP_PENDING",
    4: "RUNNING",
    5: "CONTINUE_PENDING",
    6: "PAUSE_PENDING",
    7: "PAUSED",
}


class _ServiceStatus(ctypes.Structure):
    _fields_ = [
        ("dwServiceType", wintypes.DWORD),
        ("dwCurrentState", wintypes.DWORD),
        ("dwControlsAccepted", wintypes.DWORD),
        ("dwWin32ExitCode", wintypes.DWORD),
        ("dwServiceSpecificExitCode", wintypes.DWORD),
        ("dwCheckPoint", wintypes.DWORD),
        ("dwWaitHint", wintypes.DWORD),
    ]


class WindowsError_(RuntimeError):
    pass


def app_dir() -> Path:
    """Directory with the application files (exe dir when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_dir() -> Path:
    """Directory with bundled assets (temp dir for a PyInstaller onefile)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_dir()))
    return Path(__file__).resolve().parents[1]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(script: Path | None = None, args: list[str] | None = None) -> bool:
    """Start this app elevated. Returns True when a new process was spawned."""
    try:
        if getattr(sys, "frozen", False):
            executable = str(Path(sys.executable).resolve())
            params = subprocess.list2cmdline(args or [])
            workdir = str(app_dir())
        else:
            script = Path(script).resolve() if script else Path(sys.argv[0]).resolve()
            params = subprocess.list2cmdline([str(script), *(args or [])])
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            executable = str(pythonw) if pythonw.exists() else sys.executable
            workdir = str(script.parent)
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", executable, params, workdir, 1
        )
        return int(result) > 32
    except Exception:
        return False


def run_elevated(executable: str, args: list[str], workdir: str | None = None) -> bool:
    """Start another program elevated. Returns True when it was launched."""
    try:
        params = subprocess.list2cmdline(args)
        result = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", executable, params, workdir, 1
        )
        return int(result) > 32
    except Exception:
        return False


def acquire_single_instance(name: str = r"Local\ZapretMonitor") -> bool:
    """Return False when another Zapret Monitor instance is already running."""
    global _single_instance_handle
    if _single_instance_handle:
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _single_instance_handle = handle
        return True
    except Exception:
        # Never prevent the app from starting because of a mutex failure.
        return True


def _run(args: list[str], timeout: int = 60, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
        errors="replace" if text else None,
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def _powershell(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    executable = shutil.which("powershell") or r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    wrapped = (
        "$ErrorActionPreference='Stop';"
        "try { [Console]::OutputEncoding=[System.Text.Encoding]::UTF8 } catch {};"
        + script
    )
    return _run([executable, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapped], timeout)


def _service_state_ctypes(name: str) -> str:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenSCManagerW.restype = wintypes.HANDLE
    advapi32.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.OpenServiceW.restype = wintypes.HANDLE
    advapi32.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.QueryServiceStatus.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_ServiceStatus),
    ]
    advapi32.CloseServiceHandle.argtypes = [wintypes.HANDLE]

    handle = advapi32.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        service = advapi32.OpenServiceW(handle, name, 0x0004)  # SERVICE_QUERY_STATUS
        if not service:
            error = ctypes.get_last_error()
            if error == 1060:  # ERROR_SERVICE_DOES_NOT_EXIST
                return "ABSENT"
            raise ctypes.WinError(error)
        try:
            status = _ServiceStatus()
            if not advapi32.QueryServiceStatus(service, ctypes.byref(status)):
                raise ctypes.WinError(ctypes.get_last_error())
            return _SERVICE_STATES.get(status.dwCurrentState, "UNKNOWN")
        finally:
            advapi32.CloseServiceHandle(service)
    finally:
        advapi32.CloseServiceHandle(handle)


def service_state(name: str = SERVICE_NAME) -> str:
    """Return ABSENT/RUNNING/STOPPED/... without relying on localized sc.exe text."""
    try:
        return _service_state_ctypes(name)
    except Exception:
        pass
    script = (
        f"$s = Get-Service -Name '{name}' -ErrorAction SilentlyContinue; "
        "if ($null -eq $s) { 'ABSENT' } else { $s.Status.ToString().ToUpperInvariant() }"
    )
    try:
        completed = _powershell(script, timeout=30)
        value = (completed.stdout or "").strip().splitlines()
        state = value[-1].strip().upper() if value else ""
        if state:
            return state
    except Exception:
        pass
    return "UNKNOWN"


def wait_service(name: str, target: str, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if service_state(name) == target:
            return True
        time.sleep(0.5)
    return service_state(name) == target


def start_service(name: str = SERVICE_NAME, timeout: float = 30.0) -> bool:
    if service_state(name) == "ABSENT":
        return False
    _run(["sc.exe", "start", name], timeout=30)
    return wait_service(name, "RUNNING", timeout)


def stop_service(name: str = SERVICE_NAME, timeout: float = 40.0) -> bool:
    state = service_state(name)
    if state == "ABSENT":
        return True
    if state == "STOPPED":
        return True
    _run(["sc.exe", "stop", name], timeout=30)
    return wait_service(name, "STOPPED", timeout)


DRIVER_NAME = "WinDivert"


def stop_driver(name: str = DRIVER_NAME, timeout: float = 20.0) -> bool:
    """Stop the WinDivert kernel driver so bin\\WinDivert64.sys is not locked."""
    if service_state(name) != "RUNNING":
        return False
    _run(["sc.exe", "stop", name], timeout=30)
    wait_service(name, "STOPPED", timeout)
    return True


def start_driver(name: str = DRIVER_NAME, timeout: float = 20.0) -> bool:
    state = service_state(name)
    if state == "RUNNING":
        return True
    if state == "ABSENT":
        return False
    _run(["sc.exe", "start", name], timeout=30)
    return wait_service(name, "RUNNING", timeout)


def installed_strategy() -> str | None:
    """Strategy name stored by service.bat (without .bat), e.g. "general (ALT4)"."""
    path = rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, _ = winreg.QueryValueEx(key, STRATEGY_VALUE)
        value = str(value).strip()
        return value or None
    except OSError:
        return None


def service_image_path(name: str = SERVICE_NAME) -> str | None:
    """Raw ``ImagePath`` of the service, or None when it is not installed."""
    path = rf"SYSTEM\CurrentControlSet\Services\{name}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, _ = winreg.QueryValueEx(key, "ImagePath")
        text = str(value).strip()
        return text or None
    except OSError:
        return None


def service_binary(name: str = SERVICE_NAME) -> Path | None:
    """Executable the service would start (first token of ``ImagePath``)."""
    image = service_image_path(name)
    if not image:
        return None
    text = os.path.expandvars(image.lstrip())
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return Path(text[1:end])
    # Unquoted path with spaces: take the longest prefix that ends with .exe.
    index = text.lower().find(".exe")
    if index != -1 and " " in text[:index]:
        candidate = Path(text[: index + 4])
        if candidate.is_file():
            return candidate
    first = text.split(" ")[0].strip()
    return Path(first) if first else None


def service_binary_missing(name: str = SERVICE_NAME) -> bool:
    """True when the service points at an executable that no longer exists.

    This happens after an update that renames the binary (upstream 1.x used
    ``winws.exe``, 2.x uses ``winws2.exe``): the service then cannot start and
    the monitor would keep reporting it as stopped.
    """
    if service_state(name) == "ABSENT":
        return False
    binary = service_binary(name)
    return bool(binary) and not binary.is_file()


def service_candidate_binary(root: str | Path) -> Path | None:
    """An existing bypass binary in the zapret folder, if any."""
    bin_dir = Path(root) / "bin"
    for name in reversed(WINWS_EXE_NAMES):  # prefer the newest naming (winws2.exe)
        candidate = bin_dir / name
        if candidate.is_file():
            return candidate
    return None


def service_needs_reinstall(root: str | Path) -> bool:
    """True when the installed service does not match the files on disk.

    Two real cases after an upstream update:

    * the ``ImagePath`` points at a binary that no longer exists (1.x service
      after a 2.x update removed ``bin\\winws.exe``);
    * the binary still exists but the release ships a newer one
      (``bin\\winws2.exe``), so the service would keep running the old build
      with the old command line.
    """
    if service_state() == "ABSENT":
        return False
    candidate = service_candidate_binary(root)
    if candidate is None:
        return False
    binary = service_binary()
    if binary is None or not binary.is_file():
        return True
    return binary.name.lower() != candidate.name.lower()


def winws_exe_names() -> list[str]:
    """Names of running bypass processes: ``winws.exe`` and/or ``winws2.exe``.

    Upstream 2.x renamed the binary to ``winws2.exe``; older builds keep
    ``winws.exe``.  Both must be recognised, otherwise a healthy service looks
    stopped.
    """
    try:
        return [name for name in WINWS_EXE_NAMES if sysmon.enumerate_pids(name)]
    except Exception:  # noqa: BLE001 - never report "stopped" on a probe error
        pass
    try:
        completed = _run(["tasklist.exe", "/FO", "CSV", "/NH"], timeout=20)
        text = (completed.stdout or "").lower()
        return [name for name in WINWS_EXE_NAMES if f'"{name}"' in text]
    except Exception:
        return []


def winws_running() -> bool:
    return bool(winws_exe_names())


def kill_winws() -> None:
    """Terminate orphan bypass processes left behind by a crashed service."""
    for name in WINWS_EXE_NAMES:
        try:
            _run(["taskkill.exe", "/IM", name, "/F"], timeout=20)
        except Exception:
            pass


def open_folder(path: str | Path) -> None:
    os.startfile(str(path))  # type: ignore[attr-defined]


def desktop_shortcut_path() -> Path:
    """Resolve the user's Desktop folder (OneDrive redirection included)."""
    try:
        completed = _powershell("[Environment]::GetFolderPath('Desktop')", timeout=20)
        lines = [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
        if lines:
            return Path(lines[-1]) / "Zapret Monitor.lnk"
    except Exception:
        pass
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "Zapret Monitor.lnk"


def create_desktop_shortcut(icon_path: str | Path | None = None) -> str:
    """Create (or refresh) the desktop shortcut without a helper script."""
    target_dir = app_dir()
    if getattr(sys, "frozen", False):
        target = str(Path(sys.executable).resolve())
        arguments = ""
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        target = str(pythonw) if pythonw.exists() else sys.executable
        arguments = f'"{target_dir / "app.py"}"'
    icon = Path(icon_path) if icon_path else resource_dir() / "assets" / "app.ico"
    lnk = desktop_shortcut_path()
    script = (
        "$ErrorActionPreference='Stop';"
        "$shell=New-Object -ComObject WScript.Shell;"
        f"$lnk=$shell.CreateShortcut({_ps_quote(lnk)});"
        f"$lnk.TargetPath={_ps_quote(target)};"
        f"$lnk.Arguments={_ps_quote(arguments)};"
        f"$lnk.WorkingDirectory={_ps_quote(target_dir)};"
        f"$lnk.IconLocation={_ps_quote(icon)};"
        "$lnk.Description='Zapret Monitor - DPI bypass tracker';"
        "$lnk.WindowStyle=1;"
        "$lnk.Save();"
        "'OK'"
    )
    _run_powershell_checked(script, timeout=120)
    return str(lnk)


def _ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _run_powershell_checked(script: str, timeout: int = 120) -> str:
    completed = _powershell(script, timeout=timeout)
    output = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode != 0:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        detail = lines[-1] if lines else f"код {completed.returncode}"
        raise WindowsError_(detail)
    return output


def start_with_windows_enabled() -> bool:
    """True when either the logon task or the legacy startup shortcut exists."""
    if _STARTUP_SHORTCUT.exists():
        return True
    try:
        output = _run_powershell_checked(
            "if (Get-ScheduledTask -TaskName "
            f"{_ps_quote(AUTOSTART_TASK_NAME)} -ErrorAction SilentlyContinue) "
            "{ 'YES' } else { 'NO' }",
            timeout=30,
        )
    except Exception:
        return False
    return "YES" in output.upper()


def set_start_with_windows(enabled: bool) -> str:
    """Enable/disable autostart via a logon Scheduled Task.

    The task runs with highest privileges, so the app starts elevated without a
    UAC prompt and scheduled DPI tests can stop/start the service. The app is
    launched with ``--tray`` so it goes straight to the notification area.
    """
    if not is_admin():
        raise WindowsError_(
            "Для изменения автозапуска нужны права администратора. "
            "Перезапустите приложение от имени администратора."
        )

    if enabled:
        if getattr(sys, "frozen", False):
            executable = str(Path(sys.executable).resolve())
            argument = "--tray"
            app_dir_path = app_dir()
        else:
            app_dir_path = app_dir()
            app_path = app_dir_path / "app.py"
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            executable = str(pythonw) if pythonw.exists() else sys.executable
            argument = f'"{app_path}" --tray'
        script = (
            "$ErrorActionPreference='Stop';"
            "$user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name;"
            f"$action=New-ScheduledTaskAction -Execute {_ps_quote(executable)} "
            f"-Argument {_ps_quote(argument)} "
            f"-WorkingDirectory {_ps_quote(app_dir_path)};"
            "$trigger=New-ScheduledTaskTrigger -AtLogOn -User $user;"
            "$principal=New-ScheduledTaskPrincipal -UserId $user "
            "-LogonType Interactive -RunLevel Highest;"
            f"Register-ScheduledTask -TaskName {_ps_quote(AUTOSTART_TASK_NAME)} "
            "-Action $action -Trigger $trigger -Principal $principal "
            "-Description 'Zapret Monitor: запуск при входе в Windows' "
            "-Force | Out-Null;"
            f"Remove-Item -LiteralPath {_ps_quote(_STARTUP_SHORTCUT)} "
            "-Force -ErrorAction SilentlyContinue;"
            "'TASK'"
        )
        _run_powershell_checked(script, timeout=120)
        return "task"

    script = (
        "$ErrorActionPreference='Continue';"
        f"Unregister-ScheduledTask -TaskName {_ps_quote(AUTOSTART_TASK_NAME)} "
        "-Confirm:$false -ErrorAction SilentlyContinue;"
        f"Remove-Item -LiteralPath {_ps_quote(_STARTUP_SHORTCUT)} "
        "-Force -ErrorAction SilentlyContinue;"
        "'REMOVED'"
    )
    _run_powershell_checked(script, timeout=60)
    return "removed"
