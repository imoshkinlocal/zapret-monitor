"""Per-process resource usage for the running strategy (``winws``/``winws2``).

The module uses only Win32 APIs through ``ctypes`` so the frozen application
needs no extra dependency.  A sampler keeps the previous CPU/IO counters and
turns them into percentages and per-second rates.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import time
from dataclasses import dataclass, field

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
PROCESS_ACCESS = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ

# Upstream 1.x runs winws.exe, 2.x runs winws2.exe.
DEFAULT_EXE_NAMES = ("winws.exe", "winws2.exe")


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.Process32FirstW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESSENTRY32W),
]
kernel32.Process32NextW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESSENTRY32W),
]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetProcessTimes.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
    ctypes.POINTER(wintypes.FILETIME),
]
kernel32.GetProcessIoCounters.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(IO_COUNTERS),
]
kernel32.GetProcessHandleCount.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.DWORD),
]
psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
    wintypes.DWORD,
]
kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]


@dataclass
class ProcessStats:
    running: bool
    exe_name: str = ""
    pids: list[int] = field(default_factory=list)
    cpu_percent: float = 0.0
    working_set_mb: float = 0.0
    private_mb: float = 0.0
    read_bps: float = 0.0
    write_bps: float = 0.0
    read_total_mb: float = 0.0
    write_total_mb: float = 0.0
    threads: int = 0
    handles: int = 0
    denied: bool = False
    measured: bool = False


def _filetime_seconds(value: wintypes.FILETIME) -> float:
    ticks = (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)
    return ticks / 10_000_000.0


def _process_entries(exe_name: str | tuple[str, ...] | list[str]) -> list[tuple[int, str, int]]:
    """Return ``(pid, exe_name, thread_count)`` for every matching process.

    ``exe_name`` may be a single name or several (upstream 1.x runs
    ``winws.exe``, 2.x runs ``winws2.exe``).
    """
    wanted = (
        {exe_name.lower()}
        if isinstance(exe_name, str)
        else {str(name).lower() for name in exe_name}
    )
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return []
    entries: list[tuple[int, str, int]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            name = entry.szExeFile.lower()
            if name in wanted:
                entries.append((int(entry.th32ProcessID), name, int(entry.cntThreads)))
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return entries


def enumerate_pids(exe_name: str | tuple[str, ...] = DEFAULT_EXE_NAMES) -> list[int]:
    return [pid for pid, _name, _threads in _process_entries(exe_name)]


def total_ram_mb() -> float:
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    try:
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return float(status.ullTotalPhys) / (1024 * 1024)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _open_process(pid: int):
    handle = kernel32.OpenProcess(PROCESS_ACCESS, False, pid)
    return handle or None


def _cpu_seconds(handle) -> float | None:
    created = wintypes.FILETIME()
    exited = wintypes.FILETIME()
    kernel = wintypes.FILETIME()
    user = wintypes.FILETIME()
    if not kernel32.GetProcessTimes(
        handle,
        ctypes.byref(created),
        ctypes.byref(exited),
        ctypes.byref(kernel),
        ctypes.byref(user),
    ):
        return None
    return _filetime_seconds(kernel) + _filetime_seconds(user)


def _memory_counters(handle) -> PROCESS_MEMORY_COUNTERS_EX | None:
    counters = PROCESS_MEMORY_COUNTERS_EX()
    counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
    if not psapi.GetProcessMemoryInfo(
        handle, ctypes.byref(counters), counters.cb
    ):
        return None
    return counters


def _io_counters(handle) -> IO_COUNTERS | None:
    counters = IO_COUNTERS()
    if not kernel32.GetProcessIoCounters(handle, ctypes.byref(counters)):
        return None
    return counters


def _handle_count(handle) -> int:
    value = wintypes.DWORD()
    if kernel32.GetProcessHandleCount(handle, ctypes.byref(value)):
        return int(value.value)
    return 0


class ProcessSampler:
    """Turn raw process counters into CPU percent and disk rates."""

    def __init__(self, exe_name: str | tuple[str, ...] = DEFAULT_EXE_NAMES):
        self.exe_names = (exe_name,) if isinstance(exe_name, str) else tuple(exe_name)
        self._previous: dict[int, tuple[float, int, int]] = {}
        self._previous_at: float | None = None
        self._cpu_count = os.cpu_count() or 1

    def sample(self) -> ProcessStats:
        now = time.perf_counter()
        entries = _process_entries(self.exe_names)
        if not entries:
            self._previous = {}
            self._previous_at = now
            return ProcessStats(running=False, exe_name=self.exe_names[0])

        pids = [pid for pid, _name, _threads in entries]
        exe_name = entries[0][1]
        threads = sum(count for _pid, _name, count in entries)
        elapsed = None if self._previous_at is None else now - self._previous_at
        current: dict[int, tuple[float, int, int]] = {}
        working_set = 0
        private = 0
        read_total = 0
        write_total = 0
        handles = 0
        delta_cpu = 0.0
        delta_read = 0
        delta_write = 0
        measured = False

        for pid in pids:
            handle = _open_process(pid)
            if not handle:
                continue
            try:
                cpu = _cpu_seconds(handle)
                io = _io_counters(handle)
                memory = _memory_counters(handle)
                if cpu is None or io is None or memory is None:
                    continue
                read_bytes = int(io.ReadTransferCount)
                write_bytes = int(io.WriteTransferCount)
                current[pid] = (cpu, read_bytes, write_bytes)
                working_set += int(memory.WorkingSetSize)
                private += int(memory.PrivateUsage)
                read_total += read_bytes
                write_total += write_bytes
                handles += _handle_count(handle)
                previous = self._previous.get(pid)
                if previous is not None and elapsed and elapsed > 0:
                    measured = True
                    delta_cpu += max(0.0, cpu - previous[0])
                    delta_read += max(0, read_bytes - previous[1])
                    delta_write += max(0, write_bytes - previous[2])
            finally:
                kernel32.CloseHandle(handle)

        self._previous = current
        self._previous_at = now

        if not current:
            return ProcessStats(
                running=True,
                exe_name=exe_name,
                pids=pids,
                threads=threads,
                denied=True,
            )

        cpu_percent = 0.0
        read_bps = 0.0
        write_bps = 0.0
        if measured and elapsed and elapsed > 0:
            cpu_percent = min(
                100.0, delta_cpu / (elapsed * self._cpu_count) * 100.0
            )
            read_bps = delta_read / elapsed
            write_bps = delta_write / elapsed

        return ProcessStats(
            running=True,
            exe_name=exe_name,
            pids=pids,
            cpu_percent=cpu_percent,
            working_set_mb=working_set / (1024 * 1024),
            private_mb=private / (1024 * 1024),
            read_bps=read_bps,
            write_bps=write_bps,
            read_total_mb=read_total / (1024 * 1024),
            write_total_mb=write_total / (1024 * 1024),
            threads=threads,
            handles=handles,
            measured=measured,
        )
