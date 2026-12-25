"""Softglow Break — non-intrusive break reminder for Windows.

NOTE: this package __init__ must stay free of Qt imports: `win32` is imported before
QApplication exists, and `config`, `keys`, `i18n` and `paths` stay Qt-free as well.
"""

__version__ = "0.9.2"
