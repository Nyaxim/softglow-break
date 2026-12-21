"""Module C (mode 4) — animated grayscale via MagSetFullscreenColorEffect."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer

from .magnification import IDENTITY, MagnificationAPI, blend_matrix, reset_fullscreen_color_effect

log = logging.getLogger(__name__)


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


class GrayscaleController(QObject):
    """Smoothly animates saturation 100% → 0% → 100%.

    Safety design:
      * The flag file is written BEFORE the first non-identity matrix and removed only
        after colors are restored, so it exists for as long as the screen may be gray.
        If the flag cannot be written, grayscale is not started at all.
      * Restoring colors is NOT a single call. The effect is applied asynchronously by
        the compositor, so the identity matrix is re-applied a few times (RELEASE_GAP_MS
        apart) and only then is MagUninitialize called. Previously both happened in the
        same millisecond, which could leave the screen gray.
      * Every step is logged (%LOCALAPPDATA%\\SoftglowBreak\\softglowbreak.log).
    """

    FRAME_MS = 16
    RELEASE_REPEATS = 3
    RELEASE_GAP_MS = 250

    def __init__(self, flag_path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._api = MagnificationAPI()
        self._flag = flag_path
        self._initialized = False
        self._level = 0.0
        self._from = 0.0
        self._to = 0.0
        self._anim_start = 0.0
        self._anim_s = 1.0
        self._pulse_fade_ms = 1200
        self._release_left = 0
        self._release_ok = False
        self.last_error = ""

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._step)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setSingleShot(True)
        self._pulse_timer.timeout.connect(lambda: self.fade_to(0.0, self._pulse_fade_ms))

        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.timeout.connect(self._release_tick)

    @property
    def available(self) -> bool:
        return self._api.available

    # ----------------------------------------------------------------- public
    def fade_to(self, target: float, fade_ms: int) -> bool:
        """Returns False only if grayscale could not be started (target > 0)."""
        self._pulse_timer.stop()
        if target > 0:
            self._release_timer.stop()  # a new break cancels a pending restore
            self._release_left = 0
            if not self._begin_effect():
                return False
        else:
            if not self._initialized or self._release_timer.isActive():
                return True  # nothing to fade, or restore already in progress
        self._from, self._to = self._level, target
        self._anim_start = time.monotonic()
        self._anim_s = max(0.05, fade_ms / 1000.0)
        if not self._timer.isActive():
            self._timer.start()
        return True

    def pulse(self, hold_s: float, fade_ms: int) -> bool:
        """Fade to grayscale, hold for `hold_s`, then fade back to color."""
        if not self.fade_to(1.0, fade_ms):
            return False
        self._pulse_fade_ms = fade_ms
        self._pulse_timer.start(int(fade_ms + hold_s * 1000))
        return True

    def restore_immediately(self) -> None:
        """Synchronous restore for shutdown / crash handlers (blocks ~0.2 s)."""
        self._timer.stop()
        self._pulse_timer.stop()
        self._release_timer.stop()
        if not self._initialized:
            return
        log.info("Grayscale: synchronous restore")
        ok = False
        for i in range(self.RELEASE_REPEATS):
            ok = self._api.set_color_effect(IDENTITY) or ok
            if i < self.RELEASE_REPEATS - 1:
                time.sleep(0.08)
        self._release_ok = ok
        self._finish_release()

    shutdown = restore_immediately

    def force_restore(self) -> bool:
        """User-triggered 'Restore screen colors'. Works even if this controller
        believes the screen is already in color."""
        self._timer.stop()
        self._pulse_timer.stop()
        self._release_timer.stop()
        if self._initialized:
            self.restore_immediately()
            return self._release_ok
        ok = reset_fullscreen_color_effect(repeats=4, gap_s=0.15)
        if ok:
            self._remove_flag()
        log.info("Grayscale: forced restore ok=%s", ok)
        return ok

    # ---------------------------------------------------------------- private
    def _begin_effect(self) -> bool:
        if self._initialized:
            return True
        if not self._api.available:
            self.last_error = "Magnification API unavailable"
            return False
        if not self._write_flag():
            return False  # never go gray without the safety flag
        if not self._api.initialize():
            self.last_error = "MagInitialize failed"
            self._remove_flag()
            return False
        self._initialized = True
        log.info("Grayscale: Magnification initialized, effect starting")
        return True

    def _step(self) -> None:
        t = (time.monotonic() - self._anim_start) / self._anim_s
        level = self._from + (self._to - self._from) * _smoothstep(t)
        if t >= 1.0:
            level = self._to
            self._timer.stop()
        self._level = level
        self._api.set_color_effect(blend_matrix(level))
        if t >= 1.0 and level <= 0.0:
            self._begin_release()

    def _begin_release(self) -> None:
        log.info("Grayscale: fade-out finished, restoring colors")
        self._release_left = self.RELEASE_REPEATS
        self._release_ok = False
        self._release_tick()

    def _release_tick(self) -> None:
        if not self._initialized:
            return
        ok = self._api.set_color_effect(IDENTITY)
        self._release_ok = self._release_ok or ok
        self._release_left -= 1
        log.info("Grayscale: identity applied ok=%s (%d left)", ok, self._release_left)
        if self._release_left > 0:
            self._release_timer.start(self.RELEASE_GAP_MS)
        else:
            self._finish_release()

    def _finish_release(self) -> None:
        self._api.uninitialize()
        self._initialized = False
        self._level = 0.0
        if self._release_ok:
            self._remove_flag()
            log.info("Grayscale: colors restored, Magnification released")
        else:
            # Keep the flag so the next start / the watchdog retries the reset.
            log.error("Grayscale: could not confirm restore — flag kept for recovery")

    def _write_flag(self) -> bool:
        try:
            self._flag.parent.mkdir(parents=True, exist_ok=True)
            self._flag.write_text("1", encoding="ascii")
            return True
        except OSError as exc:
            self.last_error = str(exc)
            log.error("Grayscale: cannot create safety flag %s: %s", self._flag, exc)
            return False

    def _remove_flag(self) -> None:
        try:
            self._flag.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("Could not remove grayscale flag: %s", exc)
