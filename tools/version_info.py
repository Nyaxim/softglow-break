"""Single source of truth for the version number (app/__init__.py).

Run by build.bat. It
  * writes assets/version_info.txt — Windows version resource for the .exe
    (shown in the file's Properties → Details and used by Windows for the app);
  * prints the version (e.g. 1.6.0), which build.bat passes to Inno Setup, so the
    installer, the uninstall entry and the app can never disagree.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_version() -> str:
    text = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"(\d+(?:\.\d+){0,3})"', text)
    if not m:
        raise SystemExit("version_info: __version__ not found")
    return m.group(1)


TEMPLATE = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Softglow Break'),
      StringStruct('FileDescription', 'Softglow Break'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'SoftglowBreak'),
      StringStruct('OriginalFilename', 'SoftglowBreak.exe'),
      StringStruct('ProductName', 'Softglow Break'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> int:
    ver = read_version()
    parts = [int(x) for x in ver.split(".")] + [0, 0, 0]
    out = ROOT / "assets" / "version_info.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(TEMPLATE.format(tup=tuple(parts[:4]), ver=ver), encoding="utf-8")
    print(ver)
    return 0


if __name__ == "__main__":
    sys.exit(main())
