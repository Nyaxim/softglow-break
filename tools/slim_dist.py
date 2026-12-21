"""Remove Qt files the app never loads from dist/SoftglowBreak (run by build.bat).

The app only uses QtCore/QtGui/QtWidgets with the raster (GDI) backing store, the
"windows" platform plugin, Fusion style and PNG (built into QtGui). Everything below
is either an alternative backend or a feature the app does not use. The list is
conservative: if something here turns out to be needed, the symptom is a startup
error mentioning the file, and the fix is to delete its pattern from this list.
"""
from __future__ import annotations

import fnmatch
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "SoftglowBreak"

# File names anywhere under the Qt directory.
REMOVE_FILES = (
    "opengl32sw.dll",          # software OpenGL fallback (~20 MB); no OpenGL used
    "d3dcompiler_*.dll",       # shader compiler for Qt Quick / RHI; not used
    "Qt6Pdf*.dll", "Qt6Quick*.dll", "Qt6Qml*.dll", "Qt6Network*.dll",
    "Qt6Multimedia*.dll", "Qt6OpenGL*.dll", "Qt6Svg*.dll", "Qt6VirtualKeyboard*.dll",
    "av*.dll", "sw*.dll",      # FFmpeg (QtMultimedia backend) if it was pulled in
)
# Plugin folders that are not needed at all.
REMOVE_PLUGIN_DIRS = ("multimedia", "networkinformation", "tls", "generic", "iconengines",
                      "platforminputcontexts", "qmltooling", "position", "sqldrivers")
# Inside plugins/platforms keep only the real Windows backend.
KEEP_PLATFORMS = ("qwindows.dll",)
# Inside plugins/imageformats keep only ICO (tray/installer icon tooling); PNG is built in.
KEEP_IMAGEFORMATS = ("qico.dll",)
# Qt's own translations: keep only the languages the app offers.
KEEP_TRANSLATIONS = ("qtbase_uk.qm", "qtbase_en.qm")


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _remove(p: Path, removed: list[tuple[str, int]]) -> None:
    size = _size(p)
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)
    removed.append((str(p.relative_to(DIST)), size))


def main() -> int:
    if not DIST.is_dir():
        print(f"slim_dist: {DIST} not found — nothing to do")
        return 0
    qt_dirs = [d for d in DIST.rglob("Qt6") if d.is_dir()]
    if not qt_dirs:
        print("slim_dist: Qt6 folder not found — nothing to do")
        return 0
    removed: list[tuple[str, int]] = []
    before = _size(DIST)
    for qt in qt_dirs:
        for f in list(qt.rglob("*")):
            if f.is_file() and any(fnmatch.fnmatch(f.name, pat) for pat in REMOVE_FILES):
                _remove(f, removed)
        plugins = qt / "plugins"
        for name in REMOVE_PLUGIN_DIRS:
            if (plugins / name).exists():
                _remove(plugins / name, removed)
        for folder, keep in (("platforms", KEEP_PLATFORMS), ("imageformats", KEEP_IMAGEFORMATS)):
            d = plugins / folder
            if d.is_dir():
                for f in d.iterdir():
                    if f.name not in keep:
                        _remove(f, removed)
        tr_dir = qt / "translations"
        if tr_dir.is_dir():
            for f in tr_dir.iterdir():
                if f.name not in KEEP_TRANSLATIONS:
                    _remove(f, removed)
    after = _size(DIST)
    for name, size in sorted(removed, key=lambda x: -x[1])[:15]:
        print(f"  - {name} ({size / 1048576:.1f} MB)")
    print(f"slim_dist: removed {len(removed)} items, "
          f"{before / 1048576:.1f} MB -> {after / 1048576:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
