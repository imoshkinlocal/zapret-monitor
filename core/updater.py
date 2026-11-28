"""Updating the zapret folder: git delta when available, release ZIP as fallback."""

from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
import stat
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import winutil, listmerge
from .config import BACKUP_DIR, DATA_DIR, ensure_dirs
from .testrunner import HEADLESS_NAME
from .versions import (
    REPO_URL,
    USER_AGENT,
    VersionError,
    latest_release,
    local_version,
    version_key,
    release_zip_url,
)

CREATE_NO_WINDOW = 0x08000000
GIT_REMOTE = REPO_URL + ".git"

PRESERVE_EXACT = (
    "utils/check_updates.enabled",
    "utils/game_filter.enabled",
    f"utils/{HEADLESS_NAME}",
)
PRESERVE_DIRS = ("utils/test results",)

# Files removed from a new release are deleted only inside these folders and
# only when they are text/config files: binaries stay, in case a release omits
# one of them temporarily.
MANAGED_DIRS = ("bin", "lists", "utils", "etc")
MANAGED_SUFFIXES = (".bat", ".cmd", ".txt", ".ps1")


class UpdaterError(RuntimeError):
    pass


@dataclass
class UpdateOutcome:
    mode: str
    backup: Path
    version: str
    list_conflicts: list[str] = field(default_factory=list)
    list_hashes: dict[str, str | None] = field(default_factory=dict)


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_preserved(rel: str) -> bool:
    if rel in PRESERVE_EXACT:
        return True
    if any(rel == folder or rel.startswith(folder + "/") for folder in PRESERVE_DIRS):
        return True
    if rel == listmerge.STATE_FILE:
        return True
    return False


def _snapshot_preserved(root: Path) -> dict[str, tuple[bool, bytes | None]]:
    snapshot: dict[str, tuple[bool, bytes | None]] = {}
    for rel in PRESERVE_EXACT:
        path = root / rel
        if path.exists():
            snapshot[rel] = (True, path.read_bytes())
        else:
            snapshot[rel] = (False, None)
    for path in root.rglob("*"):
        if path.is_file() and _is_preserved(_relative(root, path)):
            snapshot[_relative(root, path)] = (True, path.read_bytes())
    return snapshot


def _restore_preserved(root: Path, snapshot: dict[str, tuple[bool, bytes | None]]) -> None:
    for rel, (existed, data) in snapshot.items():
        path = root / rel
        if existed and data is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        elif not existed and path.exists():
            try:
                path.unlink()
            except OSError:
                pass


def _is_managed_text(rel: str) -> bool:
    lower = rel.lower()
    if "/" not in rel:
        return lower.endswith((".bat", ".cmd"))
    folder = rel.split("/", 1)[0].lower()
    return folder in MANAGED_DIRS and lower.endswith(MANAGED_SUFFIXES)


def _prune_stale(root: Path, keep: set[str], log) -> int:
    """Delete text/config files that the new release no longer ships."""
    removed = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = _relative(root, path)
        if rel.startswith(".git/"):
            continue
        if rel in keep or _is_preserved(rel) or listmerge.is_list(rel) or not _is_managed_text(rel):
            continue
        try:
            path.unlink()
        except OSError as exc:
            log(f"[WARN] Не удалось удалить устаревший {rel}: {exc}")
            continue
        log(f"[monitor] Удалён устаревший файл {rel}")
        removed += 1
    return removed


def make_backup(root: str | Path) -> Path:
    root = Path(root)
    ensure_dirs()
    version = "unknown"
    try:
        version = local_version(root)
    except VersionError:
        pass
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = BACKUP_DIR / f"zapret-{version}-{stamp}.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = _relative(root, path)
            if rel.startswith(".git/"):
                continue
            if rel.startswith("utils/test results/"):
                continue
            if rel.endswith(".log"):
                continue
            archive.write(path, rel)
    return destination


def restore_backup(backup: Path, root: str | Path, log=None) -> None:
    root = Path(root)
    if log:
        log(f"[monitor] Восстанавливаю файлы из бэкапа {backup.name}...")
    with zipfile.ZipFile(backup, "r") as archive:
        safe_members = []
        for member in archive.infolist():
            name = member.filename
            if name.startswith("/") or ".." in Path(name).parts:
                continue
            safe_members.append(member)
        archive.extractall(root, members=safe_members)


def find_git() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    roots = [winutil.app_dir(), Path(__file__).resolve().parents[1], DATA_DIR]
    candidates = []
    for root in roots:
        candidates.extend(
            [root / "tools" / "mingit" / "cmd" / "git.exe",
             root / "tools" / "mingit" / "bin" / "git.exe"]
        )
    candidates.extend(
        [Path(r"C:\Program Files\Git\cmd\git.exe"),
         Path(r"C:\Program Files (x86)\Git\cmd\git.exe")]
    )
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(Path(local_appdata) / "Programs" / "Git" / "cmd" / "git.exe")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _git(executable: str, cwd: Path, args: list[str], timeout: int = 240) -> str:
    completed = subprocess.run(
        [executable, "-c", f"safe.directory={cwd}", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise UpdaterError(f"git {' '.join(args)}: {detail}")
    return completed.stdout


def _write_git_exclude(root: Path) -> None:
    git_dir = root / ".git"
    if not git_dir.is_dir():
        return
    info = git_dir / "info"
    info.mkdir(parents=True, exist_ok=True)
    exclude = info / "exclude"
    current = exclude.read_text(encoding="utf-8", errors="replace") if exclude.exists() else ""
    wanted = [f"utils/{HEADLESS_NAME}", "utils/test results/", "*.log"]
    missing = [line for line in wanted if line not in current.splitlines()]
    if missing:
        with exclude.open("a", encoding="utf-8", newline="\n") as handle:
            if current and not current.endswith("\n"):
                handle.write("\n")
            handle.write("\n".join(missing) + "\n")


def git_update(root: Path, target: str, log, progress=None, lists=None) -> str:
    lists = lists or listmerge.ListMerge(root)
    executable = find_git()
    if not executable:
        raise UpdaterError("git не найден")

    git_dir = root / ".git"
    if git_dir.is_dir() and not lists.state["files"]:
        # Bootstrap only from an exact tag matching the installed release.
        # After rollback HEAD may still point at a newer release; never guess.
        try:
            tag = _git(executable, root, ["describe", "--tags", "--exact-match", "HEAD"]).strip()
            installed = local_version(root).strip()
            if tag.removeprefix("v") == installed.removeprefix("v"):
                listing = _git(executable, root, ["ls-tree", "-r", "--name-only", "HEAD"])
                for rel in listing.splitlines():
                    if listmerge.is_list(rel):
                        original = _git(executable, root, ["show", f"HEAD:{rel}"])
                        lists.state["files"][rel] = {"base": listmerge.encode(original.encode("utf-8"))}
        except (UpdaterError, VersionError):
            log("[monitor] Исходная версия списков не подтверждена; спорные файлы будут сохранены для сравнения.")
    if not git_dir.is_dir():
        log("[monitor] Папка не является git-репозиторием — инициализирую...")
        _git(executable, root, ["init"])
        try:
            _git(executable, root, ["remote", "add", "origin", GIT_REMOTE])
        except UpdaterError:
            _git(executable, root, ["remote", "set-url", "origin", GIT_REMOTE])
        _git(executable, root, ["config", "core.autocrlf", "false"])

    log("[monitor] git fetch --tags --force origin")
    _git(executable, root, ["fetch", "--tags", "--force", "origin"], timeout=300)

    ref = "origin/main"
    try:
        _git(executable, root, ["rev-parse", "--verify", "--quiet", f"refs/tags/{target}"], timeout=60)
        ref = target
    except UpdaterError:
        log(f"[monitor] Тег {target} не найден, использую origin/main")

    log(f"[monitor] git checkout -f -B main {ref}")
    snapshot = _snapshot_preserved(root)
    try:
        _git(executable, root, ["checkout", "-f", "-B", "main", ref], timeout=300)
        if ref == target:
            # A forced checkout can silently keep files when something is locked;
            # compare the commit instead of trusting the return code.
            head = _git(executable, root, ["rev-parse", "HEAD"], timeout=60).strip()
            expected = _git(
                executable, root, ["rev-parse", f"refs/tags/{target}^{{commit}}"], timeout=60
            ).strip()
            if head != expected:
                raise UpdaterError(
                    f"git checkout {target} не применился "
                    f"(HEAD {head[:8]}, ожидался {expected[:8]})"
                )

        # Remove files that no longer exist in the checked-out revision.
        listing = _git(
            executable, root, ["ls-tree", "-r", "--name-only", ref], timeout=120
        )
        tracked = {line.strip() for line in listing.splitlines() if line.strip()}
        incoming = {rel: (root / rel).read_bytes() for rel in tracked if listmerge.is_list(rel)}
        tracked_bats = {
            name
            for name in tracked
            if "/" not in name
            and name.startswith("general")
            and name.endswith(".bat")
        }
        for stale in root.glob("general*.bat"):
            if stale.name not in tracked_bats:
                log(f"[monitor] Удаляю устаревшую стратегию {stale.name}")
                stale.unlink()
        _prune_stale(root, tracked, log)
    finally:
        _restore_preserved(root, snapshot)

    lists.apply(incoming, log)
    _refresh_ipset_backup(root)
    _write_git_exclude(root)
    return ref


def _download(url: str, destination: Path, log, progress=None) -> None:
    log(f"[monitor] Скачивание {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with destination.open("wb") as handle:
            while True:
                chunk = response.read(262144)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    try:
                        progress(done, total)
                    except Exception:
                        pass
        log(f"[monitor] Скачано {done / 1024 / 1024:.1f} МБ")


def _resolve_zip_url(target: str) -> str:
    try:
        release = latest_release()
        if release.tag.strip() == target.strip() and release.zip_url:
            return release.zip_url
    except VersionError:
        pass
    return release_zip_url(target)


def _find_payload_root(folder: Path) -> Path:
    if (folder / "service.bat").is_file():
        return folder
    for child in folder.iterdir():
        if child.is_dir() and (child / "service.bat").is_file():
            return child
    for child in folder.rglob("service.bat"):
        return child.parent
    raise UpdaterError("В скачанном архиве не найден service.bat")


def _extract_zip(archive, destination):
    """Reject Windows and POSIX traversal and links before extracting anything."""
    from .recovery import _safe_name
    seen = set()
    for info in archive.infolist():
        name = info.filename.rstrip("/")
        if not _safe_name(name) or stat.S_ISLNK(info.external_attr >> 16):
            raise UpdaterError(f"Небезопасный путь в скачанном архиве: {info.filename}")
        if name.casefold() in seen:
            raise UpdaterError(f"Повторяющийся путь в архиве: {name}")
        seen.add(name.casefold())
    archive.extractall(destination)


def _refresh_ipset_backup(root):
    # Do not leave an old IPSet available for accidental restoration in settings.
    current = root / "lists" / "ipset-all.txt"
    backup = root / "lists" / "ipset-all.txt.backup"
    if current.is_file():
        shutil.copy2(current, backup)
    else:
        backup.unlink(missing_ok=True)


def zip_update(root: Path, target: str, log, progress=None, lists=None) -> str:
    lists = lists or listmerge.ListMerge(root)
    url = _resolve_zip_url(target)
    workdir = Path(tempfile.mkdtemp(prefix="zapret-update-"))
    archive_path = workdir / "update.zip"
    extract_dir = workdir / "extract"
    try:
        _download(url, archive_path, log, progress)
        with zipfile.ZipFile(archive_path, "r") as archive:
            _extract_zip(archive, extract_dir)
        payload = _find_payload_root(extract_dir)

        snapshot = _snapshot_preserved(root)
        new_bats = {item.name for item in payload.glob("general*.bat")}
        keep = {
            _relative(payload, item) for item in payload.rglob("*") if item.is_file()
        }
        incoming = {rel: (payload / rel).read_bytes() for rel in keep if listmerge.is_list(rel)}

        copied = 0
        skipped: list[str] = []
        for item in payload.rglob("*"):
            if not item.is_file():
                continue
            rel = _relative(payload, item)
            if _is_preserved(rel) or listmerge.is_list(rel):
                continue
            destination = root / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                if destination.exists() and filecmp.cmp(item, destination, shallow=False):
                    continue
                shutil.copy2(item, destination)
            except PermissionError:
                skipped.append(rel)
                if rel.lower().startswith("bin/windivert"):
                    log(f"[WARN] Драйвер занят, пропускаю {rel}")
                    continue
                raise UpdaterError(f"Не удалось заменить занятый файл: {rel}")
            copied += 1

        for stale in root.glob("general*.bat"):
            if stale.name not in new_bats:
                log(f"[monitor] Удаляю устаревшую стратегию {stale.name}")
                stale.unlink()

        _prune_stale(root, keep, log)
        _restore_preserved(root, snapshot)
        lists.apply(incoming, log)
        _refresh_ipset_backup(root)
        log(f"[monitor] Обновлено файлов: {copied}")
        return target
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _verify_version(root: Path, target: str, previous: str | None = None, log=None) -> None:
    """Make sure the new files are in place.

    ``service.bat`` normally bumps ``LOCAL_VERSION``, but upstream release
    candidates ship without a bump (``2.0.0-rc2`` still says ``1.10.4``).  An
    unchanged version is therefore accepted only when it is exactly the version
    that was there before the files were replaced, and a warning is logged.
    """
    try:
        actual = local_version(root)
    except VersionError as exc:
        raise UpdaterError(str(exc)) from exc
    if version_key(actual) >= version_key(target):
        return
    if previous is not None and actual == previous:
        if log:
            log(
                f"[WARN] В {target} не поднят LOCAL_VERSION (остался {actual}). "
                "Файлы обновления установлены, проверяю по факту замены файлов."
            )
        return
    raise UpdaterError(
        f"После обновления версия осталась {actual}, ожидалась {target}"
    )


def update_files(
    zapret_dir: str | Path,
    target: str,
    *,
    prefer_git: bool = True,
    log,
    progress=None,
    backup: Path | None = None,
    restore_on_error: bool = True,
) -> UpdateOutcome:
    root = Path(zapret_dir)
    lists = listmerge.ListMerge(root)
    backup = backup or make_backup(root)
    log(f"[monitor] Бэкап: {backup}")

    try:
        previous_version = local_version(root)
    except VersionError:
        previous_version = None

    errors: list[str] = []
    driver_stopped = False
    try:
        # A running WinDivert kernel driver keeps bin\WinDivert64.sys locked,
        # so git checkout / ZIP copying cannot replace it.
        driver_stopped = winutil.stop_driver()
        if driver_stopped:
            log("[monitor] Драйвер WinDivert остановлен на время обновления.")

        if prefer_git:
            if find_git():
                try:
                    git_update(root, target, log, progress, lists=lists)
                    _verify_version(root, target, previous_version, log)
                    return UpdateOutcome("git", backup, target, lists.report, lists.expected)
                except Exception as exc:
                    errors.append(f"git: {exc}")
                    log(f"[WARN] git-обновление не удалось: {exc}")
                    log("[monitor] Пробую запасной вариант через ZIP...")
            else:
                log("[monitor] git не установлен — использую ZIP-обновление")

        try:
            zip_update(root, target, log, progress, lists=lists)
            _verify_version(root, target, previous_version, log)
            return UpdateOutcome("zip", backup, target, lists.report, lists.expected)
        except Exception as exc:
            errors.append(f"zip: {exc}")
            log(f"[ERROR] ZIP-обновление не удалось: {exc}")

        if restore_on_error:
            try:
                restore_backup(backup, root, log)
            except Exception as exc:
                log(f"[ERROR] Не удалось восстановить бэкап: {exc}")

        raise UpdaterError("Не удалось обновить zapret. " + " | ".join(errors))
    finally:
        if driver_stopped:
            if winutil.start_driver():
                log("[monitor] Драйвер WinDivert снова запущен.")
            else:
                log(
                    "[WARN] Не удалось запустить драйвер WinDivert. "
                    "Он поднимется автоматически при старте службы zapret."
                )
