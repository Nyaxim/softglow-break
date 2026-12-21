"""Mouse-shake gesture detector (pure Win32 cursor polling, zero hooks).

Calibrated on real cursor recordings: horizontal back-and-forth swings with a
fast reversal cadence and clear horizontal dominance. Polling runs ONLY while
the pre-break warning is active (0% CPU the rest of the time) and ignores
fullscreen games/video so fast mouse movements in games never false-trigger.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Optional

from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSignal

from . import win32

log = logging.getLogger(__name__)

POLL_MS = 20               # 50 Hz while warning is on screen
MIN_SWING_PX = 180.0       # logical px per single swing (gentle-shake friendly)
MIN_REVERSALS = 4          # direction flips required inside WINDOW_S
WINDOW_S = 0.85            # rolling window for reversals
HORIZ_DOMINANCE = 2.0      # total |dx| must be >= 2x total |dy|
MIN_AVG_SPEED = 1800.0     # logical px/s across the active reversal window
COOLDOWN_S = 2.0


class ShakeDetector(QObject):
    """Emits `shake_detected` when the user briskly shakes the mouse left-right.

    Uses incremental DPR-normalized deltas from `GetDpiForMonitor`, so crossing
    between monitors with different resolutions, negative origins or scaling
    (e.g. 150% laptop + 100% external) never creates a false coordinate jump.
    """

    shake_detected = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._active = False
        self._cooldown_until = 0.0
        self._samples: deque[tuple[float, float, float]] = deque(maxlen=80)
        self._prev_phys: Optional[tuple[int, int]] = None
        self._prev_dpr = 1.0
        self._vx = 0.0
        self._vy = 0.0
        self._dir = 0
        self._anchor_x: Optional[float] = None
        self._extreme_x: Optional[float] = None
        self._reversals: deque[float] = deque()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    def reset(self) -> None:
        self._samples.clear()
        self._reversals.clear()
        self._prev_phys = None
        self._prev_dpr = 1.0
        self._vx = 0.0
        self._vy = 0.0
        self._dir = 0
        self._anchor_x = None
        self._extreme_x = None

    def set_active(self, active: bool) -> None:
        if active == self._active:
            return
        self._active = active
        self.reset()
        if active:
            self._timer.start()
        else:
            self._timer.stop()

    def _poll(self) -> None:
        now = time.monotonic()
        if now < self._cooldown_until:
            return
        pos = win32.cursor_pos_phys()
        if pos is None:
            return
        if win32.foreground_fullscreen_reason() is not None:
            self.reset()
            return
        px, py = pos
        dpr = win32.dpr_for_point_phys(px, py)
        if self._prev_phys is None:
            self._prev_phys = (px, py)
            self._prev_dpr = dpr
        else:
            prev_px, prev_py = self._prev_phys
            mid_dpr = 0.5 * (self._prev_dpr + dpr)
            self._prev_phys = (px, py)
            self._prev_dpr = dpr
            # Symmetric DPR normalization: zero teleport and zero drift across seams.
            self._vx += (px - prev_px) / mid_dpr
            self._vy += (py - prev_py) / mid_dpr
        lx, ly = self._vx, self._vy
        self._samples.append((now, lx, ly))

        # Prune stale samples & reversals outside rolling window.
        cutoff = now - WINDOW_S
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        while self._reversals and self._reversals[0] < cutoff:
            self._reversals.popleft()

        if self._anchor_x is None or self._extreme_x is None:
            self._anchor_x = lx
            self._extreme_x = lx
            self._dir = 0
            return

        if self._dir == 0:
            diff = lx - self._anchor_x
            if abs(diff) >= MIN_SWING_PX:
                self._dir = 1 if diff > 0 else -1
                self._extreme_x = lx
        elif self._dir == 1:
            if lx > self._extreme_x:
                self._extreme_x = lx
            elif self._extreme_x - lx >= MIN_SWING_PX:
                self._reversals.append(now)
                self._anchor_x = self._extreme_x
                self._extreme_x = lx
                self._dir = -1
        else:
            if lx < self._extreme_x:
                self._extreme_x = lx
            elif lx - self._extreme_x >= MIN_SWING_PX:
                self._reversals.append(now)
                self._anchor_x = self._extreme_x
                self._extreme_x = lx
                self._dir = 1

        if len(self._reversals) >= MIN_REVERSALS and len(self._samples) >= 4:
            total_dx = sum(abs(self._samples[i][1] - self._samples[i - 1][1]) for i in range(1, len(self._samples)))
            total_dy = sum(abs(self._samples[i][2] - self._samples[i - 1][2]) for i in range(1, len(self._samples)))
            span_t = max(0.05, self._samples[-1][0] - self._samples[0][0])
            avg_vx = total_dx / span_t
            if total_dx >= HORIZ_DOMINANCE * max(1.0, total_dy) and avg_vx >= MIN_AVG_SPEED:
                log.info(
                    "Mouse shake detected (reversals=%d, dx=%.0f, dy=%.0f, avg_vx=%.0f px/s)",
                    len(self._reversals), total_dx, total_dy, avg_vx,
                )
                self._cooldown_until = now + COOLDOWN_S
                self.reset()
                self.shake_detected.emit()
