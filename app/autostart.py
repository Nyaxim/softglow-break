"""Start-with-Windows via HKCU\\...\\Run (per-user, no admin rights needed)."""
from __future__ import annotations

import logging
import sys
import winreg
from pathlib import Path

from .paths import IS_FROZEN, MAIN_SCRIPT

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Where Settings → Apps → Startup / Task Manager store the user's on/off toggle.
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "SoftglowBreak"  # must match installer.iss


def launch_command() -> str:
    if IS_FROZEN:
        return f'"{sys.executable}"'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")  # no console window at logon
    return f'"{pythonw if pythonw.exists() else exe}" "{MAIN_SCRIPT}"'


def _read(key_path: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            return winreg.QueryValueEx(k, VALUE_NAME)[0]
    except OSError:
        return None


def _delete(key_path: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE_NAME)
    except FileNotFoundError:
        pass


def is_enabled() -> bool:
    if _read(RUN_KEY) is None:
        return False
    approved = _read(APPROVED_KEY)
    # First byte 0x02 = enabled, 0x03 = disabled by the user in Windows Settings.
    if isinstance(approved, (bytes, bytearray)) and approved and approved[0] & 0x01:
        return False
    return True


def set_enabled(enabled: bool) -> None:
    """Raises OSError on registry failure."""
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        _delete(APPROVED_KEY)  # clear a previous "disabled" toggle from Windows Settings
    else:
        _delete(RUN_KEY)
        _delete(APPROVED_KEY)
    log.info("Autostart %s", "enabled" if enabled else "disabled")


def refresh() -> None:
    """If enabled, keep the command pointing at the current location
    (the project folder may have been moved or a new build installed)."""
    current = _read(RUN_KEY)
    if current is not None and current != launch_command():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
            log.info("Autostart path updated")
        except OSError as exc:
            log.warning("Could not update autostart path: %s", exc)
