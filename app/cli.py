"""Command-line helpers (Qt-free). `SoftglowBreak.exe --reset-colors` undoes a stuck
grayscale screen from outside the running app and tells you the result in a message box."""
from __future__ import annotations

import ctypes
import json
import logging

from . import i18n
from .magnification import reset_fullscreen_color_effect
from .paths import CONFIG_PATH, GRAYSCALE_FLAG

MB_OK_INFO = 0x40
MB_OK_WARN = 0x30


def reset_colors(args: list[str] | None = None) -> int:
    opts = set(args or ())
    silent = "--silent" in opts
    if "--if-flagged" in opts and not GRAYSCALE_FLAG.exists():
        return 0

    lang = i18n.detect_language()
    try:
        saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("language")
        if saved in i18n.LANGUAGES:
            lang = saved
    except (OSError, ValueError, AttributeError):
        pass
    i18n.set_language(lang)

    logging.basicConfig(level=logging.INFO)
    ok = reset_fullscreen_color_effect(repeats=4, gap_s=0.15)
    if ok:
        try:
            GRAYSCALE_FLAG.unlink()
        except OSError:
            pass
    if not silent:
        try:
            ctypes.windll.user32.MessageBoxW(  # type: ignore[attr-defined]
                0,
                i18n.tr("cli.reset_ok" if ok else "cli.reset_fail"),
                i18n.tr("app.name"),
                MB_OK_INFO if ok else MB_OK_WARN,
            )
        except Exception:
            pass
    return 0 if ok else 1
