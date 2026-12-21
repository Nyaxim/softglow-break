"""Module A — activity sensing: keyboard/mouse, XInput gamepads, fullscreen video."""
from __future__ import annotations

import ctypes
import logging
import math
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer

from . import win32
from .config import Config

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# XInput
# --------------------------------------------------------------------------- #
class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", ctypes.c_ubyte),   # NB: wintypes.BYTE is signed — wrong here
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


ERROR_SUCCESS = 0
LEFT_THUMB_DEADZONE = 7849
RIGHT_THUMB_DEADZONE = 8689
TRIGGER_THRESHOLD = 30
STICK_DELTA = 3000          # ignore analog jitter smaller than this between polls
RECONNECT_PROBE_S = 3.0     # XInputGetState on an empty slot is slow; probe rarely


class GamepadMonitor:
    """Tracks the last *meaningful* controller input across XInput slots 0–3.

    dwPacketNumber alone is not enough: worn sticks jitter and bump the packet
    number constantly, which would make the user look permanently "active".
    So a packet change only counts if buttons/triggers/sticks changed noticeably,
    and a held input (button, trigger, stick outside deadzone) counts as activity.
    """

    def __init__(self) -> None:
        self._get_state = self._load_xinput()
        self._prev: list[Optional[tuple]] = [None] * 4
        self._next_probe = [0.0] * 4
        self._last_activity = float("-inf")

    @staticmethod
    def _load_xinput():
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                dll = ctypes.WinDLL(name)
            except OSError:
                continue
            fn = dll.XInputGetState
            fn.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_STATE)]
            fn.restype = wintypes.DWORD
            log.info("XInput loaded from %s.dll", name)
            return fn
        log.warning("No XInput DLL found; gamepad activity will be ignored")
        return None

    @property
    def available(self) -> bool:
        return self._get_state is not None

    def poll(self) -> None:
        if self._get_state is None:
            return
        now = time.monotonic()
        for slot in range(4):
            if self._prev[slot] is None and now < self._next_probe[slot]:
                continue
            st = XINPUT_STATE()
            if self._get_state(slot, ctypes.byref(st)) != ERROR_SUCCESS:
                self._prev[slot] = None
                self._next_probe[slot] = now + RECONNECT_PROBE_S
                continue
            g = st.Gamepad
            snap = (
                st.dwPacketNumber, g.wButtons, g.bLeftTrigger, g.bRightTrigger,
                g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY,
            )
            prev = self._prev[slot]
            self._prev[slot] = snap
            changed = prev is not None and snap[0] != prev[0] and self._moved(prev, snap)
            if changed or self._engaged(snap):
                self._last_activity = now

    @staticmethod
    def _engaged(s: tuple) -> bool:
        _, buttons, lt, rt, lx, ly, rx, ry = s
        return (
            buttons != 0
            or lt > TRIGGER_THRESHOLD
            or rt > TRIGGER_THRESHOLD
            or math.hypot(lx, ly) > LEFT_THUMB_DEADZONE
            or math.hypot(rx, ry) > RIGHT_THUMB_DEADZONE
        )

    @staticmethod
    def _moved(a: tuple, b: tuple) -> bool:
        if a[1] != b[1]:
            return True
        if abs(a[2] - b[2]) > TRIGGER_THRESHOLD or abs(a[3] - b[3]) > TRIGGER_THRESHOLD:
            return True
        return any(abs(a[i] - b[i]) > STICK_DELTA for i in range(4, 8))

    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_activity


# --------------------------------------------------------------------------- #
# Combined monitor
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ActivitySample:
    kbm_idle_s: float
    gamepad_idle_s: float
    fullscreen_foreground: bool
    display_wake_lock: Optional[bool]
    media_active: bool

    @property
    def input_idle_s(self) -> float:
        return min(self.kbm_idle_s, self.gamepad_idle_s)


class ActivityMonitor(QObject):
    # Polling at 4 Hz catches a quick press+release that a 1 s poll would miss.
    GAMEPAD_POLL_MS = 250
    CALL_CHECK_S = 2.0          # registry check for microphone / camera in use

    def __init__(self, config_provider: Callable[[], Config], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._pad = GamepadMonitor()
        self._timer = QTimer(self)
        self._timer.setInterval(self.GAMEPAD_POLL_MS)
        self._timer.timeout.connect(self._pad.poll)
        self._wake_query_warned = False
        self._call_apps: list[str] = []
        self._call_checked = float("-inf")

    def start(self) -> None:
        if self._pad.available:
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def in_meeting(self) -> bool:
        """A meeting app (not Discord etc.) is using the microphone / camera."""
        return any(win32.is_meeting_app(a) for a in self.call_apps())

    def call_apps(self) -> list[str]:
        """Apps using the microphone or camera right now (cached for CALL_CHECK_S)."""
        now = time.monotonic()
        if now - self._call_checked >= self.CALL_CHECK_S:
            self._call_checked = now
            try:
                apps = sorted(
                    set(win32.active_microphone_apps())
                    | set(win32.apps_using("microphone"))
                    | set(win32.apps_using("webcam"))
                )
            except Exception:
                log.exception("Call detection failed")
                apps = []
            if apps != self._call_apps:
                if apps:
                    meeting = any(win32.is_meeting_app(a) for a in apps)
                    log.info("Call detected: %s (meeting=%s)", ", ".join(apps), meeting)
                else:
                    log.info("Call ended")
            self._call_apps = apps
        return self._call_apps

    def sample(self, idle_threshold_s: float) -> ActivitySample:
        kbm = win32.input_idle_seconds()
        pad = self._pad.idle_seconds()
        fullscreen, wake, media = False, None, False
        cfg = self._config()

        # Video checks are only relevant (and only run) once input is idle.
        if cfg.media_keeps_timer and min(kbm, pad) >= idle_threshold_s:
            fullscreen = win32.foreground_window_is_fullscreen()
            wake = win32.display_required_active()
            if wake is None and not self._wake_query_warned:
                log.warning("CallNtPowerInformation failed; video detection uses fullscreen only")
                self._wake_query_warned = True
            if cfg.media_require_wake_lock and wake is not None:
                media = fullscreen and wake
            else:
                media = fullscreen

        return ActivitySample(kbm, pad, fullscreen, wake, media)
