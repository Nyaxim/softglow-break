"""Lightweight GitHub Releases update checker and downloader (stdlib + PyQt6 only).

Checks at most once per day (when enabled) via the public GitHub Releases API,
verifies the HTTPS origin and the SHA-256 digest, and hands off installation
to the signed/unsigned Inno Setup installer with `/VERYSILENT /AUTORESTART`.

Fail-closed: an installer is only ever started after its SHA-256 matched the one
published with the release (the asset "digest" GitHub shows for every upload, or a
checksums.txt / sha256sums.txt asset). No published hash = no automatic install;
the user can still download the release manually.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import threading

from PyQt6.QtCore import QObject, pyqtSignal

from . import __version__
from .i18n import tr

log = logging.getLogger(__name__)

REPO = "Nyaxim/softglow-break"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
CHECK_INTERVAL_S = 24 * 3600.0
REQUEST_TIMEOUT_S = 12.0
_ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
_USER_AGENT = f"SoftglowBreak/{__version__}"
_VER_PART_RE = re.compile(r"\d+")


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    page_url: str
    installer_url: str = ""
    installer_name: str = ""
    sha256: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    cleaned = (text or "").strip().lstrip("vV")
    parts = _VER_PART_RE.findall(cleaned.split("-", 1)[0].split("+", 1)[0])
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer(remote: str, current: str = __version__) -> bool:
    r = list(parse_version(remote))
    c = list(parse_version(current))
    n = max(len(r), len(c))
    r.extend([0] * (n - len(r)))
    c.extend([0] * (n - len(c)))
    return tuple(r) > tuple(c)


def _is_safe_github_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _ALLOWED_HOSTS)


def _http_get(url: str, accept: str = "application/vnd.github+json") -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": accept},
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
        return resp.read()


def _parse_checksums(text: str, filename: str) -> str:
    target = filename.lower()
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            name = parts[-1].lstrip("*").rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
            if name == target:
                return parts[0].lower()
    return ""


def _extract_release_info(data: dict) -> Optional[UpdateInfo]:
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return None
    version = tag.lstrip("vV")
    page_url = str(data.get("html_url") or RELEASES_PAGE)
    if not _is_safe_github_url(page_url):
        page_url = RELEASES_PAGE

    installer_url = ""
    installer_name = ""
    sha256 = ""
    checksums_url = ""
    for asset in data.get("assets") or ():
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not name or not _is_safe_github_url(url):
            continue
        low = name.lower()
        if low.endswith(".exe") and "setup" in low:
            installer_url = url
            installer_name = name
            digest = str(asset.get("digest") or "")
            if digest.lower().startswith("sha256:"):
                cand = digest.split(":", 1)[1].strip().lower()
                if re.fullmatch(r"[0-9a-f]{64}", cand):
                    sha256 = cand
        elif low in ("checksums.txt", "sha256sums.txt", "sha256.txt"):
            checksums_url = url

    if installer_name and not sha256 and checksums_url:
        try:
            body = _http_get(checksums_url, accept="text/plain").decode("utf-8", errors="ignore")
            sha256 = _parse_checksums(body, installer_name)
        except Exception:
            log.debug("Could not fetch checksums.txt", exc_info=True)

    return UpdateInfo(
        version=version,
        tag=tag,
        page_url=page_url,
        installer_url=installer_url,
        installer_name=installer_name,
        sha256=sha256,
    )


def launch_installer(installer_path: str) -> None:
    """Launch the downloaded Inno Setup installer silently with auto-restart."""
    subprocess.Popen(
        [
            installer_path,
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
            "/AUTORESTART",
        ],
        close_fds=True,
    )


class UpdateChecker(QObject):
    """Background GitHub release checker and installer downloader."""

    update_available = pyqtSignal(object)     # UpdateInfo
    check_finished = pyqtSignal(bool, str)    # ok, status ("up_to_date"|"available"|"no_releases"|"error")
    download_progress = pyqtSignal(int)       # 0..100
    download_ready = pyqtSignal(str)          # verified local installer path
    download_failed = pyqtSignal(str)         # error text

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._checking = False
        self._downloading = False
        self._latest: Optional[UpdateInfo] = None

    @property
    def latest(self) -> Optional[UpdateInfo]:
        return self._latest

    @property
    def downloading(self) -> bool:
        return self._downloading

    def check_async(self, *, manual: bool = False) -> None:
        if self._checking:
            return
        self._checking = True
        threading.Thread(target=self._check_worker, args=(manual,), daemon=True).start()

    def download_async(self, info: UpdateInfo) -> None:
        if self._downloading or not info.installer_url:
            return
        if not _is_safe_github_url(info.installer_url):
            self.download_failed.emit(tr("upd.bad_url"))
            return
        if not re.fullmatch(r"[0-9a-f]{64}", (info.sha256 or "").lower()):
            log.error("Update %s has no published SHA-256 — automatic install refused", info.version)
            self.download_failed.emit(tr("upd.no_hash"))
            return
        self._downloading = True
        threading.Thread(target=self._download_worker, args=(info,), daemon=True).start()

    # --------------------------------------------------------------- workers
    def _check_worker(self, manual: bool) -> None:
        try:
            raw = _http_get(RELEASES_API)
            data = json.loads(raw.decode("utf-8"))
            info = _extract_release_info(data) if isinstance(data, dict) else None
            if info is None:
                log.info("Update check: no release info found")
                self.check_finished.emit(True, "no_releases")
                return
            if is_newer(info.version, __version__):
                self._latest = info
                log.info("Update available: %s (current %s)", info.version, __version__)
                self.update_available.emit(info)
                self.check_finished.emit(True, "available")
            else:
                self._latest = None
                log.info("Update check: up to date (current %s, latest %s)", __version__, info.version)
                self.check_finished.emit(True, "up_to_date")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                # Repo has no published releases yet — stay quiet on startup.
                log.info("Update check: no published releases yet (HTTP 404)")
                self.check_finished.emit(True, "no_releases")
            else:
                log.warning("Update check failed: HTTP %s", exc.code)
                self.check_finished.emit(False, "error")
        except Exception as exc:
            if manual:
                log.warning("Update check failed: %s", exc)
            else:
                log.info("Update check skipped/offline: %s", exc)
            self.check_finished.emit(False, "error")
        finally:
            self._checking = False

    def _download_worker(self, info: UpdateInfo) -> None:
        dest_dir = Path(tempfile.gettempdir()) / "SoftglowBreak-update"
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", info.installer_name or f"SoftglowBreak-Setup-{info.version}.exe")
        tmp = dest_dir / (safe_name + ".part")
        final = dest_dir / safe_name
        try:
            req = urllib.request.Request(info.installer_url, headers={"User-Agent": _USER_AGENT})
            hasher = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last_pct = -1
                with tmp.open("wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        hasher.update(chunk)
                        done += len(chunk)
                        if total > 0:
                            pct = min(100, int(done * 100 / total))
                            if pct != last_pct:
                                last_pct = pct
                                self.download_progress.emit(pct)
            digest = hasher.hexdigest().lower()
            if digest != info.sha256.lower():
                tmp.unlink(missing_ok=True)
                log.error("Update SHA-256 mismatch: expected %s, got %s", info.sha256, digest)
                self.download_failed.emit(tr("upd.hash_mismatch"))
                return
            tmp.replace(final)
            self.download_progress.emit(100)
            log.info("Update downloaded and verified: %s (sha256=%s)", final, digest[:12])
            self.download_ready.emit(str(final))
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            log.error("Update download failed: %s", exc)
            self.download_failed.emit(str(exc))
        finally:
            self._downloading = False
