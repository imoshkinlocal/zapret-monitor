"""Headless execution of the upstream test script and service installation."""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from . import winutil
from .results import TestResult, find_result_file, parse_result_file
from .strategies import normalize, strategy_index

HEADLESS_NAME = "test zapret.autogui.ps1"
CREATE_NO_WINDOW = 0x08000000

_HEADER = """$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
"""

_REPLACEMENTS = {
    "Wait-AnyKey": """function Wait-AnyKey {
    param([string]$message = "")
}""",
    "Read-TestType": """function Read-TestType {
    if ($env:ZAPRET_AG_TYPE -eq 'standard') { return 'standard' }
    return 'dpi'
}""",
    "Read-ModeSelection": """function Read-ModeSelection {
    if ($env:ZAPRET_AG_MODE -eq 'select') { return 'select' }
    return 'all'
}""",
    "Read-ConfigSelection": """function Read-ConfigSelection {
    param([array]$allFiles)
    $want = $env:ZAPRET_AG_CONFIGS
    if (-not [string]::IsNullOrWhiteSpace($want)) {
        $names = $want -split '\\|'
        $selected = @()
        foreach ($name in $names) {
            foreach ($file in $allFiles) {
                if ($file.Name -ieq $name) { $selected += $file; break }
            }
        }
        if ($selected.Count -gt 0) { return $selected }
        Write-Host "[WARN] Requested configs not found, running all." -ForegroundColor Yellow
    }
    return $allFiles
}""",
    "Test-ZapretServiceConflict": """function Test-ZapretServiceConflict {
    return $false
}""",
}


class TestRunError(RuntimeError):
    pass


@dataclass
class TestRun:
    result: TestResult | None
    exit_code: int
    cancelled: bool = False
    log_tail: list[str] = field(default_factory=list)


def test_script_path(zapret_dir: str | Path) -> Path:
    return Path(zapret_dir) / "utils" / "test zapret.ps1"


def headless_script_path(zapret_dir: str | Path) -> Path:
    return Path(zapret_dir) / "utils" / HEADLESS_NAME


def _replace_function(text: str, name: str, replacement: str) -> str:
    pattern = re.compile(r"(?ms)^function\s+" + re.escape(name) + r"\s*\{.*?^\}")
    updated, count = pattern.subn(lambda _match: replacement, text, count=1)
    if count != 1:
        raise TestRunError(
            f"Не удалось адаптировать функцию {name} в тестовом скрипте. "
            "Похоже, апстрим изменил его структуру."
        )
    return updated


_PROGRESS_MARKER = "[monitor-progress]"


def _inject_target_progress(text: str) -> str:
    """Print a ``done/total`` line after each finished target.

    Only the generated headless copy is changed; the upstream script on disk is
    left untouched.  The GUI parses these lines to fill the progress bar during
    single-strategy (quick) checks.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    patterns = (
        (
            r"(?m)^([ \t]*)\$results \+= \$res[ \t]*\r?$",
            "$results",
            "$runspaces",
        ),
        (
            r"(?m)^([ \t]*)\$targetResults \+= \$rs\.Powershell\.EndInvoke\(\$rs\.Handle\)[ \t]*\r?$",
            "$targetResults",
            "$runspaces",
        ),
    )
    for pattern, done_var, total_var in patterns:
        text = re.sub(
            pattern,
            lambda match: (
                match.group(0)
                + newline
                + match.group(1)
                + f'Write-Host "{_PROGRESS_MARKER} $({done_var}.Count)/$({total_var}.Count)"'
            ),
            text,
        )
    return text


def build_headless_script(zapret_dir: str | Path) -> Path:
    source = test_script_path(zapret_dir)
    if not source.is_file():
        raise TestRunError(f"Не найден тестовый скрипт: {source}")

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        text = handle.read()

    for name, replacement in _REPLACEMENTS.items():
        text = _replace_function(text, name, replacement)
    text = _inject_target_progress(text)

    target = headless_script_path(zapret_dir)
    temp = target.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as handle:
        handle.write(_HEADER)
        handle.write(text)
    os.replace(temp, target)
    return target


def restore_ipset(zapret_dir: str | Path) -> None:
    """Undo the ipset switch if a test run was killed in the middle."""
    root = Path(zapret_dir)
    lists = root / "lists"
    current = lists / "ipset-all.txt"
    backup = lists / "ipset-all.test-backup.txt"
    flag = root / "ipset_switched.flag"
    try:
        if backup.exists():
            os.replace(backup, current)
        if flag.exists():
            flag.unlink()
    except OSError:
        pass


def _kill_winws() -> None:
    for name in winutil.WINWS_EXE_NAMES:
        try:
            subprocess.run(
                ["taskkill.exe", "/IM", name, "/F"],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                timeout=20,
            )
        except Exception:
            pass


def _config_filename(name: str) -> str:
    clean = normalize(name)
    return clean if clean.lower().endswith(".bat") else clean + ".bat"


def run_test(
    zapret_dir: str | Path,
    *,
    test_type: str = "dpi",
    mode: str = "all",
    configs: list[str] | None = None,
    on_line=None,
    cancel: threading.Event | None = None,
) -> TestRun:
    root = Path(zapret_dir)
    script = build_headless_script(root)
    results_dir = root / "utils" / "test results"

    env = os.environ.copy()
    env["ZAPRET_AG_TYPE"] = test_type
    env["ZAPRET_AG_MODE"] = mode
    env["ZAPRET_AG_CONFIGS"] = "|".join(_config_filename(item) for item in (configs or []))
    env["NO_UPDATE_CHECK"] = "1"

    powershell = (
        r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        if Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe").exists()
        else "powershell.exe"
    )
    args = [
        powershell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
    ]

    started = time.time()
    tail: deque[str] = deque(maxlen=120)
    before_results = (
        {item.name for item in results_dir.glob("test_results_*.txt")}
        if results_dir.is_dir()
        else set()
    )

    def emit(line: str) -> None:
        clean = line.rstrip("\r\n")
        if not clean:
            return
        tail.append(clean)
        if on_line:
            try:
                on_line(clean)
            except Exception:
                pass

    emit(
        "[monitor] Запуск теста: "
        f"type={test_type}, mode={mode}, configs={len(configs) if configs else 'all'}"
    )
    process = subprocess.Popen(
        args,
        cwd=str(root),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=CREATE_NO_WINDOW,
    )

    def reader() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            emit(line)

    thread = threading.Thread(target=reader, name="zapret-test-reader", daemon=True)
    thread.start()

    cancelled = False
    while process.poll() is None:
        if cancel is not None and cancel.is_set():
            cancelled = True
            emit("[monitor] Отмена: завершаю тест...")
            try:
                process.kill()
            except Exception:
                pass
            break
        time.sleep(0.4)

    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass
    thread.join(timeout=5)

    if cancelled:
        _kill_winws()
        restore_ipset(root)

    result_path = find_result_file(results_dir, started)
    if results_dir.is_dir():
        fresh = [
            item
            for item in results_dir.glob("test_results_*.txt")
            if item.name not in before_results
        ]
        if fresh:
            result_path = max(fresh, key=lambda item: item.stat().st_mtime)
    result = parse_result_file(result_path) if result_path else None

    if result is not None:
        emit(f"[monitor] Результат: {result.path}")

    return TestRun(
        result=result,
        exit_code=process.returncode if process.returncode is not None else -1,
        cancelled=cancelled,
        log_tail=list(tail),
    )


def _kill_process_tree(pid: int) -> None:
    try:
        subprocess.run(
            ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
            timeout=20,
        )
    except Exception:
        pass


def _close_stdin(process: subprocess.Popen) -> None:
    try:
        if process.stdin is not None:
            process.stdin.close()
    except (OSError, ValueError):
        pass


def install_strategy(zapret_dir: str | Path, name: str, log=None, timeout: int = 180) -> str:
    """Reinstall the Windows service with the selected strategy via service.bat.

    ``service.bat`` finishes the install flow with an interactive ``pause`` and
    then returns to its menu, so waiting for the process to exit can hang. We
    feed the two required answers, wait until the service really exists with
    the requested strategy, and then terminate the process tree.
    """
    root = Path(zapret_dir)
    index = strategy_index(root, name)
    if index is None:
        raise TestRunError(f"Стратегия {name} не найдена в {root}")

    service_bat = root / "service.bat"
    if not service_bat.is_file():
        raise TestRunError(f"Не найден service.bat: {service_bat}")

    target = normalize(name)
    if log:
        log(f"[monitor] Установка стратегии {target} (пункт {index})...")

    # The old service must be down before service.bat deletes and re-creates it.
    if winutil.service_state() == "RUNNING":
        winutil.stop_service()

    env = os.environ.copy()
    env["NO_UPDATE_CHECK"] = "1"
    command = f'cmd.exe /c ""{service_bat}" admin"'
    process = subprocess.Popen(
        command,
        cwd=str(root),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=CREATE_NO_WINDOW,
    )

    tail: deque[str] = deque(maxlen=200)
    tail_lock = threading.Lock()

    def snapshot() -> list[str]:
        with tail_lock:
            return list(tail)

    def reader() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            clean = line.rstrip("\r\n")
            if not clean:
                continue
            with tail_lock:
                tail.append(clean)
            if log:
                try:
                    log(clean)
                except Exception:
                    pass

    thread = threading.Thread(target=reader, name="zapret-install-reader", daemon=True)
    thread.start()

    def wait_until(predicate, wait_timeout: float) -> bool:
        end = time.monotonic() + wait_timeout
        while time.monotonic() < end:
            if predicate():
                return True
            if process.poll() is not None:
                return False
            time.sleep(0.2)
        return False

    def strategy_list_printed() -> bool:
        lines = snapshot()
        marker = -1
        for position, line in enumerate(lines):
            if "Pick one of the options" in line:
                marker = position
        if marker < 0:
            return False
        return any(line.strip().lower().startswith("0. exit") for line in lines[marker + 1 :])

    confirmed = False
    deadline = time.monotonic() + timeout
    try:
        # menu: "1" (Install Service), then wait for the config list before
        # answering: a child powershell inherits stdin and would swallow the
        # buffered answer otherwise.
        assert process.stdin is not None
        process.stdin.write("1\n")
        process.stdin.flush()
        wait_until(strategy_list_printed, 30)
        process.stdin.write(f"{index}\n")
        process.stdin.flush()

        baseline = normalize(winutil.installed_strategy())
        seen_down = False
        saw_install_marker = False

        while time.monotonic() < deadline:
            state = winutil.service_state()
            if state in ("ABSENT", "STOPPED", "STOP_PENDING"):
                seen_down = True
            if not saw_install_marker and any(
                "Final args:" in line for line in snapshot()
            ):
                saw_install_marker = True
            current = normalize(winutil.installed_strategy())
            if (
                current == target
                and state == "RUNNING"
                and (seen_down or saw_install_marker or current != baseline)
            ):
                confirmed = True
                break
            if process.poll() is not None and state != "RUNNING":
                break
            time.sleep(0.5)

        if confirmed:
            winutil.wait_service(winutil.SERVICE_NAME, "RUNNING", timeout=45)
    finally:
        _close_stdin(process)
        _kill_process_tree(process.pid)
        thread.join(timeout=5)

    actual = normalize(winutil.installed_strategy())
    if not confirmed or actual != target:
        detail = "\n".join(snapshot()[-15:])
        raise TestRunError(
            f"Стратегия не установилась: ожидалась {target}, в реестре {actual or '—'}. "
            f"Состояние службы: {winutil.service_state()}.\n{detail}"
        )

    if winutil.service_state() != "RUNNING":
        winutil.start_service()

    if log:
        log(f"[monitor] Служба переустановлена: {actual}")
    return actual
