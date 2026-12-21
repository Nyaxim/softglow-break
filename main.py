"""Softglow Break — entry point.

Order of operations matters here:
  1. Qt-free helper modes (`--watchdog`, `--reset-colors`) are dispatched first.
  2. Per-Monitor DPI Awareness v2 is set BEFORE QApplication is created.
  3. Only then is the Qt application module imported and started.
"""
from __future__ import annotations

import os
import sys


def main() -> int:
    if sys.platform != "win32":
        print("Softglow Break supports Windows 10 (2004+) / Windows 11 only.")
        return 1

    # 1) Helper modes: no Qt, no DPI calls, no single-instance mutex.
    if len(sys.argv) >= 2 and sys.argv[1] == "--watchdog":
        from app.watchdog import run_watchdog

        return run_watchdog(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "--reset-colors":
        from app.cli import reset_colors

        return reset_colors(sys.argv[2:])

    # 2) DPI awareness must be set before any Qt GUI object exists.
    from app import win32

    win32.enable_per_monitor_dpi_v2()

    # Qt also tries to set PMv2 and logs a harmless "access denied" warning when
    # the process already has it. Silence only that category.
    os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.window.warning=false")

    # 3) Start the application.
    from app.controller import run_app

    return run_app()


if __name__ == "__main__":
    sys.exit(main())
