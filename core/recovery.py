"""Verified local recovery points for zapret and the monitor's own settings.

Only our versioned bundles are restored. ZIP paths, hashes and the destination
are checked before any existing file is changed. Logs, test history and .git
are deliberately outside the restore scope.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import config, versions


class RecoveryError(RuntimeError):
    pass


def _excluded(rel: str) -> bool:
    parts = rel.lower().split("/")
    return ".git" in parts or "__pycache__" in parts or rel.lower().startswith(
        "utils/test results/"
    ) or rel.lower().endswith((".log", ".pyc"))


def _files(folder: Path):
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if _excluded(rel):
            continue
        if path.is_symlink() or path.resolve() != path.absolute():
            raise RecoveryError(f"Символические ссылки не поддерживаются: {path}")
        if path.is_file():
            yield rel, path


def create(root, *, strategy: str, was_running: bool, kind="update", capture_hosts=False) -> Path:
    root = Path(root).resolve()
    if not (root / "service.bat").is_file():
        raise RecoveryError("Выберите папку zapret с файлом service.bat в настройках.")
    config.ensure_dirs()
    # A backup inside its own source could recursively archive itself.
    if config.BACKUP_DIR.resolve().is_relative_to(root):
        raise RecoveryError("Папка резервных копий не должна находиться внутри zapret.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    destination = config.BACKUP_DIR / f"recovery-{stamp}-{uuid.uuid4().hex[:8]}.zip"
    partial = destination.with_suffix(".partial")
    manifest = {
        "format": 1, "created": datetime.now().isoformat(timespec="seconds"),
        "root": str(root), "strategy": strategy, "was_running": bool(was_running),
        "kind": kind, "files": {},
    }
    try:
        manifest["version"] = versions.local_version(root)
    except versions.VersionError:
        manifest["version"] = "не определена"
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            if capture_hosts:
                from . import maintenance
                block = maintenance.snapshot_hosts_block().encode("utf-8")
                archive.writestr("system/zapret-hosts-block.txt", block)
                manifest["files"]["system/zapret-hosts-block.txt"] = hashlib.sha256(block).hexdigest()
            sources = [(f"zapret/{rel}", path) for rel, path in _files(root)]
            for name in ("config.json", "hosts-extra.txt"):
                path = config.DATA_DIR / name
                if path.is_file():
                    sources.append((f"monitor/{name}", path))
            if config.ASSETS_DIR.exists():
                sources.extend((f"monitor/assets/{rel}", path)
                               for rel, path in _files(config.ASSETS_DIR))
            for name, path in sources:
                data = path.read_bytes()
                archive.writestr(name, data)
                manifest["files"][name] = hashlib.sha256(data).hexdigest()
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        # Read it back before an updater is allowed to touch the installation.
        inspect(partial, root)
        os.replace(partial, destination)
        return destination
    finally:
        partial.unlink(missing_ok=True)


def _safe_name(name: str) -> bool:
    parts = PurePosixPath(name).parts
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
    return bool(parts) and not name.startswith("/") and not any(
        part in (".", "..") or ":" in part or "\\" in part or part.endswith((".", " "))
        or part.split(".")[0].casefold() in reserved for part in parts
    ) and str(PurePosixPath(name)) == name and not name.endswith("/")


def inspect(backup, root=None, *, verify=True) -> dict:
    try:
        with zipfile.ZipFile(backup) as archive:
            names = archive.namelist()
            if len(names) != len(set(name.casefold() for name in names)):
                raise RecoveryError("Повторяющиеся имена файлов в резервной копии.")
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict) or manifest.get("format") != 1:
                raise RecoveryError("Неизвестный формат резервной копии.")
            files = manifest.get("files")
            if not isinstance(files, dict) or "zapret/service.bat" not in files:
                raise RecoveryError("Неполная резервная копия: нет service.bat.")
            if not isinstance(manifest.get("root"), str) or not isinstance(manifest.get("strategy"), str):
                raise RecoveryError("Повреждено описание резервной копии.")
            if not all(isinstance(manifest.get(key), str) for key in ("created", "version", "kind")):
                raise RecoveryError("В резервной копии отсутствует дата или описание версии.")
            if type(manifest.get("was_running")) is not bool:
                raise RecoveryError("Неизвестно исходное состояние службы.")
            if root is not None and Path(manifest["root"]).resolve() != Path(root).resolve():
                raise RecoveryError("Эта резервная копия создана для другой папки zapret.")
            if set(names) != {*files, "manifest.json"}:
                raise RecoveryError("Содержимое копии не совпадает с её описанием.")
            for name, digest in files.items():
                if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                    raise RecoveryError("Некорректная контрольная сумма в резервной копии.")
                if not _safe_name(name) or not (
                    name.startswith("zapret/") or name in ("monitor/config.json", "monitor/hosts-extra.txt")
                    or name == "system/zapret-hosts-block.txt"
                    or name.startswith("monitor/assets/")
                ):
                    raise RecoveryError(f"Недопустимый путь в резервной копии: {name}")
                if _excluded(name.removeprefix("zapret/")):
                    raise RecoveryError(f"Файл вне области восстановления: {name}")
                mode = archive.getinfo(name).external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise RecoveryError("Ссылки в резервной копии запрещены.")
                if verify and hashlib.sha256(archive.read(name)).hexdigest() != digest:
                    raise RecoveryError(f"Резервная копия повреждена: {name}")
                if verify and name == "system/zapret-hosts-block.txt":
                    from . import maintenance
                    block = archive.read(name).decode("utf-8")
                    if block and (maintenance._hosts_pattern().fullmatch(block) is None
                                  or block.count(maintenance.HOSTS_BEGIN) != 1
                                  or block.count(maintenance.HOSTS_END) != 1):
                        raise RecoveryError("В копии повреждены границы блока zapret в hosts.")
            return manifest
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError) as exc:
        if isinstance(exc, RecoveryError):
            raise
        raise RecoveryError(f"Не удалось прочитать резервную копию: {exc}") from exc


def available(root) -> list[tuple[Path, dict]]:
    points = []
    for path in sorted(config.BACKUP_DIR.glob("recovery-*.zip"), reverse=True):
        try:
            points.append((path, inspect(path, root, verify=False)))
        except RecoveryError:
            continue
    return points


def restore(backup, root, log) -> dict:
    root = Path(root).resolve()
    manifest = inspect(backup, root)
    # Reject destination junctions/symlinks as well as archive traversal.
    list(_files(root))
    if config.ASSETS_DIR.exists():
        list(_files(config.ASSETS_DIR))
    destinations = {}
    for name in manifest["files"]:
        if name == "system/zapret-hosts-block.txt":
            continue
        folder = root if name.startswith("zapret/") else config.DATA_DIR.resolve()
        rel = name.split("/", 1)[1]
        target = folder / rel
        if not target.resolve().is_relative_to(folder):
            raise RecoveryError(f"Путь восстановления выходит за пределы папки: {target}")
        destinations[name] = target
    with tempfile.TemporaryDirectory(prefix="restore-", dir=config.BACKUP_DIR) as temp:
        stage = Path(temp)
        with zipfile.ZipFile(backup) as archive:
            for name in manifest["files"]:
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(name))
        # Remove release files added by the failed update, not just overwrite
        # old ones. History, logs and git metadata are explicitly excluded.
        for rel, path in _files(root):
            if f"zapret/{rel}" not in manifest["files"]:
                path.unlink()
        for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir() and not _excluded(path.relative_to(root).as_posix() + "/"):
                try:
                    path.rmdir()  # Empty directories only; never remove logs/history.
                except OSError:
                    pass
        for name, target in destinations.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage / name, target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != manifest["files"][name]:
                raise RecoveryError(f"Не удалось проверить восстановленный файл: {target}")
        for name in ("config.json", "hosts-extra.txt"):
            if f"monitor/{name}" not in manifest["files"]:
                (config.DATA_DIR / name).unlink(missing_ok=True)
        if config.ASSETS_DIR.exists():
            for rel, path in _files(config.ASSETS_DIR):
                if f"monitor/assets/{rel}" not in manifest["files"]:
                    path.unlink()
        if "system/zapret-hosts-block.txt" in manifest["files"]:
            from . import maintenance
            maintenance.restore_hosts_block((stage / "system/zapret-hosts-block.txt").read_text(encoding="utf-8"))
    log(f"[monitor] Восстановлены файлы и настройки из {Path(backup).name}")
    return manifest


def delete_update_copy(backup, root):
    backup = Path(backup)
    if backup.is_symlink() or backup.resolve().parent != config.BACKUP_DIR.resolve():
        raise RecoveryError("Удалять автоматически можно только копии из папки резервных копий.")
    manifest = inspect(backup, root, verify=False)
    if manifest["kind"] != "update":
        raise RecoveryError("Ручные и страховочные копии автоматически не удаляются.")
    backup.unlink()


def verify_user_data(backup, root, merged_lists=None):
    from . import listmerge
    manifest = inspect(backup, root, verify=False)
    for name, digest in manifest["files"].items():
        rel = name.removeprefix("zapret/")
        user_file = name.startswith("monitor/") or (
            listmerge.is_list(rel) and rel.endswith("-user.txt") and rel not in (merged_lists or {})
        ) or rel in ("utils/check_updates.enabled", "utils/game_filter.enabled")
        if not user_file:
            continue
        target = (config.DATA_DIR / name.removeprefix("monitor/")) if name.startswith("monitor/") else Path(root) / rel
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise RecoveryError(f"После обновления изменились пользовательские данные: {target.name}")
