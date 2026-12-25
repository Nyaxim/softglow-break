"""Thin ctypes bindings for every Win32 API the app needs.

Deliberately Qt-free so it can run before QApplication (DPI awareness).
pywin32 is not required: everything is plain ctypes.
"""
from __future__ import annotations

import ctypes
import logging
import winreg
from ctypes import wintypes
from typing import Optional, Tuple

log = logging.getLogger(__name__)

IS_64BIT = ctypes.sizeof(ctypes.c_void_p) == 8

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
OVERLAY_EX_STYLES = (
    WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
)

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_NOOWNERZORDER = 0x0200
HWND_TOPMOST = wintypes.HWND(-1)

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

MONITOR_DEFAULTTONEAREST = 0x00000002

ES_DISPLAY_REQUIRED = 0x00000002
SYSTEM_EXECUTION_STATE = 16  # POWER_INFORMATION_LEVEL::SystemExecutionState

ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

WM_HOTKEY = 0x0312

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
SPI_GETCLIENTAREAANIMATION = 0x1042
# SHQueryUserNotificationState results
QUNS_BUSY = 2                  # a fullscreen app or presentation mode
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

# Shell/desktop window classes that must never count as "fullscreen media".
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


# --------------------------------------------------------------------------- #
# Structures
# --------------------------------------------------------------------------- #
class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


# --------------------------------------------------------------------------- #
# Prototypes
# --------------------------------------------------------------------------- #
def _proto(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


LONG_PTR = ctypes.c_ssize_t
if IS_64BIT:
    _GetWindowLongPtr = user32.GetWindowLongPtrW
    _SetWindowLongPtr = user32.SetWindowLongPtrW
else:  # On 32-bit Windows the *Ptr variants are macros.
    _GetWindowLongPtr = user32.GetWindowLongW
    _SetWindowLongPtr = user32.SetWindowLongW
_proto(_GetWindowLongPtr, LONG_PTR, wintypes.HWND, ctypes.c_int)
_proto(_SetWindowLongPtr, LONG_PTR, wintypes.HWND, ctypes.c_int, LONG_PTR)

_SetWindowPos = _proto(
    user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
_SetWindowDisplayAffinity = _proto(
    user32.SetWindowDisplayAffinity, wintypes.BOOL, wintypes.HWND, wintypes.DWORD
)
_GetForegroundWindow = _proto(user32.GetForegroundWindow, wintypes.HWND)
_GetShellWindow = _proto(user32.GetShellWindow, wintypes.HWND)
_GetDesktopWindow = _proto(user32.GetDesktopWindow, wintypes.HWND)
_IsWindowVisible = _proto(user32.IsWindowVisible, wintypes.BOOL, wintypes.HWND)
_IsIconic = _proto(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
_GetClipCursor = _proto(user32.GetClipCursor, wintypes.BOOL, ctypes.POINTER(RECT))
_GetSystemMetrics = _proto(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_SystemParametersInfoW = _proto(
    user32.SystemParametersInfoW, wintypes.BOOL, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
)
try:
    _SHQueryUserNotificationState = _proto(
        ctypes.WinDLL("shell32").SHQueryUserNotificationState, ctypes.c_long, ctypes.POINTER(ctypes.c_int)
    )
except (OSError, AttributeError):
    _SHQueryUserNotificationState = None
_GetWindowRect = _proto(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(RECT))
_GetCursorPos = _proto(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(POINT))
_DwmGetWindowAttribute = _proto(
    dwmapi.DwmGetWindowAttribute, ctypes.c_long, wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
)
DWMWA_EXTENDED_FRAME_BOUNDS = 9
_GetClassNameW = _proto(
    user32.GetClassNameW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int
)
_MonitorFromWindow = _proto(
    user32.MonitorFromWindow, wintypes.HMONITOR, wintypes.HWND, wintypes.DWORD
)
_GetMonitorInfoW = _proto(
    user32.GetMonitorInfoW, wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)
)
_GetLastInputInfo = _proto(user32.GetLastInputInfo, wintypes.BOOL, ctypes.POINTER(LASTINPUTINFO))
_GetTickCount = _proto(kernel32.GetTickCount, wintypes.DWORD)
_RegisterHotKey = _proto(
    user32.RegisterHotKey, wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT
)
_UnregisterHotKey = _proto(user32.UnregisterHotKey, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_CreateMutexW = _proto(
    kernel32.CreateMutexW, wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR
)
_CloseHandle = _proto(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
_CreateToolhelp32Snapshot = _proto(
    kernel32.CreateToolhelp32Snapshot, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD
)
_Process32FirstW = _proto(
    kernel32.Process32FirstW, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)
)
_Process32NextW = _proto(
    kernel32.Process32NextW, wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)
)
_GetCurrentProcess = _proto(kernel32.GetCurrentProcess, wintypes.HANDLE)
_SetProcessWorkingSetSize = _proto(
    kernel32.SetProcessWorkingSetSize, wintypes.BOOL, wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t
)
_CallNtPowerInformation = _proto(
    powrprof.CallNtPowerInformation, wintypes.LONG,
    ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
)


# --------------------------------------------------------------------------- #
# DPI awareness
# --------------------------------------------------------------------------- #
def enable_per_monitor_dpi_v2() -> str:
    """Opt into Per-Monitor DPI Awareness v2. MUST run before QApplication()."""
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.restype = wintypes.BOOL
        fn.argtypes = [ctypes.c_void_p]
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (DPI_AWARENESS_CONTEXT)-4
        if fn(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
        if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            return "already-set"  # e.g. set by an application manifest
    except AttributeError:
        pass
    try:  # Windows 8.1 fallback (PROCESS_PER_MONITOR_DPI_AWARE = 2)
        hr = ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        if hr in (0, -2147024891):  # S_OK / E_ACCESSDENIED (already set)
            return "per-monitor-v1"
    except (OSError, AttributeError):
        pass
    try:
        user32.SetProcessDPIAware()
        return "system"
    except AttributeError:
        return "unaware"


# --------------------------------------------------------------------------- #
# Overlay window helpers
# --------------------------------------------------------------------------- #
def apply_overlay_styles(hwnd: int, click_through: bool = True) -> None:
    """Force click-through, no-activate, topmost, tool-window extended styles.

    click_through=False keeps every style except WS_EX_TRANSPARENT: the window then
    receives mouse clicks but still never takes focus (WS_EX_NOACTIVATE).

    WS_EX_TOPMOST cannot be reliably toggled via SetWindowLongPtr alone, so the
    z-order is also enforced with SetWindowPos(HWND_TOPMOST).
    NOTE: we never call SetLayeredWindowAttributes — Qt drives per-pixel alpha via
    UpdateLayeredWindow, and SetLayeredWindowAttributes would break it.
    """
    ex = _GetWindowLongPtr(hwnd, GWL_EXSTYLE)
    new_ex = (ex | OVERLAY_EX_STYLES) & ~WS_EX_APPWINDOW
    if not click_through:
        new_ex &= ~WS_EX_TRANSPARENT
    if new_ex != ex:
        _SetWindowLongPtr(hwnd, GWL_EXSTYLE, new_ex)
    _SetWindowPos(
        hwnd, HWND_TOPMOST, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
    )


def raise_topmost(hwnd: int) -> None:
    """Put the window back on top of the topmost band (cheap; no move/resize/activate).
    Fullscreen games that are re-activated (Alt+Tab back) can end up above our
    overlays even though both are topmost; re-asserting the z-order fixes that."""
    _SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                  SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)


def place_window(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    """Position in *physical* pixels (pixel-perfect under PMv2), topmost, no activation."""
    _SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_NOOWNERZORDER)


def resize_window_phys(hwnd: int, w: int, h: int) -> None:
    """Resize a window in *physical* pixels without moving it or changing z-order."""
    _SetWindowPos(hwnd, 0, 0, 0, w, h, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)


def set_capture_exclusion(hwnd: int, exclude: bool) -> bool:
    """WDA_EXCLUDEFROMCAPTURE (Win10 2004+): visible locally, absent from captures."""
    ok = bool(_SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))
    if not ok:
        log.warning("SetWindowDisplayAffinity failed (error %s)", ctypes.get_last_error())
    return ok


def _monitor_info(hwnd: int) -> Optional[MONITORINFO]:
    hmon = _MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not _GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    return mi


def monitor_rect_for_window(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Full monitor rectangle in physical pixels: (left, top, right, bottom)."""
    mi = _monitor_info(hwnd)
    if mi is None:
        return None
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def monitor_work_rect_for_window(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Monitor rectangle without the taskbar, in physical pixels."""
    mi = _monitor_info(hwnd)
    if mi is None:
        return None
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


def cursor_pos_phys() -> Optional[Tuple[int, int]]:
    """Current mouse position in physical screen pixels."""
    pt = POINT()
    if not _GetCursorPos(ctypes.byref(pt)):
        return None
    return pt.x, pt.y


_MonitorFromPoint = user32.MonitorFromPoint
_MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
_MonitorFromPoint.restype = wintypes.HMONITOR

try:
    _GetDpiForMonitor = ctypes.WinDLL("shcore").GetDpiForMonitor
    _GetDpiForMonitor.argtypes = [
        wintypes.HMONITOR,
        ctypes.c_int,
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
    ]
    _GetDpiForMonitor.restype = ctypes.c_long
except (OSError, AttributeError):
    _GetDpiForMonitor = None


def dpr_for_point_phys(px: int, py: int) -> float:
    """Exact DPI scale factor (e.g. 1.0, 1.25, 1.5, 2.0) of the monitor holding (px, py).

    Works reliably across mixed-DPI multi-monitor setups and negative coordinates.
    """
    if _GetDpiForMonitor is None:
        return 1.0
    hmon = _MonitorFromPoint(POINT(px, py), MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return 1.0
    dx, dy = wintypes.UINT(96), wintypes.UINT(96)
    if _GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
        return dx.value / 96.0
    return 1.0


def window_rect_phys(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Window rectangle (left, top, right, bottom) in physical screen pixels."""
    r = RECT()
    if not _GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


# --------------------------------------------------------------------------- #
# Activity / power state
# --------------------------------------------------------------------------- #
def input_idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (session-wide)."""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not _GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    # Both values are 32-bit tick counts; mask handles the 49.7-day wraparound.
    return ((_GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def display_required_active() -> Optional[bool]:
    """True if the system-wide execution state includes ES_DISPLAY_REQUIRED.

    Returns None if the query itself failed (caller decides on a fallback).
    """
    state = wintypes.ULONG(0)
    status = _CallNtPowerInformation(
        SYSTEM_EXECUTION_STATE, None, 0, ctypes.byref(state), ctypes.sizeof(state)
    )
    if status != 0:
        return None
    return bool(state.value & ES_DISPLAY_REQUIRED)


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _GetClassNameW(hwnd, buf, 256)
    return buf.value


def _visible_bounds(hwnd: int) -> Optional[RECT]:
    """What the user actually sees of the window. GetWindowRect includes the invisible
    resize borders (a maximized window reports -8..+8 past the monitor), DWM's
    extended frame bounds do not."""
    rect = RECT()
    if _DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        return rect
    if _GetWindowRect(hwnd, ctypes.byref(rect)):
        return rect
    return None


def _foreground_covering_window() -> Optional[int]:
    """The foreground window if it is visible, not the shell and covers its monitor."""
    hwnd = _GetForegroundWindow()
    if not hwnd or hwnd in (_GetShellWindow(), _GetDesktopWindow()):
        return None
    if not _IsWindowVisible(hwnd) or _IsIconic(hwnd):
        return None
    if _class_name(hwnd) in _SHELL_CLASSES:
        return None
    rect = _visible_bounds(hwnd)
    if rect is None:
        return None
    mon = monitor_rect_for_window(hwnd)
    if mon is None:
        return None
    left, top, right, bottom = mon
    if rect.left <= left and rect.top <= top and rect.right >= right and rect.bottom >= bottom:
        return hwnd
    return None


def _is_borderless_fullscreen(hwnd: int) -> bool:
    """Covers the monitor AND has no title bar.

    Measured on real apps: browser video fullscreen (Zen, IsZoomed=True), mpv, games
    (Hades II is also "zoomed"), Media Player — all drop the title bar. Maximized
    normal windows (Teams, Zen, editors) keep it, and their visible DWM bounds stop at
    the taskbar. "Zoomed" therefore says nothing and is not used any more."""
    style = _GetWindowLongPtr(hwnd, GWL_STYLE)
    return (style & WS_CAPTION) != WS_CAPTION


def fullscreen_monitor_rect() -> Optional[Tuple[int, int, int, int]]:
    """Monitor rectangle covered by a borderless fullscreen foreground window, or None.
    On that monitor the taskbar is hidden behind the app, so overlays should use the
    whole monitor instead of the work area."""
    hwnd = _foreground_covering_window()
    if hwnd is None or not _is_borderless_fullscreen(hwnd):
        return None
    return monitor_rect_for_window(hwnd)


def cursor_is_clipped() -> bool:
    """True if some app confined the cursor (games that capture the mouse do)."""
    r = RECT()
    if not _GetClipCursor(ctypes.byref(r)):
        return False
    vx, vy = _GetSystemMetrics(SM_XVIRTUALSCREEN), _GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw, vh = _GetSystemMetrics(SM_CXVIRTUALSCREEN), _GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return (r.left, r.top, r.right, r.bottom) != (vx, vy, vx + vw, vy + vh)


def shell_reports_fullscreen() -> bool:
    """Windows' own opinion (Focus Assist uses it). Not reliable on its own."""
    if _SHQueryUserNotificationState is None:
        return False
    state = ctypes.c_int(0)
    if _SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return False
    return state.value in (QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE)


def foreground_fullscreen_reason() -> Optional[str]:
    """Why the foreground looks like a fullscreen app / game, or None.

    Any one signal is enough: a false "fullscreen" only costs a slightly longer hover
    before the HUD opens, while a missed game could let a click land on our button.
    """
    hwnd = _foreground_covering_window()
    if hwnd is not None and _is_borderless_fullscreen(hwnd):
        return "borderless window covers the monitor"
    if cursor_is_clipped():
        return "cursor is confined to a window"
    if shell_reports_fullscreen():
        return "Windows reports a fullscreen app"
    return None


def foreground_window_is_fullscreen() -> bool:
    """Fullscreen video/app check for the activity monitor.

    Only the window test is used here (no cursor/shell signals): this answers
    "is something playing fullscreen", not "is a game capturing the mouse".
    Phantom wake locks from background apps (minimized Discord/Steam) are filtered
    out because those windows are not fullscreen-foreground.
    """
    hwnd = _foreground_covering_window()
    return hwnd is not None and _is_borderless_fullscreen(hwnd)


def animations_enabled() -> bool:
    """Windows setting: Accessibility → Visual effects → Animation effects."""
    value = wintypes.BOOL(True)
    if not _SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(value), 0):
        return True
    return bool(value.value)


# --------------------------------------------------------------------------- #
# Hotkeys / single instance
# --------------------------------------------------------------------------- #
def register_hotkey(hwnd: int, hotkey_id: int, modifiers: int, vk: int) -> bool:
    ok = bool(_RegisterHotKey(hwnd, hotkey_id, modifiers, vk))
    if not ok:
        log.warning("RegisterHotKey(id=%s) failed (error %s)", hotkey_id, ctypes.get_last_error())
    return ok


def unregister_hotkey(hwnd: int, hotkey_id: int) -> None:
    _UnregisterHotKey(hwnd, hotkey_id)


def acquire_single_instance(name: str) -> Optional[int]:
    """Named mutex. Returns the handle (keep it alive!) or None if already running."""
    handle = _CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _CloseHandle(handle)
        return None
    return handle


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #
def trim_working_set() -> None:
    """Hand pages that are no longer touched back to Windows.

    After a big window closes (settings, full-screen overlay) the memory is free
    inside the process but Windows still counts it in the working set, which is what
    Task Manager shows. (SIZE_T)-1, (SIZE_T)-1 asks Windows to trim it now. Pages that
    are needed again are simply faulted back in; nothing is lost.
    """
    max_size = ctypes.c_size_t(-1).value
    if not _SetProcessWorkingSetSize(_GetCurrentProcess(), max_size, max_size):
        log.debug("SetProcessWorkingSetSize failed (error %s)", ctypes.get_last_error())


# --------------------------------------------------------------------------- #
# Calls: is the microphone or camera in use right now?
# --------------------------------------------------------------------------- #
_CAPABILITY_ROOT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"

# Apps whose microphone use means "a meeting" (chimes are muted then). Exact
# executable/package stems (without ".exe"), so short names like "arc" or "goto" do
# not match unrelated apps such as archive.exe. Not listed on purpose: Discord, game
# launchers, voice chat in games — there sounds should play.
MEETING_APPS = frozenset({
    "msteams", "ms-teams", "teams", "microsoftteams",      # new + classic Teams
    "zoom", "webex", "ciscocollabhost", "atmgr",             # Zoom, Webex
    "slack", "skype", "g2mcomm", "gotomeeting", "goto",     # Slack huddles, Skype, GoTo
    "lync", "whereby", "jitsi", "telegram",
    # Browsers: Google Meet / Teams / Zoom on the web look like the browser itself.
    "chrome", "msedge", "firefox", "zen", "brave", "opera", "vivaldi", "arc",
})
# Safe prefixes for versioned / suffixed meeting binaries and packaged names.
_MEETING_PREFIXES = (
    "msteams", "ms-teams", "microsoftteams", "gotomeeting", "g2mcomm",
    "ciscocollabhost", "zoom", "webex", "skype", "telegram",
)


def is_meeting_app(name: str) -> bool:
    n = name.lower().rsplit("\\", 1)[-1]
    stem = n[:-4] if n.endswith(".exe") else n
    return stem in MEETING_APPS or stem.startswith(_MEETING_PREFIXES)


def _running_exe_names() -> Optional[set[str]]:
    """Lowercase basenames of currently running processes, or None if snapshot failed."""
    snap = _CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return None
    names: set[str] = set()
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if _Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                names.add(entry.szExeFile.lower())
                if not _Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        _CloseHandle(snap)
    return names


_logged_stale: set[tuple[str, str]] = set()


def _in_use(key) -> bool:
    try:
        start, _ = winreg.QueryValueEx(key, "LastUsedTimeStart")
        stop, _ = winreg.QueryValueEx(key, "LastUsedTimeStop")
    except OSError:
        return False
    return bool(start) and not stop


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_OpenProcess = _proto(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_QueryFullProcessImageNameW = _proto(
    kernel32.QueryFullProcessImageNameW, wintypes.BOOL,
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)


def _exe_name_for_pid(pid: int) -> str:
    if not pid:
        return ""
    h = _OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        sz = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if _QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value.rsplit("\\", 1)[-1]
    finally:
        _CloseHandle(h)
    return ""


class _COMGUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_COMGUID":
        import uuid

        u = uuid.UUID(s)
        g = cls()
        g.Data1 = u.time_low
        g.Data2 = u.time_mid
        g.Data3 = u.time_hi_version
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g


_CLSID_MMDeviceEnumerator = _COMGUID.from_str("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDeviceEnumerator = _COMGUID.from_str("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAudioSessionManager2 = _COMGUID.from_str("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_IAudioSessionControl2 = _COMGUID.from_str("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
_AUDIO_SESSION_STATE_ACTIVE = 1
_E_CAPTURE = 1
_DEVICE_STATE_ACTIVE = 1
_CLSCTX_ALL = 23


def _com_vcall(ptr: int, idx: int, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])
    return fn(ptr, *args)


def _com_release(ptr: int) -> None:
    if ptr:
        _com_vcall(ptr, 2, ctypes.c_ulong, ())


def active_microphone_apps() -> list[str]:
    """Exe basenames of apps with an ACTIVE audio capture stream via Core Audio.

    Official Windows API (IMMDeviceEnumerator → eCapture → IAudioSessionManager2).
    Works across Windows 10 and Windows 11 26H2 (where CapabilityAccessManager
    registry timestamps may stop updating once migrated to a database), handles
    both packaged and classic apps identically, and never leaves stale entries
    from crashed processes.
    """
    try:
        ole32 = ctypes.OleDLL("ole32")
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_COMGUID), ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(_COMGUID), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        # Safe if Qt already initialized STA (returns S_FALSE / RPC_E_CHANGED_MODE).
        ole32.CoInitializeEx(None, 0x2)
    except (OSError, AttributeError):
        return []

    found: list[str] = []
    enum = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDeviceEnumerator), None, _CLSCTX_ALL,
            ctypes.byref(_IID_IMMDeviceEnumerator), ctypes.byref(enum),
        )
        if hr != 0 or not enum.value:
            return found
        coll = ctypes.c_void_p()
        hr = _com_vcall(
            enum.value, 3, ctypes.c_long,
            (ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)),
            _E_CAPTURE, _DEVICE_STATE_ACTIVE, ctypes.byref(coll),
        )
        if hr != 0 or not coll.value:
            return found
        try:
            count = ctypes.c_uint(0)
            _com_vcall(coll.value, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint),), ctypes.byref(count))
            for i in range(count.value):
                dev = ctypes.c_void_p()
                if _com_vcall(
                    coll.value, 4, ctypes.c_long,
                    (ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(dev),
                ) != 0 or not dev.value:
                    continue
                try:
                    mgr = ctypes.c_void_p()
                    if _com_vcall(
                        dev.value, 3, ctypes.c_long,
                        (ctypes.POINTER(_COMGUID), wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                        ctypes.byref(_IID_IAudioSessionManager2), _CLSCTX_ALL, None, ctypes.byref(mgr),
                    ) != 0 or not mgr.value:
                        continue
                    try:
                        s_enum = ctypes.c_void_p()
                        if _com_vcall(
                            mgr.value, 5, ctypes.c_long,
                            (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(s_enum),
                        ) != 0 or not s_enum.value:
                            continue
                        try:
                            sc = ctypes.c_int(0)
                            _com_vcall(s_enum.value, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(sc))
                            for j in range(sc.value):
                                ctrl = ctypes.c_void_p()
                                if _com_vcall(
                                    s_enum.value, 4, ctypes.c_long,
                                    (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), j, ctypes.byref(ctrl),
                                ) != 0 or not ctrl.value:
                                    continue
                                try:
                                    state = ctypes.c_int(-1)
                                    _com_vcall(
                                        ctrl.value, 3, ctypes.c_long,
                                        (ctypes.POINTER(ctypes.c_int),), ctypes.byref(state),
                                    )
                                    if state.value != _AUDIO_SESSION_STATE_ACTIVE:
                                        continue
                                    ctrl2 = ctypes.c_void_p()
                                    if _com_vcall(
                                        ctrl.value, 0, ctypes.c_long,
                                        (ctypes.POINTER(_COMGUID), ctypes.POINTER(ctypes.c_void_p)),
                                        ctypes.byref(_IID_IAudioSessionControl2), ctypes.byref(ctrl2),
                                    ) == 0 and ctrl2.value:
                                        try:
                                            pid = wintypes.DWORD(0)
                                            _com_vcall(
                                                ctrl2.value, 14, ctypes.c_long,
                                                (ctypes.POINTER(wintypes.DWORD),), ctypes.byref(pid),
                                            )
                                            exe = _exe_name_for_pid(pid.value)
                                            if exe:
                                                found.append(exe)
                                        finally:
                                            _com_release(ctrl2.value)
                                finally:
                                    _com_release(ctrl.value)
                        finally:
                            _com_release(s_enum.value)
                    finally:
                        _com_release(mgr.value)
                finally:
                    _com_release(dev.value)
        finally:
            _com_release(coll.value)
    except Exception:
        log.debug("Core Audio microphone enumeration failed", exc_info=True)
    finally:
        _com_release(enum.value)
    return found


def apps_using(capability: str) -> list[str]:
    """Apps that are using the microphone / webcam right now ("microphone" / "webcam").

    Reads the same registry data as the microphone icon in the taskbar: Windows
    writes a start time when an app opens the device and a stop time when it closes
    it. Nothing is recorded or listened to — only "is it open". Teams keeps the
    microphone open for the whole meeting (also while muted) and closes it after.

    For NonPackaged (.exe) entries, verify the process is still running so a crashed
    app that left LastUsedTimeStop=0 does not look permanently "in a call".
    """
    found: list[str] = []
    non_packaged: list[str] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{_CAPABILITY_ROOT}\\{capability}")
    except OSError:
        return found
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, name) as key:
                    if name == "NonPackaged":          # classic .exe apps: one subkey per path
                        j = 0
                        while True:
                            try:
                                sub = winreg.EnumKey(key, j)
                            except OSError:
                                break
                            j += 1
                            try:
                                with winreg.OpenKey(key, sub) as k2:
                                    if _in_use(k2):
                                        non_packaged.append(sub.split("#")[-1])
                            except OSError:
                                continue
                    elif _in_use(key):                 # Store / packaged apps (new Teams)
                        found.append(name.split("_")[0])
            except OSError:
                continue
    if non_packaged:
        running = _running_exe_names()
        if running is None:
            found.extend(non_packaged)
        else:
            for exe in non_packaged:
                if exe.lower() in running:
                    found.append(exe)
                elif (capability, exe.lower()) not in _logged_stale:
                    _logged_stale.add((capability, exe.lower()))
                    log.info("Ignoring stale %s entry (process not running): %s", capability, exe)
    return found
