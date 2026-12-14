"""Update checks and installer hand-off for Zapret Monitor itself."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from . import versions

REPO = "imoshkinlocal/zapret-monitor"
REPO_URL = f"https://github.com/{REPO}"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
SETUP_NAME = "ZapretMonitorSetup.exe"


class UpdateError(RuntimeError):
    pass


@dataclass
class SetupAsset:
    name: str
    url: str
    size: int = 0
    digest: str = ""


@dataclass
class MonitorRelease:
    tag: str
    name: str = ""
    html_url: str = REPO_URL + "/releases"
    body: str = ""
    published_at: str = ""
    prerelease: bool = False
    setup: SetupAsset | None = None

    @property
    def version(self) -> str:
        return self.tag.lstrip("vV")


@dataclass
class MonitorUpdate:
    local: str
    remote: str
    available: bool
    release: MonitorRelease | None = None
    error: str = ""

    @property
    def remote_is_prerelease(self) -> bool:
        return bool(self.release and self.release.prerelease)

    @property
    def remote_label(self) -> str:
        return f"{self.remote} (pre-release)" if self.remote_is_prerelease else self.remote


def _get(url: str, timeout: int = 20) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"ZapretMonitor/{_local_version()}",
            "Accept": "application/vnd.github+json",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"Не удалось получить {url}: {exc}") from exc


def _local_version() -> str:
    from . import __version__

    return __version__


def _parse_release(payload: dict) -> MonitorRelease | None:
    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        return None
    release = MonitorRelease(
        tag=tag,
        name=str(payload.get("name") or "").strip(),
        html_url=str(payload.get("html_url") or REPO_URL + "/releases"),
        body=str(payload.get("body") or ""),
        published_at=str(payload.get("published_at") or ""),
        prerelease=bool(payload.get("prerelease")),
    )
    for asset in payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name == SETUP_NAME and url:
            release.setup = SetupAsset(
                name=name,
                url=url,
                size=int(asset.get("size") or 0),
                digest=str(asset.get("digest") or ""),
            )
            break
    return release


def _parse_response(raw: bytes) -> list[MonitorRelease] | None:
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise UpdateError(f"Некорректный ответ GitHub API: {exc}") from exc
    if not isinstance(payload, list):
        message = payload.get("message") if isinstance(payload, dict) else ""
        raise UpdateError(f"GitHub не вернул список релизов. {message}".strip())
    result = []
    for item in payload:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        release = _parse_release(item)
        if release is not None:
            result.append(release)
    return result


def releases(timeout: int = 20) -> list[MonitorRelease]:
    payload = _parse_response(_get(RELEASES_API, timeout=timeout)) or []
    payload.sort(key=lambda item: versions.version_key(item.tag), reverse=True)
    return payload


def latest_release(timeout: int = 20) -> MonitorRelease:
    """Newest release from the list and the ``latest`` endpoint.

    GitHub's release list can lag behind after a new tag is published: the
    list still returns the previous release while ``/releases/latest`` already
    points to the new one.  Both answers are compared so the check does not
    report an outdated version.
    """
    candidates: list[MonitorRelease] = []
    errors: list[str] = []
    try:
        raw = _get(LATEST_RELEASE_API, timeout=timeout)
    except UpdateError as exc:
        errors.append(str(exc))
    else:
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            payload = None
        release = _parse_release(payload) if isinstance(payload, dict) else None
        if release is not None:
            candidates.append(release)
    try:
        candidates.extend(releases(timeout=timeout))
    except UpdateError as exc:
        errors.append(str(exc))
    if not candidates:
        message = errors[-1] if errors else "GitHub не вернул релизов Zapret Monitor"
        raise UpdateError(message)
    return max(candidates, key=lambda item: versions.version_key(item.tag))


def open_release(release: MonitorRelease) -> bool:
    """Open the release page in the default browser."""
    return webbrowser.open(release.html_url or REPO_URL + "/releases")


def check_for_update(local: str, timeout: int = 20) -> MonitorUpdate:
    """Compare the running version with the newest published release."""
    try:
        release = latest_release(timeout=timeout)
    except UpdateError as exc:
        return MonitorUpdate(local=local, remote="", available=False, error=str(exc))
    available = versions.version_key(release.tag) > versions.version_key(local)
    return MonitorUpdate(
        local=local,
        remote=release.version,
        available=available,
        release=release,
    )


def download_setup(
    release: MonitorRelease,
    destination_dir: str | Path,
    progress=None,
    timeout: int = 120,
) -> Path:
    """Download the setup asset and verify GitHub's SHA-256 digest."""
    asset = release.setup
    if asset is None:
        raise UpdateError("В релизе нет файла ZapretMonitorSetup.exe")
    destination = Path(destination_dir) / asset.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        asset.url, headers={"User-Agent": f"ZapretMonitor/{_local_version()}"}
    )
    hasher = hashlib.sha256()
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            total = int(response.headers.get("Content-Length") or asset.size or 0)
            with destination.open("wb") as handle:
                while True:
                    chunk = response.read(262144)
                    if not chunk:
                        break
                    handle.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    if progress is not None:
                        try:
                            progress(done, total)
                        except Exception:  # noqa: BLE001
                            pass
    except Exception as exc:  # noqa: BLE001 - сеть, диск, обрезанный ответ
        destination.unlink(missing_ok=True)
        raise UpdateError(f"Не удалось скачать установщик: {exc}") from exc

    expected = asset.digest.strip().lower()
    if expected.startswith("sha256:"):
        actual = hasher.hexdigest()
        if actual != expected.removeprefix("sha256:"):
            destination.unlink(missing_ok=True)
            raise UpdateError("Скачанный установщик не совпал по контрольной сумме")
    if asset.size and done != asset.size:
        destination.unlink(missing_ok=True)
        raise UpdateError("Скачанный установщик неполный")
    return destination


def schedule_install(
    setup_path: str | Path,
    install_dir: str | Path,
    zapret_dir: str | Path,
    pid: int | None = None,
) -> Path:
    """Run the downloaded setup after this process exits.

    The helper waits for the current PID so the installer never overwrites files
    that the running application still holds open.
    """
    setup_path = Path(setup_path)
    handle, name = tempfile.mkstemp(
        prefix="zapret-monitor-update-", suffix=".cmd", dir=tempfile.gettempdir()
    )
    os.close(handle)
    script = Path(name)
    lines = ["@echo off", "chcp 65001 >nul"]
    if pid:
        lines += [
            ":wait",
            f'tasklist /FI "PID eq {pid}" /NH | find "{pid}" >nul',
            "if not errorlevel 1 (",
            "  timeout /t 1 /nobreak >nul",
            "  goto wait",
            ")",
        ]
    else:
        lines += ["timeout /t 3 /nobreak >nul"]
    lines.append(
        f'start "" "{setup_path}" --silent '
        f'--install-dir "{install_dir}" --zapret-dir "{zapret_dir}" '
        f"--no-git --no-download-zapret"
    )
    script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    flags = 0
    if os.name == "nt":
        # No window: with DETACHED_PROCESS the console children of cmd allocate
        # a fresh visible console, which surfaced as an empty "find <pid>" box.
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        ["cmd", "/c", str(script)],
        close_fds=True,
        creationflags=flags,
        cwd=str(script.parent),
    )
    return script
