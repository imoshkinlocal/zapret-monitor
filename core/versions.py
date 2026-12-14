"""Version discovery: local service.bat, upstream version.txt, GitHub releases."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000

RAW_VERSION_URL = (
    "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/main/.service/version.txt"
)
# The ``/releases/latest`` endpoint silently skips pre-releases, so the whole
# list is used instead: upstream ships release candidates as pre-releases and
# they must count as updates too.
RELEASES_API = (
    "https://api.github.com/repos/Flowseal/zapret-discord-youtube/releases?per_page=40"
)
REPO_URL = "https://github.com/Flowseal/zapret-discord-youtube"
USER_AGENT = "ZapretMonitor/1.0 (+https://github.com/Flowseal/zapret-discord-youtube)"


class VersionError(RuntimeError):
    pass


@dataclass
class ReleaseInfo:
    tag: str = ""
    name: str = ""
    html_url: str = REPO_URL + "/releases"
    published_at: str = ""
    body: str = ""
    zip_url: str = ""
    prerelease: bool = False


@dataclass
class UpdateInfo:
    local: str
    remote: str
    available: bool
    release: ReleaseInfo | None = None

    @property
    def remote_is_prerelease(self) -> bool:
        return bool(self.release and self.release.prerelease)

    @property
    def remote_label(self) -> str:
        """Version string for the UI, with a pre-release marker when needed."""
        return f"{self.remote} (pre-release)" if self.remote_is_prerelease else self.remote


def http_get(url: str, timeout: int = 15, headers: dict[str, str] | None = None) -> bytes:
    request_headers = {"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise VersionError(f"Не удалось получить {url}: {exc}") from exc


def local_version(zapret_dir: str | Path) -> str:
    service_bat = Path(zapret_dir) / "service.bat"
    try:
        text = service_bat.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise VersionError(f"Не найден {service_bat}: {exc}") from exc
    match = re.search(r'LOCAL_VERSION\s*=\s*"?([0-9][0-9A-Za-z._-]*)"?', text, re.IGNORECASE)
    if not match:
        raise VersionError("В service.bat не найдена переменная LOCAL_VERSION")
    return match.group(1).strip()


_TAG_VERSION_CACHE: dict[tuple[str, str], str | None] = {}


def _read_tag_version(root: Path, tag: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "show", f"{tag}:service.bat"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    match = re.search(
        r'LOCAL_VERSION\s*=\s*"?([0-9][0-9A-Za-z._-]*)"?',
        result.stdout,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def tag_file_version(zapret_dir: str | Path, tag: str) -> str | None:
    """``LOCAL_VERSION`` stored in the tag's own service.bat, or None.

    Tells a pre-release (its service.bat keeps the previous version) from files
    replaced by hand after the monitor installed the tag.
    """
    tag = (tag or "").strip()
    if not tag:
        return None
    key = (str(Path(zapret_dir)), tag.lower())
    if key not in _TAG_VERSION_CACHE:
        _TAG_VERSION_CACHE[key] = _read_tag_version(Path(zapret_dir), tag)
    return _TAG_VERSION_CACHE[key]


def installed_version(
    zapret_dir: str | Path,
    installed_tag: str = "",
    *,
    file_version: str | None = None,
    installed_file_version: str = "",
    tag_file_version: str | None = None,
) -> str:
    """Version of the build that is actually on disk.

    Upstream pre-releases keep the previous ``LOCAL_VERSION`` in ``service.bat``
    (e.g. ``2.0.0-rc2`` still reports ``1.10.4``), so the release tag recorded
    by the monitor is the only evidence of the installed build. The tag is
    trusted only while the files still match it: the monitor stores the file
    version its install left behind (``installed_file_version``), or the tag's
    own service.bat reports the same version. Files replaced by hand make the
    file version win.
    """
    if file_version is None:
        try:
            file_version = local_version(zapret_dir)
        except VersionError:
            file_version = ""
    tag = (installed_tag or "").strip()
    if tag and (not file_version or version_key(tag) > version_key(file_version)):
        expected = (installed_file_version or "").strip() or tag_file_version
        if not expected or expected == file_version:
            return tag
    return file_version or tag


def remote_version(timeout: int = 15) -> str:
    raw = http_get(RAW_VERSION_URL, timeout=timeout).decode("utf-8", "replace").strip()
    if not raw:
        raise VersionError("Пустой ответ от version.txt")
    return raw.splitlines()[0].strip()


_NUMBERED = re.compile(r"(\d+)([A-Za-z]*)")


def _version_parts(value: str) -> tuple[tuple[int, ...], str, tuple[str, ...]]:
    text = (value or "").strip().lstrip("vV")
    core, _, pre = text.partition("-")
    numbers: list[int] = []
    letters = ""
    for number, tail in _NUMBERED.findall(core):
        numbers.append(int(number))
        if tail:
            letters += tail.lower()
    if not numbers:
        numbers = [0]
    identifiers = tuple(re.findall(r"[0-9A-Za-z]+", pre))
    return tuple(numbers), letters, identifiers


def _identifier_key(item: str) -> tuple[int, int, str]:
    """Sort key for one prerelease identifier (``rc2``, ``beta``, ``3``)."""
    if item.isdigit():
        return (0, int(item), "")
    match = re.fullmatch(r"([A-Za-z]*)(\d*)", item)
    name, digits = match.groups() if match else (item, "")
    return (1, int(digits or 0), name.lower())


def version_key(value: str) -> tuple:
    """Sortable key that understands suffixes: 1.9.9 < 1.9.9d < 2.0.0-rc2 < 2.0.0.

    Pre-releases sort *before* the matching final release, like semver does,
    while upstream's lettered builds (``1.9.9d``, ``1.9.0b``) sort after the
    plain version they extend.
    """
    numbers, letters, identifiers = _version_parts(value)
    padded = numbers + (0,) * max(0, 4 - len(numbers))
    if identifiers:
        return (padded, 0, tuple(_identifier_key(item) for item in identifiers))
    if letters:
        return (padded, 2, tuple((1, 0, char) for char in letters))
    return (padded, 1, ())


def is_newer(remote: str, local: str) -> bool:
    return version_key(remote) > version_key(local)


def _release_from_payload(payload: dict) -> ReleaseInfo:
    release = ReleaseInfo(
        tag=str(payload.get("tag_name") or "").strip(),
        name=str(payload.get("name") or "").strip(),
        html_url=str(payload.get("html_url") or REPO_URL + "/releases"),
        published_at=str(payload.get("published_at") or ""),
        body=str(payload.get("body") or ""),
        prerelease=bool(payload.get("prerelease")),
    )
    for asset in payload.get("assets") or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name.lower().endswith(".zip") and url:
            release.zip_url = url
    return release


def releases(timeout: int = 15) -> list[ReleaseInfo]:
    """All published (non-draft) releases, newest first, pre-releases included."""
    raw = http_get(
        RELEASES_API,
        timeout=timeout,
        headers={"Accept": "application/vnd.github+json"},
    )
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise VersionError(f"Некорректный ответ GitHub API: {exc}") from exc
    if not isinstance(payload, list):
        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("message") or "")
        raise VersionError(f"GitHub не вернул список релизов. {message}".strip())

    result: list[ReleaseInfo] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        info = _release_from_payload(item)
        if info.tag:
            result.append(info)
    result.sort(key=lambda item: version_key(item.tag), reverse=True)
    return result


def latest_release(timeout: int = 15) -> ReleaseInfo:
    """Newest published release; pre-releases are considered too."""
    items = releases(timeout=timeout)
    if not items:
        raise VersionError("GitHub не вернул ни одного релиза zapret")
    return items[0]


def _installed_release(installed_tag: str, release: ReleaseInfo | None) -> bool:
    if not installed_tag or release is None:
        return False
    return installed_tag.strip().lower() == release.tag.strip().lower()


def check_for_update(
    zapret_dir: str | Path,
    timeout: int = 15,
    installed_tag: str = "",
    installed_file_version: str = "",
) -> UpdateInfo:
    """Compare the installed build with upstream.

    ``installed_tag`` is the GitHub release tag installed by the monitor. It is
    needed because upstream release candidates keep the previous value of
    ``LOCAL_VERSION`` in ``service.bat`` (e.g. ``2.0.0-rc2`` still reports
    ``1.10.4``), so the file version alone cannot tell that the newest
    pre-release is already installed. ``UpdateInfo.local`` therefore reports the
    build that is actually installed, not the value written in ``service.bat``.
    """
    tag_version = None
    if installed_tag and not installed_file_version:
        tag_version = tag_file_version(zapret_dir, installed_tag)
    local = installed_version(
        zapret_dir,
        installed_tag,
        installed_file_version=installed_file_version,
        tag_file_version=tag_version,
    )

    candidates: list[str] = []
    try:
        candidates.append(remote_version(timeout=timeout))
    except VersionError:
        pass
    try:
        release_list = releases(timeout=timeout)
    except VersionError:
        release_list = []
    if not candidates and not release_list:
        raise VersionError(
            "Не удалось получить список релизов zapret с GitHub. Проверьте подключение к сети."
        )
    if release_list:
        candidates.append(release_list[0].tag)

    best = max(candidates, key=version_key)
    # Only attach a release when it really is the version being offered; if the
    # version came from version.txt (or is newer than any tag), tags and
    # pre-release flags must not be borrowed from an unrelated release.
    release = next((item for item in release_list if item.tag == best), None)

    available = is_newer(best, local)
    # A recorded tag only proves the build is installed while the files still
    # match it; after a manual replacement the tag must not hide the update.
    if (
        available
        and release is not None
        and release.tag == best
        and _installed_release(installed_tag, release)
        and version_key(local) >= version_key(release.tag)
    ):
        available = False

    return UpdateInfo(local=local, remote=best, available=available, release=release)


def release_zip_url(version: str) -> str:
    return (
        f"{REPO_URL}/releases/download/{version}/"
        f"zapret-discord-youtube-{version}.zip"
    )
