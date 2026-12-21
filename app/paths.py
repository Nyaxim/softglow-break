"""Filesystem locations used by the app (no Qt imports)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def _app_dir() -> Path:
    # PyInstaller build: folder of the .exe. Source run: project root.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


APP_DIR = _app_dir()
MAIN_SCRIPT = APP_DIR / "main.py"
IS_FROZEN = bool(getattr(sys, "frozen", False))

# Bundled UI assets (app.ico, logo.png). PyInstaller 6 places --add-data files
# inside sys._MEIPASS (_internal/), while source runs read from <project>/assets.
_meipass = getattr(sys, "_MEIPASS", None)
ASSETS_DIR = Path(_meipass) / "assets" if _meipass else APP_DIR / "assets"

# Extra sounds from the author: <project>/sounds when run from source; in an
# installed app <install folder>/sounds — copied there by the installer only if
# "Include extra sounds" is ticked, and removed on update when it is unticked.
SOUNDS_DIR = APP_DIR / "sounds"

# Settings live in the user's roaming profile: always writable, survives
# reinstalls/updates, and works when the app is installed under Program Files.
CONFIG_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "SoftglowBreak"
CONFIG_PATH = CONFIG_DIR / "config.json"
# Your own sounds: kept in your profile, so app updates and uninstalls never touch
# them (the installer replaces the program folder, including the bundled sounds).
USER_SOUNDS_DIR = CONFIG_DIR / "sounds"
# v1.0 kept config.json next to main.py — migrated automatically on first start.
LEGACY_CONFIG_PATH = APP_DIR / "config.json"

# Runtime data (logs, synthesized sounds, crash-recovery flag).
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "SoftglowBreak"
LOG_PATH = DATA_DIR / "softglowbreak.log"
CACHE_DIR = DATA_DIR / "cache"

# Exists for as long as a grayscale color effect may be active on screen.
# Used by the watchdog and by startup recovery to undo a stuck grayscale screen.
GRAYSCALE_FLAG = DATA_DIR / "grayscale_active.flag"


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, DATA_DIR, CACHE_DIR, USER_SOUNDS_DIR):
        d.mkdir(parents=True, exist_ok=True)
