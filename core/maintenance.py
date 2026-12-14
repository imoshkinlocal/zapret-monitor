"""Maintenance actions mirrored from zapret's ``service.bat``.

The upstream menu offers ipset/hosts updates, ipset and game filters, the
auto-update flag, active-fake replacement and diagnostics.  The monitor used to
only install strategies and run tests; these helpers bring the rest of that
functionality into the GUI.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import time
import urllib.error
import urllib.request
import winreg
from dataclasses import dataclass
from pathlib import Path

from . import winutil
from .config import DATA_DIR

RAW_BASE = "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/.service"
IPSET_URL = f"{RAW_BASE}/ipset-service.txt"
HOSTS_URL = f"{RAW_BASE}/hosts"
USER_AGENT = "ZapretMonitor/1.0 (+https://github.com/Flowseal/zapret-discord-youtube)"

NONE_IP = "203.0.113.113/32"
HOSTS_BEGIN = "# >>> zapret-discord-youtube hosts (Zapret Monitor) >>>"
HOSTS_END = "# <<< zapret-discord-youtube hosts (Zapret Monitor) <<<"
HOSTS_PATH = (
    Path(os.environ.get("SystemRoot", r"C:\Windows"))
    / "System32"
    / "drivers"
    / "etc"
    / "hosts"
)
# Entries the user wants to keep on top of the upstream list.  Stored outside
# the zapret folder so hosts updates and zapret updates never drop them.
EXTRA_HOSTS_FILE = DATA_DIR / "hosts-extra.txt"
DISCORD_VOICE_IP = "104.25.158.178"
DISCORD_VOICE_RANGE = (10000, 10199)
CREATE_NO_WINDOW = 0x08000000

GAME_MODES = {
    "disabled": "Отключён",
    "all": "TCP и UDP",
    "tcp": "только TCP",
    "udp": "только UDP",
}
YOUTUBE_WS_MODES = {
    "disabled": "Выключен",
    "ws-fake": "ws-fake — фейк и перестановка",
    "ws-disorder": "ws-disorder — перестановка (по умолчанию)",
    "ws-disorder2": "ws-disorder2 — перестановка, другой набор позиций",
}
DEFAULT_YOUTUBE_WS_MODE = "ws-disorder"
DEFAULT_TCP_RANGE = "1024-65535"
DEFAULT_UDP_RANGE = "1024-65535"


class MaintenanceError(RuntimeError):
    pass


class HostsPermissionError(MaintenanceError):
    """Hosts exists but the current process may not write it."""


@dataclass(frozen=True)
class CheckItem:
    """One environment check result shown to the user."""

    level: str
    title: str
    detail: str = ""
    action: str = ""

    @property
    def text(self) -> str:
        parts = [self.title]
        if self.detail:
            parts.append(self.detail)
        if self.action:
            parts.append(self.action)
        return ". ".join(part.rstrip(".") for part in parts) + "."


# ------------------------------------------------------------------ network
def _download_text(url: str, timeout: int = 30) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MaintenanceError(f"Не удалось скачать {url}: {exc}") from exc
    return raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _run(args: list[str], timeout: int = 60) -> tuple[int, str]:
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
        return completed.returncode, (completed.stdout or "") + (completed.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


# -------------------------------------------------------------------- files
def lists_dir(root: str | Path) -> Path:
    return Path(root) / "lists"


def ipset_path(root: str | Path) -> Path:
    return lists_dir(root) / "ipset-all.txt"


def ipset_backup_path(root: str | Path) -> Path:
    return lists_dir(root) / "ipset-all.txt.backup"


def ipset_status(root: str | Path) -> str:
    """``loaded`` (real list), ``none`` (dummy ip) or ``any`` (empty file)."""
    path = ipset_path(root)
    try:
        lines = [
            line.strip()
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip()
        ]
    except OSError:
        return "missing"
    if not lines:
        return "any"
    if any(line.startswith(NONE_IP) for line in lines):
        return "none"
    return "loaded"


def set_ipset_mode(root: str | Path, mode: str) -> None:
    path = ipset_path(root)
    backup = ipset_backup_path(root)
    status = ipset_status(root)
    if mode == "loaded":
        if status == "loaded":
            return
        if not backup.is_file():
            raise MaintenanceError(
                "Нет сохранённого списка ipset-all.txt — сначала обновите список."
            )
        path.unlink(missing_ok=True)
        backup.replace(path)
        return
    if mode not in ("none", "any"):
        raise MaintenanceError(f"Неизвестный режим ipset: {mode}")
    if status == "loaded":
        backup.unlink(missing_ok=True)
        path.replace(backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{NONE_IP}\n" if mode == "none" else "", encoding="utf-8")


def update_ipset(root: str | Path, log=None) -> int:
    text = _download_text(IPSET_URL)
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if len(lines) < 2:
        raise MaintenanceError("Скачанный список ipset пуст или повреждён.")
    path = ipset_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if ipset_status(root) == "loaded":
        # Keep the previous real list so "loaded" mode can be restored.
        shutil.copy2(path, ipset_backup_path(root))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if log:
        log(f"[monitor] ipset обновлён: {len(lines)} адресов.")
    return len(lines)


# ------------------------------------------------------------- game filter
def _game_flag(root: str | Path) -> Path:
    return Path(root) / "utils" / "game_filter.enabled"


def game_filter_status(root: str | Path) -> dict[str, str]:
    data = {
        "mode": "disabled",
        "tcp": DEFAULT_TCP_RANGE,
        "udp": DEFAULT_UDP_RANGE,
    }
    flag = _game_flag(root)
    if not flag.is_file():
        return data
    try:
        text = flag.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    for line in text.splitlines():
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if key == "mode":
            data["mode"] = value.lower() or "disabled"
        elif key == "all":
            data["mode"] = "all"
        elif key == "tcp":
            if value:
                data["tcp"] = value
            else:
                data["mode"] = "tcp"
        elif key == "udp":
            if value:
                data["udp"] = value
            else:
                data["mode"] = "udp"
    if data["mode"] not in GAME_MODES:
        data["mode"] = "disabled"
    return data


def valid_port_range(value: str) -> bool:
    """Accept ``1024-65535``, single ports and comma-separated ranges."""
    text = (value or "").replace(" ", "")
    if not text:
        return False
    for item in text.split(","):
        match = re.fullmatch(r"([1-9]\d{0,4})(?:-([1-9]\d{0,4}))?", item)
        if not match:
            return False
        low = int(match.group(1))
        high = int(match.group(2) or low)
        if not (1 <= low <= high <= 65535):
            return False
    return True


def save_game_filter(
    root: str | Path, mode: str, tcp: str, udp: str
) -> None:
    if mode not in GAME_MODES:
        raise MaintenanceError(f"Неизвестный режим игрового фильтра: {mode}")
    tcp = (tcp or "").replace(" ", "")
    udp = (udp or "").replace(" ", "")
    if not valid_port_range(tcp) or not valid_port_range(udp):
        raise MaintenanceError(
            "Порты задаются как 1024-65535, 443 или 1024-1934,1936-65535 "
            "(от 1 до 65535)."
        )
    flag = _game_flag(root)
    flag.parent.mkdir(parents=True, exist_ok=True)
    text = f"mode={mode}\r\ntcp={tcp}\r\nudp={udp}\r\n"
    flag.write_text(text, encoding="utf-8", newline="")


# ------------------------------------------------------------- youtube ws
def _youtube_ws_flag(root: str | Path) -> Path:
    return Path(root) / "utils" / "youtube_ws.enabled"


def youtube_ws_supported(root: str | Path) -> bool:
    """Whether the installed ``service.bat`` knows about YouTube WS."""
    try:
        text = (Path(root) / "service.bat").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return False
    return "youtube_ws.enabled" in text.lower()


def youtube_ws_status(root: str | Path) -> str:
    """Return the mode ``service.bat`` would use for YouTube WS.

    Upstream treats a missing flag file as ``ws-disorder`` and falls back to
    ``disabled`` for empty or unknown values.
    """
    flag = _youtube_ws_flag(root)
    if not flag.is_file():
        return DEFAULT_YOUTUBE_WS_MODE
    try:
        text = flag.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "disabled"
    mode = ""
    for line in text.splitlines():
        match = re.fullmatch(
            r"mode=([a-z][a-z0-9-]*)", line.strip(), re.IGNORECASE
        )
        if match:
            mode = match.group(1).lower()
    return mode if mode in YOUTUBE_WS_MODES else "disabled"


def set_youtube_ws_mode(root: str | Path, mode: str) -> None:
    if mode not in YOUTUBE_WS_MODES:
        raise MaintenanceError(f"Неизвестный режим YouTube WS: {mode}")
    flag = _youtube_ws_flag(root)
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(f"mode={mode}\r\n", encoding="utf-8", newline="")
    except OSError as exc:
        raise MaintenanceError(
            f"Не удалось сохранить настройку YouTube WS: {exc}"
        ) from exc


def check_updates_enabled(root: str | Path) -> bool:
    return (Path(root) / "utils" / "check_updates.enabled").is_file()


def set_check_updates(root: str | Path, enabled: bool) -> None:
    flag = Path(root) / "utils" / "check_updates.enabled"
    if enabled:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("ENABLED\r\n", encoding="utf-8", newline="")
    else:
        flag.unlink(missing_ok=True)


# ---------------------------------------------------------------- fakes
def _bin_dir(root: str | Path) -> Path:
    return Path(root) / "bin"


def fake_candidates(root: str | Path) -> list[Path]:
    bin_dir = _bin_dir(root)
    if not bin_dir.is_dir():
        return []
    return sorted(
        (
            item
            for item in bin_dir.glob("*.bin")
            if item.is_file() and not item.stem.upper().startswith("ACTIVE_")
        ),
        key=lambda item: item.name.lower(),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def active_fakes(root: str | Path) -> dict[str, str]:
    """Map ``discord``/``game`` to the fake file currently in use (or "")."""
    result = {"discord": "", "game": ""}
    targets = {
        "discord": _bin_dir(root) / "ACTIVE_DISCORD_UDP.bin",
        "game": _bin_dir(root) / "ACTIVE_GAME_UDP.bin",
    }
    candidates = fake_candidates(root)
    hashes: dict[str, str] | None = None
    for key, target in targets.items():
        if not target.is_file():
            continue
        if hashes is None:
            hashes = {item.name: _sha256(item) for item in candidates}
        wanted = _sha256(target)
        for name, value in hashes.items():
            if value == wanted:
                result[key] = name
                break
    return result


def set_active_fakes(
    root: str | Path, discord: str | None, game: str | None
) -> None:
    bin_dir = _bin_dir(root)
    pairs = (
        ("ACTIVE_DISCORD_UDP.bin", discord),
        ("ACTIVE_GAME_UDP.bin", game),
    )
    for target_name, chosen in pairs:
        if not chosen:
            continue
        source = bin_dir / chosen
        if not source.is_file():
            raise MaintenanceError(f"Не найден файл фейка: {source}")
        shutil.copy2(source, bin_dir / target_name)


# ------------------------------------------------------------------ hosts
def read_hosts() -> str:
    try:
        raw = HOSTS_PATH.read_bytes()
    except OSError as exc:
        raise MaintenanceError(f"Не удалось прочитать {HOSTS_PATH}: {exc}") from exc
    # hosts is usually ASCII, but older files may contain CP1251 comments.
    # Decoding strictly first keeps such comments intact when writing back.
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _hosts_encoding() -> str:
    try:
        raw = HOSTS_PATH.read_bytes()
    except OSError:
        return "utf-8"
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "cp1251"
    return "utf-8"


def fetch_hosts() -> str:
    text = _download_text(HOSTS_URL)
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise MaintenanceError("Скачанный файл hosts пуст.")
    return "\n".join(lines)


def _normalize_hosts_lines(text: str) -> list[str]:
    """Trim lines, collapse inner whitespace and drop exact duplicates."""
    lines: list[str] = []
    seen: set[str] = set()
    for raw in (text or "").splitlines():
        line = re.sub(r"[ \t]+", " ", raw.strip())
        if not line:
            continue
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
    return lines


def merge_hosts(base: str, extra: str) -> str:
    """Append ``extra`` lines to ``base``, skipping duplicates."""
    base_lines = _normalize_hosts_lines(base)
    seen = {line.casefold() for line in base_lines}
    merged = list(base_lines)
    for line in _normalize_hosts_lines(extra):
        if line.casefold() in seen:
            continue
        seen.add(line.casefold())
        merged.append(line)
    return "\n".join(merged)


def read_extra_hosts() -> str:
    try:
        text = EXTRA_HOSTS_FILE.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    return "\n".join(_normalize_hosts_lines(text))


def save_extra_hosts(text: str) -> int:
    lines = _normalize_hosts_lines(text)
    try:
        EXTRA_HOSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(lines) + "\n" if lines else ""
        EXTRA_HOSTS_FILE.write_text(payload, encoding="utf-8")
    except OSError as exc:
        raise MaintenanceError(
            f"Не удалось сохранить {EXTRA_HOSTS_FILE}: {exc}"
        ) from exc
    return sum(1 for line in lines if not line.startswith("#"))


def _mapping_lines(text: str) -> list[str]:
    """Keep only ``IP hostname`` lines from an arbitrary hosts file."""
    result = []
    for line in _normalize_hosts_lines(text):
        if line.startswith("#"):
            continue
        ip, _, names = line.partition(" ")
        if not names.strip() or ("." not in ip and ":" not in ip):
            continue
        result.append(line)
    return result


def import_extra_hosts(path: str | Path) -> str:
    source = Path(path)
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise MaintenanceError(f"Не удалось прочитать {source}: {exc}") from exc
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return "\n".join(_mapping_lines(text))


def discord_voice_entries() -> str:
    """Finnish Discord voice hosts preset, removed from upstream in 2026."""
    first, last = DISCORD_VOICE_RANGE
    return "\n".join(
        f"{DISCORD_VOICE_IP} finland{index:05d}.discord.media"
        for index in range(first, last + 1)
    )


def apply_extra_hosts(text: str) -> int:
    """Persist extras and rewrite the zapret block with them included."""
    old_keys = {line.casefold() for line in _normalize_hosts_lines(read_extra_hosts())}
    count = save_extra_hosts(text)
    current = read_hosts()
    if HOSTS_BEGIN in current and HOSTS_END in current:
        match = _hosts_pattern().search(current)
        block = match.group(0) if match else ""
        body = block.replace(HOSTS_BEGIN, "").replace(HOSTS_END, "")
        base = "\n".join(
            line for line in _normalize_hosts_lines(body) if line.casefold() not in old_keys
        )
    else:
        base = ""
    apply_hosts(base)
    return count


def _hosts_pattern() -> re.Pattern[str]:
    return re.compile(
        re.escape(HOSTS_BEGIN) + r".*?" + re.escape(HOSTS_END) + r"\n?",
        re.DOTALL,
    )


def snapshot_hosts_block() -> str:
    """Save only zapret's managed block, never unrelated system entries."""
    current = read_hosts()
    if HOSTS_BEGIN not in current and HOSTS_END not in current:
        return ""
    if current.count(HOSTS_BEGIN) != 1 or current.count(HOSTS_END) != 1:
        raise MaintenanceError("Неоднозначные границы блока zapret в hosts. Проверьте файл перед обновлением.")
    match = _hosts_pattern().search(current)
    if match is None:
        raise MaintenanceError("Повреждены границы блока zapret в hosts.")
    return match.group(0)


    flush_dns()


def hosts_state(new_content: str | None = None) -> str:
    """``missing`` (block absent), ``outdated`` or ``current``."""
    current = read_hosts()
    if HOSTS_BEGIN not in current or HOSTS_END not in current:
        return "missing"
    if new_content is None:
        return "current"
    match = _hosts_pattern().search(current)
    body = match.group(0) if match else ""
    body = body.replace(HOSTS_BEGIN, "").replace(HOSTS_END, "")
    expected = merge_hosts(new_content, read_extra_hosts())
    # Hosts files get rewritten by other tools with different spacing, line
    # endings and ordering. Compare the mappings themselves, not raw bytes, so
    # a cosmetic edit does not look like a pending update.
    installed = {line.casefold() for line in _mapping_lines(body)}
    required = {line.casefold() for line in _mapping_lines(expected)}
    return "current" if installed == required else "outdated"


def hosts_mappings_without_block(new_content: str, *, with_extras: bool = False) -> bool:
    """True when the expected entries are already present, but without markers.

    This is what a manual install looks like: the user copies the upstream hosts
    file as is. The mappings are there, yet ``hosts_state`` reports ``missing``
    because it cannot find the managed block.
    """
    current = read_hosts()
    if HOSTS_BEGIN in current or HOSTS_END in current:
        return False
    source = merge_hosts(new_content, read_extra_hosts()) if with_extras else new_content
    expected = {line.casefold() for line in _mapping_lines(source)}
    if not expected:
        return False
    present = {line.casefold() for line in _mapping_lines(current)}
    return expected <= present


def hosts_writable() -> bool:
    """True when the current process can open hosts for writing."""
    try:
        with HOSTS_PATH.open("r+b"):
            return True
    except OSError:
        return False


def _grant_administrators_hosts() -> None:
    """Restore the default Windows ACE on hosts (locale-independent SID)."""
    _run(["icacls", str(HOSTS_PATH), "/grant", "*S-1-5-32-544:F"])


def _repair_hosts_access() -> bool:
    """Clear the read-only flag and restore Administrator access to hosts.

    Some tools and antivirus suites protect hosts by setting the read-only
    attribute, removing the Administrators ACE or changing the owner.  Each of
    these looks like PermissionError in Python.  Only the ACE that Windows uses
    by default is restored, and ownership is taken only as a last resort.
    """
    if hosts_writable():
        return True
    try:
        os.chmod(HOSTS_PATH, stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass
    if hosts_writable():
        return True
    if not winutil.is_admin():
        return False
    _grant_administrators_hosts()
    if hosts_writable():
        return True
    # Owner may be TrustedInstaller and the ACL may contain a deny entry.
    # Take ownership for the Administrators group, then rebuild the ACL from
    # the parent folder and grant the default Administrator entry again.
    _run(["takeown", "/f", str(HOSTS_PATH), "/a"])
    _run(["icacls", str(HOSTS_PATH), "/reset"])
    _grant_administrators_hosts()
    return hosts_writable()


def _write_hosts_bytes(data: bytes) -> None:
    for attempt in range(3):
        try:
            HOSTS_PATH.write_bytes(data)
            return
        except OSError as exc:
            # WinError 32: another process holds the file open.  A short retry
            # covers antivirus scans that finish in a few hundred milliseconds.
            if getattr(exc, "winerror", None) != 32 or attempt == 2:
                raise
            time.sleep(0.3)


def _write_hosts(text: str) -> None:
    data = text.encode(_hosts_encoding(), "replace")
    try:
        _write_hosts_bytes(data)
        return
    except PermissionError as exc:
        if getattr(exc, "winerror", None) == 32:
            raise MaintenanceError(
                "Файл hosts занят другой программой. Закройте её и повторите попытку."
            ) from exc
        first_error = exc
    except OSError as exc:
        raise MaintenanceError(f"Не удалось записать {HOSTS_PATH}: {exc}") from exc
    if _repair_hosts_access():
        try:
            _write_hosts_bytes(data)
            return
        except OSError as exc:
            first_error = exc
    if winutil.is_admin():
        raise MaintenanceError(
            "Не удалось записать hosts даже с правами администратора. "
            "Проверьте, не блокирует ли файл антивирус или защита системы."
        ) from first_error
    raise HostsPermissionError(
        "Нет прав на запись hosts. Запустите Zapret Monitor от имени "
        "администратора и повторите попытку."
    ) from first_error


def merged_hosts_text(new_content: str, *, extra: str | None = None) -> str:
    """Return the hosts file as it would look after applying ``new_content``.

    Nothing is written here, so the caller can show a preview first.
    ``extra`` overrides the saved extra entries, which lets the dialog preview
    unsaved edits from its text box.
    """
    current = read_hosts()
    extra_text = read_extra_hosts() if extra is None else extra
    merged = merge_hosts(new_content, extra_text).strip()
    if not merged:
        if HOSTS_BEGIN in current and HOSTS_END in current:
            return _hosts_pattern().sub("", current).rstrip("\n") + "\n"
        return current
    block = f"{HOSTS_BEGIN}\n{merged}\n{HOSTS_END}\n"
    if HOSTS_BEGIN in current and HOSTS_END in current:
        return _hosts_pattern().sub(block, current, count=1)
    # A hosts file copied manually from the release already contains these
    # mappings but no markers. Drop equivalent lines before appending the
    # block, so every hostname appears once even if spacing differs.
    merged_keys = {line.casefold() for line in _normalize_hosts_lines(merged)}
    kept = []
    for line in current.splitlines():
        normalized = _normalize_hosts_lines(line)
        if normalized and normalized[0].casefold() not in merged_keys:
            kept.append(line)
    prefix = "\n".join(kept).rstrip("\n")
    return (prefix + "\n\n" if prefix.strip() else "") + block


def apply_hosts(new_content: str) -> None:
    updated = merged_hosts_text(new_content)
    if updated != read_hosts():
        _write_hosts(updated)


def hosts_without_block_text() -> str:
    """Return the hosts file as it would look after removing the zapret block."""
    current = read_hosts()
    if HOSTS_BEGIN not in current and HOSTS_END not in current:
        return current
    return _hosts_pattern().sub("", current).rstrip("\n") + "\n"


def remove_hosts_block() -> bool:
    current = read_hosts()
    if HOSTS_BEGIN not in current:
        return False
    _write_hosts(hosts_without_block_text())
    return True


# ------------------------------------------------------------- diagnostics
def _proxy_enabled() -> str:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not int(enabled):
                return ""
            try:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except OSError:
                server = "?"
            return str(server)
    except OSError:
        return ""


def flush_dns() -> None:
    _run(["ipconfig", "/flushdns"], timeout=30)


def enable_tcp_timestamps() -> tuple[bool, str]:
    code, output = _run(
        ["netsh", "interface", "tcp", "set", "global", "timestamps=enabled"],
        timeout=30,
    )
    return code == 0, output.strip()


def tcp_timestamps_enabled() -> bool | None:
    code, output = _run(["netsh", "interface", "tcp", "show", "global"], timeout=30)
    if code != 0 or not output.strip():
        return None
    lowered = output.lower()
    for line in lowered.splitlines():
        if "timestamp" in line or "метк" in line:
            return "enabled" in line or "включ" in line
    return None


def environment_checks(root: str | Path) -> list[CheckItem]:
    """Check everything zapret needs and return results in a fixed order."""
    root = Path(root)
    report: list[CheckItem] = []

    def add(level: str, title: str, detail: str = "", action: str = "") -> None:
        report.append(CheckItem(level, title, detail, action))

    add("info", "Папка zapret", str(root))

    if winutil.is_admin():
        add("ok", "Права администратора есть")
    else:
        add(
            "warn",
            "Нет прав администратора",
            "Без них не получится менять службу, hosts и часть настроек Windows",
            "Запустите Zapret Monitor от имени администратора",
        )

    binary = winutil.service_candidate_binary(root)
    if (root / "service.bat").is_file() and binary is not None:
        add("ok", "Файлы zapret на месте", f"service.bat и bin\\{binary.name}")
    else:
        add(
            "error",
            "Не найдены файлы zapret",
            "В папке нет service.bat или bin\\winws.exe (bin\\winws2.exe)",
            "Укажите папку в «Настройки → Папка zapret»",
        )

    state = winutil.service_state()
    label = winutil.SERVICE_LABELS.get(state, state)
    if state == "RUNNING":
        add("ok", "Служба zapret работает")
    else:
        action = (
            "Выберите стратегию на вкладке «Стратегии» и нажмите «Сделать текущей»"
            if state in ("ABSENT", "STOPPED")
            else "Дождитесь завершения перехода или перезапустите службу"
        )
        add("warn", f"Служба zapret: {label}", action=action)
        if winutil.service_binary_missing():
            image = winutil.service_binary()
            add(
                "error",
                "Служба ссылается на отсутствующий файл",
                f"{image.name if image else 'winws.exe'} больше нет на диске, служба не запустится",
                "Переустановите стратегию на вкладке «Стратегии»",
            )

    code, output = _run(["sc", "query", "BFE"], timeout=20)
    if "RUNNING" in output:
        add("ok", "Base Filtering Engine (BFE) работает")
    else:
        add(
            "error",
            "BFE не запущен",
            "Без него zapret не сможет фильтровать трафик",
            "Запустите службу Base Filtering Engine",
        )

    divider_ok = True
    for name in ("WinDivert.dll", "WinDivert64.sys"):
        if not (root / "bin" / name).is_file():
            divider_ok = False
            add(
                "error",
                f"Не найден bin\\{name}",
                "Файл нужен драйверу WinDivert",
                "Восстановите файлы zapret из релиза или обновите его",
            )
    if divider_ok:
        add("ok", "Файлы WinDivert на месте")

    driver = winutil.service_state(winutil.DRIVER_NAME)
    driver_label = winutil.SERVICE_LABELS.get(driver, driver)
    if driver == "RUNNING":
        add("ok", "Драйвер WinDivert загружен")
    elif driver == "ABSENT":
        add(
            "info",
            "Драйвер WinDivert не загружен",
            "Он запускается вместе со службой zapret",
        )
    else:
        add("info", f"Драйвер WinDivert: {driver_label}")

    curl = shutil.which("curl")
    if curl:
        code, output = _run(["curl", "--version"], timeout=10)
        first = output.splitlines()[0].strip() if output else ""
        add("ok", "curl найден", first or curl)
    else:
        add(
            "warn",
            "Не найден curl",
            "Проверки стратегий используют curl",
            "Установите curl или обновите Windows 10/11",
        )

    from . import updater

    git = updater.find_git()
    if git:
        add("ok", "Git найден", git)
    else:
        add(
            "info",
            "Git не найден",
            "Обновления zapret будут скачиваться ZIP-архивом, это работает, но занимает больше трафика",
        )

    proxy = _proxy_enabled()
    if proxy:
        add(
            "warn",
            "Включён системный прокси",
            proxy,
            "Выключите прокси, если Discord или игры не работают",
        )
    else:
        add("ok", "Системный прокси выключен")

    timestamps = tcp_timestamps_enabled()
    if timestamps is True:
        add("ok", "Метки времени TCP включены")
    elif timestamps is False:
        add(
            "warn",
            "Метки времени TCP выключены",
            "Часть стратегий без них не сработает",
            "Включите их кнопкой в разделе «Диагностика»",
        )
    else:
        add("info", "Не удалось определить состояние меток времени TCP")

    _, tasks = _run(["tasklist"], timeout=30)
    if "adguardsvc" in tasks.lower():
        add("warn", "Найден AdGuard", "Он может мешать Discord")

    _, services = _run(["sc", "query", "state=", "all"], timeout=60)
    lowered = services.lower()
    conflicts = (
        ("killer", "Найдены службы Killer", "Конфликтуют с zapret"),
        ("tracsrvwrapper", "Найден Check Point", "Конфликтует с zapret"),
        ("epwd", "Найден Check Point", "Конфликтует с zapret"),
        ("smartbyte", "Найден SmartByte", "Конфликтует с zapret"),
    )
    for marker, title, detail in conflicts:
        if marker in lowered:
            add("warn", title, detail)
    if "intel" in lowered and "connectivity" in lowered and "network" in lowered:
        add(
            "warn",
            "Найдена Intel Connectivity Network Service",
            "Конфликтует с zapret",
        )

    status = ipset_status(root)
    labels = {
        "loaded": "загружен список адресов",
        "none": "заглушка (203.0.113.113/32)",
        "any": "пустой файл (фильтр всех адресов)",
        "missing": "файл отсутствует",
    }
    add("info", "IPSet", labels.get(status, status))

    if youtube_ws_supported(root):
        youtube_mode = youtube_ws_status(root)
        if youtube_mode == "disabled":
            add("ok", "YouTube WS выключен")
        else:
            add(
                "warn",
                "YouTube WS включён",
                f"Режим: {youtube_mode}. Статус YouTube Video Redirect "
                "в тестах может быть неточным",
                "Проверяйте воспроизведение видео вручную",
            )

    try:
        hosts = hosts_state()
    except MaintenanceError as exc:
        add("warn", "Не удалось прочитать hosts", str(exc))
    else:
        if hosts == "missing":
            add(
                "info",
                "В hosts нет блока zapret",
                "Его можно добавить на вкладке «Hosts»",
                "Откройте «Настройки → Обслуживание → Hosts»",
            )
        else:
            add("ok", "Блок zapret есть в hosts")
    if hosts_writable():
        add("ok", "hosts доступен для записи")
    else:
        add(
            "warn",
            "hosts защищён от записи",
            "При записи приложение попробует вернуть стандартные права",
            "Если не поможет, проверьте защиту антивируса",
        )
    return report


def diagnostics(root: str | Path) -> list[tuple[str, str]]:
    """Return ``(level, text)`` pairs: ok / warn / error / info."""
    return [(item.level, item.text) for item in environment_checks(root)]
