"""Softglow Break — entry point.

Order of operations matters here:
  1. Retired helper switches from 0.9.0 (`--watchdog`, `--reset-colors`) exit at once,
     so an old installer/uninstaller calling them never starts a second app.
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

    # 1) Retired helper modes (grayscale crash recovery was removed in 0.9.1).
    if len(sys.argv) >= 2 and sys.argv[1] in ("--watchdog", "--reset-colors"):
        return 0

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
