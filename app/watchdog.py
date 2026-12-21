"""Crash-safety watchdog.

atexit / aboutToQuit / try-finally do NOT run when the process is killed
(Task Manager "End task", TerminateProcess, hard crash). This tiny detached
process waits for the main PID to exit and, if the grayscale flag is still
present, restores normal screen colors. It imports no Qt.
"""
from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Optional

from .magnification import recover_stale_state
from .paths import IS_FROZEN, MAIN_SCRIPT

log = logging.getLogger(__name__)

SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def run_watchdog(args: list[str]) -> int:
    if len(args) < 2:
        return 2
    try:
        pid = int(args[0])
    except ValueError:
        return 2
    flag = Path(args[1])
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        try:
            k32.WaitForSingleObject(handle, INFINITE)
        finally:
            k32.CloseHandle(handle)
    time.sleep(0.2)
    recover_stale_state(flag)  # no-op if the app exited cleanly (flag removed)
    return 0


def spawn_watchdog(flag: Path) -> Optional[subprocess.Popen]:
    pid = str(os.getpid())
    if IS_FROZEN:  # the packaged .exe handles --watchdog itself (see main.py)
        cmd = [sys.executable, "--watchdog", pid, str(flag)]
    else:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")
        cmd = [str(pythonw if pythonw.exists() else exe), str(MAIN_SCRIPT), "--watchdog", pid, str(flag)]

    base_flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    # Try to escape a kill-on-close job (IDE terminals); fall back if not allowed.
    for flags in (base_flags | CREATE_BREAKAWAY_FROM_JOB, base_flags):
        try:
            proc = subprocess.Popen(
                cmd, creationflags=flags, close_fds=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            log.info("Watchdog started (pid %s)", proc.pid)
            return proc
        except OSError:
            continue
    log.warning("Could not start watchdog; crash recovery relies on next startup")
    return None
