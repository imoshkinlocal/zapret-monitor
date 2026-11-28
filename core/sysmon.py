"""Find running ``winws``/``winws2`` processes through Win32 APIs."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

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
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _process_entries(
    exe_name: str | tuple[str, ...] | list[str],
) -> list[tuple[int, str, int]]:
    """Return ``(pid, exe_name, thread_count)`` for every matching process."""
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


def enumerate_pids(
    exe_name: str | tuple[str, ...] = DEFAULT_EXE_NAMES,
) -> list[int]:
    return [pid for pid, _name, _threads in _process_entries(exe_name)]
