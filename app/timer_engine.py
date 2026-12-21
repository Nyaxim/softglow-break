"""Module A (logic) — work/break state machine with idle reset, pause and postpone."""
from __future__ import annotations

import datetime
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .activity import ActivityMonitor
from .config import Config, within_working_hours

log = logging.getLogger(__name__)


class EngineState(Enum):
    # Values are for logging only; UI text comes from i18n (state.<name>).
    WORKING = "Working"
    IDLE_MEDIA = "Idle / Media"
    BREAK = "Break Active"
    PAUSED = "Paused"
    AWAY = "Away (reset)"
    QUIET = "Outside working hours"
    CALL = "In a call"


@dataclass(frozen=True)
class EngineStatus:
    state: EngineState
    remaining_s: float                  # until break (work states) / until break end (BREAK)
    progress: float                     # 0..1 of the current phase
    pause_remaining_s: Optional[float]  # None while paused = until restart
    work_elapsed_s: float
    postponed: bool                     # current cycle was extended with Postpone
    in_call: bool = False               # microphone / camera in use
    in_meeting: bool = False            # …by a meeting app (chimes muted)
    micro: bool = False                 # a short break is showing right now
    since_break_s: float = 0.0          # active time since last completed break / away reset
    skipped_streak: int = 0             # consecutive skips since last completed break / reset


class BreakTimer(QObject):
    status_changed = pyqtSignal(object)   # EngineStatus
    break_started = pyqtSignal(float)     # break length, seconds
    break_finished = pyqtSignal(bool)     # True = completed naturally, False = skipped/postponed/paused
    micro_started = pyqtSignal(float)     # short break, seconds
    micro_finished = pyqtSignal()

    TICK_MS = 1000

    def __init__(
        self,
        config_provider: Callable[[], Config],
        activity: ActivityMonitor,
        parent: QObject | None = None,
        clock: Callable[[], datetime.datetime] = datetime.datetime.now,
    ) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._wall_clock = clock
        self._activity = activity
        self._state = EngineState.WORKING
        self._work_elapsed = 0.0
        # Postpone bookkeeping for the current cycle:
        #   _extra    — seconds added on top of the configured work length
        #   _override — absolute cycle length after a break was postponed
        # Both are cleared when a new cycle starts.
        self._extra = 0.0
        self._override: Optional[float] = None
        self._break_elapsed = 0.0
        self._break_len = 0.0
        self._pause_until: Optional[float] = None
        self._in_call = False
        self._in_meeting = False
        # Short breaks: work time since the last one, and the end of the current one.
        self._micro_elapsed = 0.0
        self._micro_until: Optional[float] = None
        # Continuous screen time since last completed break (or away/quiet reset).
        # Unlike _work_elapsed, skip() and postpone() do NOT reset this.
        self._since_break = 0.0
        self._skips = 0
        self._last = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ----------------------------------------------------------------- public
    @property
    def state(self) -> EngineState:
        return self._state

    def start(self) -> None:
        self._last = time.monotonic()
        self._timer.start()
        self._emit()

    def stop(self) -> None:
        self._timer.stop()

    def pause(self, seconds: Optional[float]) -> None:
        """Pause for N seconds, or until the app/Windows restarts if None.
        The pause lives only in memory, so a reboot always clears it."""
        if self._state is EngineState.BREAK:
            self._end_break(completed=False)
            self._new_cycle()
        self._state = EngineState.PAUSED
        self._pause_until = None if seconds is None else time.monotonic() + seconds
        log.info("Paused %s", "until restart" if seconds is None else f"for {seconds / 60:.0f} min")
        self._emit()

    def resume(self) -> None:
        if self._state is not EngineState.PAUSED:
            return
        self._state = EngineState.WORKING
        self._pause_until = None
        self._last = time.monotonic()
        log.info("Resumed")
        self._emit()

    def skip(self) -> None:
        """During a break: end it. Otherwise: skip the upcoming break (restart the cycle)."""
        if self._state in (EngineState.PAUSED, EngineState.QUIET):
            return
        if self._micro_until is not None and self._state is not EngineState.BREAK:
            log.info("Short break skipped")
            self._end_micro()          # only the short break; the long one stays planned
            self._emit()
            return
        if self._state is EngineState.BREAK:
            self._end_break(completed=False)
        self._state = EngineState.WORKING
        self._skips += 1
        self._new_cycle()
        log.info("Break skipped / cycle restarted (streak=%d, since_break=%.0fs)",
                 self._skips, self._since_break)
        self._emit()

    def postpone(self, seconds: float) -> None:
        """During a break: end it and bring it back in `seconds`.
        Otherwise: move the upcoming break `seconds` later."""
        if self._state in (EngineState.PAUSED, EngineState.QUIET):
            return
        self._end_micro()
        if self._state is EngineState.BREAK:
            self._end_break(completed=False)
            self._new_cycle()
            self._override = float(seconds)
            self._state = EngineState.WORKING
        elif self._override is not None:
            self._override += seconds
        else:
            self._extra += seconds
        log.info("Break postponed by %.0f min", seconds / 60)
        self._emit()

    def break_now(self) -> None:
        """Start a real break immediately (also ends a pause)."""
        if self._state is EngineState.BREAK:
            return
        self._pause_until = None
        self._begin_break(self._config(), reason="manual")
        self._emit()

    def config_changed(self) -> None:
        self._emit()

    def status(self) -> EngineStatus:
        cfg = self._config()
        if self._state is EngineState.BREAK:
            length = max(1.0, self._break_len)
            remaining = max(0.0, length - self._break_elapsed)
            progress = min(1.0, self._break_elapsed / length)
        else:
            length = max(1.0, self._target(cfg))
            remaining = max(0.0, length - self._work_elapsed)
            progress = min(1.0, self._work_elapsed / length)
        pause_rem = None
        if self._state is EngineState.PAUSED and self._pause_until is not None:
            pause_rem = max(0.0, self._pause_until - time.monotonic())
        postponed = self._override is not None or self._extra > 0
        return EngineStatus(self._state, remaining, progress, pause_rem, self._work_elapsed, postponed,
                            self._in_call, self._in_meeting, self._micro_until is not None,
                            self._since_break, self._skips)

    # ---------------------------------------------------------------- private
    def _target(self, cfg: Config) -> float:
        if self._override is not None:
            return self._override
        return cfg.work_minutes * 60 + self._extra

    def _new_cycle(self) -> None:
        self._work_elapsed = 0.0
        self._extra = 0.0
        self._override = None
        self._micro_elapsed = 0.0
        self._end_micro()

    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.0, now - self._last)
        self._last = now
        cfg = self._config()
        if cfg.call_keeps_timer or cfg.call_mutes_sound:
            self._in_call = bool(self._activity.call_apps())
            self._in_meeting = self._activity.in_meeting()
        else:
            self._in_call = self._in_meeting = False

        if self._micro_until is not None and (now >= self._micro_until or self._state in (
                EngineState.PAUSED, EngineState.BREAK)):
            self._end_micro()

        if self._state is EngineState.PAUSED:
            if self._pause_until is not None and now >= self._pause_until:
                log.info("Pause expired")
                self._state = EngineState.WORKING
                self._pause_until = None
            self._emit()
            return

        # Working hours. A running break is allowed to finish; after it (or right away
        # when working) the app goes quiet and the cycle restarts when hours begin.
        quiet = not within_working_hours(cfg, self._wall_clock())
        if quiet and self._state is not EngineState.BREAK:
            if self._state is not EngineState.QUIET:
                log.info("Outside working hours — reminders are quiet")
            self._state = EngineState.QUIET
            self._since_break = 0.0
            self._skips = 0
            self._new_cycle()
            self._emit()
            return
        if self._state is EngineState.QUIET:
            log.info("Working hours started")
            self._state = EngineState.WORKING
            self._new_cycle()

        threshold = cfg.idle_reset_minutes * 60
        if dt >= 10.0 and dt < threshold:
            log.info("Short time gap of %.0fs while %s (sleep/stall?)", dt, self._state.name)
        if self._state is EngineState.BREAK:
            if dt >= threshold:
                # PC slept/hibernated during the break: end it silently and reset.
                self._end_break(completed=False)
                self._reset_away(f"time gap of {dt:.0f}s during break (sleep/hibernate)")
                self._emit()
                return
            self._break_elapsed += dt
            if self._break_elapsed >= self._break_len:
                self._end_break(completed=True)
                self._since_break = 0.0
                self._skips = 0
                self._new_cycle()
                self._state = EngineState.WORKING
            self._emit()
            return

        # time.monotonic() on Windows includes sleep/hibernate. A gap longer than the
        # idle threshold means the PC was suspended: the user was away.
        if dt >= threshold:
            self._reset_away(f"time gap of {dt:.0f}s (sleep/hibernate)")
            self._emit()
            return

        sample = self._activity.sample(threshold)
        call = self._in_call and cfg.call_keeps_timer
        if sample.input_idle_s < threshold:
            # mouse/keyboard/gamepad active
            self._state = EngineState.CALL if call else EngineState.WORKING
            self._work_elapsed += dt
            self._since_break += dt
        elif call:
            self._state = EngineState.CALL              # talking, not touching the PC
            self._work_elapsed += dt
            self._since_break += dt
        elif sample.media_active:
            self._state = EngineState.IDLE_MEDIA        # hands-free fullscreen video
            self._work_elapsed += dt
            self._since_break += dt
        else:
            self._reset_away(f"idle {sample.input_idle_s:.0f}s, no fullscreen video, no call")

        if self._state is not EngineState.AWAY:
            if self._work_elapsed >= self._target(cfg):
                self._begin_break(cfg)
            elif cfg.micro_enabled:
                self._micro_elapsed += dt
                self._maybe_micro(cfg, now)
            else:
                self._micro_elapsed = 0.0
        self._emit()

    def _maybe_micro(self, cfg: Config, now: float) -> None:
        """Short break every micro_every_minutes of work. Skipped when the long break
        (or its heads-up) is close anyway, so the two never overlap."""
        if not cfg.micro_enabled or self._micro_until is not None:
            return
        every = cfg.micro_every_minutes * 60
        if self._micro_elapsed < every:
            return
        self._micro_elapsed = 0.0
        to_break = self._target(cfg) - self._work_elapsed
        if to_break < max(every / 2, cfg.warning_seconds + cfg.micro_seconds + 30):
            log.info("Short break skipped — the long break is %.0f s away", to_break)
            return
        self._micro_until = now + cfg.micro_seconds
        log.info("Short break (%d s)", cfg.micro_seconds)
        self.micro_started.emit(float(cfg.micro_seconds))

    def _end_micro(self) -> None:
        if self._micro_until is not None:
            self._micro_until = None
            self.micro_finished.emit()

    def _reset_away(self, reason: str) -> None:
        if self._state is not EngineState.AWAY:
            log.info("User away — work timer reset (%s)", reason)
        self._state = EngineState.AWAY
        self._since_break = 0.0
        self._skips = 0
        self._new_cycle()

    def _begin_break(self, cfg: Config, reason: str = "scheduled") -> None:
        self._end_micro()
        self._micro_elapsed = 0.0
        self._state = EngineState.BREAK
        self._break_elapsed = 0.0
        self._break_len = cfg.break_minutes * 60
        log.info("Break started (%.0fs, %s)", self._break_len, reason)
        self.break_started.emit(self._break_len)

    def _end_break(self, completed: bool) -> None:
        log.info("Break %s", "completed" if completed else "dismissed")
        self.break_finished.emit(completed)

    def _emit(self) -> None:
        self.status_changed.emit(self.status())
