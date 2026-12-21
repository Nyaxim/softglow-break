"""Magnification API bindings (Qt-free; shared by the app, the watchdog and --reset-colors).

Important constraints:
  * The Magnification API does not work under WOW64 → requires 64-bit Python
    on 64-bit Windows.
  * All Mag* calls must happen on the thread that called MagInitialize.
  * Only one fullscreen color effect owner at a time; it can conflict with the
    Windows Magnifier.
"""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from pathlib import Path
from typing import Sequence

from .win32 import IS_64BIT

log = logging.getLogger(__name__)


class MAGCOLOREFFECT(ctypes.Structure):
    _fields_ = [("transform", ctypes.c_float * 25)]  # 5x5, row-major


IDENTITY: tuple[float, ...] = (
    1, 0, 0, 0, 0,
    0, 1, 0, 0, 0,
    0, 0, 1, 0, 0,
    0, 0, 0, 1, 0,
    0, 0, 0, 0, 1,
)
# Rec.601 luma weights; rows = input R, G, B contribution to output R, G, B.
GRAYSCALE: tuple[float, ...] = (
    0.299, 0.299, 0.299, 0, 0,
    0.587, 0.587, 0.587, 0, 0,
    0.114, 0.114, 0.114, 0, 0,
    0,     0,     0,     1, 0,
    0,     0,     0,     0, 1,
)


def blend_matrix(level: float) -> tuple[float, ...]:
    """0.0 = full color, 1.0 = full grayscale."""
    level = max(0.0, min(1.0, level))
    return tuple(i + (g - i) * level for i, g in zip(IDENTITY, GRAYSCALE))


class MagnificationAPI:
    def __init__(self) -> None:
        self._dll = None
        self._last_err_log = 0.0
        if not IS_64BIT:
            log.warning("Magnification API unavailable: 32-bit Python (WOW64 unsupported)")
            return
        try:
            dll = ctypes.WinDLL("Magnification", use_last_error=True)
            dll.MagInitialize.restype = wintypes.BOOL
            dll.MagInitialize.argtypes = []
            dll.MagUninitialize.restype = wintypes.BOOL
            dll.MagUninitialize.argtypes = []
            dll.MagSetFullscreenColorEffect.restype = wintypes.BOOL
            dll.MagSetFullscreenColorEffect.argtypes = [ctypes.POINTER(MAGCOLOREFFECT)]
            self._dll = dll
        except (OSError, AttributeError) as exc:
            log.warning("Magnification API unavailable: %s", exc)

    @property
    def available(self) -> bool:
        return self._dll is not None

    def initialize(self) -> bool:
        ok = bool(self._dll and self._dll.MagInitialize())
        if not ok:
            log.warning("MagInitialize failed (error %s)", ctypes.get_last_error())
        return ok

    def uninitialize(self) -> None:
        if self._dll:
            self._dll.MagUninitialize()

    def set_color_effect(self, matrix: Sequence[float]) -> bool:
        if not self._dll:
            return False
        effect = MAGCOLOREFFECT()
        effect.transform[:] = [float(v) for v in matrix]
        ok = bool(self._dll.MagSetFullscreenColorEffect(ctypes.byref(effect)))
        if not ok:
            now = time.monotonic()
            if now - self._last_err_log >= 60.0:
                self._last_err_log = now
                log.warning("MagSetFullscreenColorEffect failed (error %s)", ctypes.get_last_error())
        return ok


def reset_fullscreen_color_effect(repeats: int = 3, gap_s: float = 0.1) -> bool:
    """Standalone reset to identity (startup recovery, watchdog, --reset-colors).

    The identity matrix is applied several times with short pauses: the effect is
    applied asynchronously by the desktop compositor, so a single call immediately
    followed by MagUninitialize may be dropped.
    """
    api = MagnificationAPI()
    if not api.available or not api.initialize():
        return False
    any_ok = False
    try:
        for i in range(max(1, repeats)):
            any_ok = api.set_color_effect(IDENTITY) or any_ok
            if i < repeats - 1:
                time.sleep(gap_s)
    finally:
        api.uninitialize()
    log.info("Standalone color reset finished (ok=%s)", any_ok)
    return any_ok


def recover_stale_state(flag_path: Path) -> bool:
    """If a previous process died while grayscale was on, restore color now.
    Keep the flag when the reset fails so the next launch / watchdog retries."""
    if not flag_path.exists():
        return False
    log.warning("Stale grayscale flag found — restoring screen colors")
    ok = reset_fullscreen_color_effect()
    if ok:
        try:
            flag_path.unlink()
        except OSError:
            pass
    else:
        log.error("Stale grayscale reset failed — flag kept for retry")
    return ok
