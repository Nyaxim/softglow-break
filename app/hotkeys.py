"""Module D.2 — global hotkeys via RegisterHotKey (work inside cursor-locked games).

Registration is by virtual-key code (see keys.py), so shortcuts work on any
keyboard layout, including Cyrillic ones.
"""
from __future__ import annotations

import logging
from ctypes import wintypes
from typing import Callable

from PyQt6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QWidget

from . import win32
from .i18n import tr
from .keys import MOD_NOREPEAT, HotkeyError, parse_hotkey

log = logging.getLogger(__name__)


class _NativeFilter(QAbstractNativeEventFilter):
    """Catches WM_HOTKEY from Qt's dispatcher and from the window procedure
    (the latter keeps hotkeys working during native modal loops)."""

    def __init__(self, handler: Callable[[int, int], bool]) -> None:
        super().__init__()
        self._handler = handler

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            et = bytes(event_type.data()) if hasattr(event_type, "data") else bytes(event_type)
            if et in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == win32.WM_HOTKEY and self._handler(int(msg.hWnd or 0), int(msg.wParam)):
                    return True, 0
        except Exception:
            log.exception("Native event filter error")
        return False, 0


class HotkeyManager(QObject):
    activated = pyqtSignal(str)  # binding name

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # Hidden native window that receives WM_HOTKEY. Never shown.
        self._sink = QWidget()
        self._sink.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self._hwnd = int(self._sink.winId())
        self._filter = _NativeFilter(self._on_hotkey)
        QCoreApplication.instance().installNativeEventFilter(self._filter)
        self._ids: dict[int, str] = {}
        self._next_id = 1

    def register_all(self, bindings: dict[str, str]) -> list[str]:
        """(Re)register all bindings. Returns human-readable errors."""
        self.unregister_all()
        errors: list[str] = []
        for name, text in bindings.items():
            try:
                mods, vk = parse_hotkey(text)
            except HotkeyError as exc:
                errors.append(f"{text or '—'}: {exc}")
                continue
            hid = self._next_id
            self._next_id = self._next_id % 0xBFFF + 1
            if win32.register_hotkey(self._hwnd, hid, mods | MOD_NOREPEAT, vk):
                self._ids[hid] = name
                log.info("Hotkey %s → %s", text, name)
            else:
                errors.append(f"{text}: {tr('hk.err.busy')}")
        return errors

    def unregister_all(self) -> None:
        for hid in list(self._ids):
            win32.unregister_hotkey(self._hwnd, hid)
        self._ids.clear()

    def shutdown(self) -> None:
        self.unregister_all()
        app = QCoreApplication.instance()
        if app is not None:
            app.removeNativeEventFilter(self._filter)
        self._sink.hide()
        self._sink.deleteLater()

    def _on_hotkey(self, hwnd: int, hid: int) -> bool:
        name = self._ids.get(hid)
        if hwnd != self._hwnd or name is None:
            return False
        # Defer: never run app logic re-entrantly inside the native filter.
        QTimer.singleShot(0, lambda n=name: self.activated.emit(n))
        return True
