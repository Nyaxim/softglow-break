"""Dark theme shared by every Qt window of the app (same palette as the tray flyout).

* `apply_app_theme(qapp)` — once at startup: Fusion style + dark palette for the whole
  application. Dialogs created later (color picker, message boxes, the tray context
  menu) are dark automatically; no per-widget style objects are created.
* `settings_qss()` — stylesheet for the settings window. Fusion stops drawing the
  spin-box / combo arrows as soon as those widgets are restyled with QSS, so the
  arrows are small PNGs rendered once into the cache folder (PNG support is built
  into QtGui, no image-format plugin is needed).
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QStyleFactory

from .paths import CACHE_DIR

BG = "#1A1D22"        # window
CARD = "#1F2329"      # cards (= flyout background)
FIELD = "#252931"     # inputs / buttons
FIELD_HOVER = "#303540"
BORDER = "#3B404B"
BORDER_HOVER = "#535966"
BORDER_WARM = "#8A6D47"
TEXT = "#ECEEF1"
MUTED = "#9FA6B2"
DISABLED = "#5F6368"
ACCENT = "#FFB347"        # warm amber derived from the Softglow Break logo
ACCENT_HOVER = "#FFC46B"
ACCENT_TEXT = "#1E1406"

# Signature palette derived from the Softglow Break logo (orb + aurora arc).
AURORA_CORAL = "#E5616B"
AURORA_VIOLET = "#9B7BFF"
AURORA_BLUE = "#4C9AFF"
AURORA_TEAL = "#2EC4B6"

BG_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
    "stop:0 #22262E, stop:0.52 #1B1E24, stop:1 #15181D)"
)
CARD_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:0.4, y2:1, "
    "stop:0 #232830, stop:1 #1C2027)"
)
BTN_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
    "stop:0 #2F343E, stop:1 #252A32)"
)
BTN_HOVER_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:0, y2:1, "
    "stop:0 #383E4A, stop:1 #2C313B)"
)
PRIMARY_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:0.35, "
    "stop:0 #FFD08A, stop:0.52 #FFB347, stop:1 #EE8D68)"
)
PRIMARY_HOVER_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:0.35, "
    "stop:0 #FFE0AA, stop:0.52 #FFC46B, stop:1 #F59E7C)"
)
AURORA_GRAD_QSS = (
    "qlineargradient(x1:0, y1:0, x2:1, y2:0, "
    "stop:0 #FFB347, stop:0.34 #E5616B, stop:0.64 #9B7BFF, stop:0.84 #4C9AFF, stop:1 #2EC4B6)"
)

ARROW_VERSION = 2


def apply_app_theme(app: QApplication) -> None:
    style = QStyleFactory.create("Fusion")
    if style is not None:
        app.setStyle(style)
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG, QPalette.ColorRole.Base: FIELD,
        QPalette.ColorRole.AlternateBase: CARD, QPalette.ColorRole.Button: FIELD,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.BrightText: "#FFFFFF",
        QPalette.ColorRole.Highlight: ACCENT, QPalette.ColorRole.HighlightedText: ACCENT_TEXT,
        QPalette.ColorRole.ToolTipBase: FIELD, QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.PlaceholderText: "#6B7178", QPalette.ColorRole.Link: ACCENT,
        QPalette.ColorRole.Light: BORDER_HOVER, QPalette.ColorRole.Midlight: BORDER,
        QPalette.ColorRole.Mid: BORDER, QPalette.ColorRole.Dark: "#15181C",
        QPalette.ColorRole.Shadow: "#0E1013",
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(DISABLED))
    app.setPalette(pal)


def _arrow(path: Path, up: bool, color: str) -> None:
    # Drawn at 2x for crisp rendering on 125–200% scaling; shown at 10x6 logical px.
    pm = QPixmap(20, 12)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 2.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if up:
        p.drawPolyline([QPointF(3, 9), QPointF(10, 3), QPointF(17, 9)])
    else:
        p.drawPolyline([QPointF(3, 3), QPointF(10, 9), QPointF(17, 3)])
    p.end()
    pm.save(str(path), "PNG")


def _check_icon(path: Path, *, enabled: bool, hovered: bool = False) -> None:
    # Drawn at 2x (32x32) for crisp HiDPI rendering; shown at 16x16 logical px.
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    box = QRectF(1.0, 1.0, 30.0, 30.0)
    if enabled:
        grad = QLinearGradient(0.0, 0.0, 32.0, 12.0)
        if hovered:
            grad.setColorAt(0.0, QColor("#FFE0AA"))
            grad.setColorAt(0.55, QColor(ACCENT_HOVER))
            grad.setColorAt(1.0, QColor("#F59E7C"))
        else:
            grad.setColorAt(0.0, QColor("#FFD08A"))
            grad.setColorAt(0.55, QColor(ACCENT))
            grad.setColorAt(1.0, QColor("#EE8D68"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(box, 8.0, 8.0)
        tick = QPen(QColor(ACCENT_TEXT), 4.0)
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#3A3F47"))
        p.drawRoundedRect(box, 8.0, 8.0)
        tick = QPen(QColor("#787E88"), 4.0)
    tick.setCapStyle(Qt.PenCapStyle.RoundCap)
    tick.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(tick)
    p.drawPolyline([QPointF(8.5, 16.5), QPointF(14.0, 22.0), QPointF(24.0, 10.5)])
    p.end()
    pm.save(str(path), "PNG")


def _arrow_urls() -> dict[str, str]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    urls = {}
    for name, up, color in (("up", True, TEXT), ("down", False, TEXT),
                            ("up_off", True, DISABLED), ("down_off", False, DISABLED)):
        path = CACHE_DIR / f"arrow_{name}_v{ARROW_VERSION}.png"
        if not path.exists():
            _arrow(path, up, color)
        urls[name] = path.as_posix()
    for name, enabled, hovered in (("check_on", True, False), ("check_on_hover", True, True),
                                   ("check_off", False, False)):
        path = CACHE_DIR / f"{name}_v{ARROW_VERSION}.png"
        if not path.exists():
            _check_icon(path, enabled=enabled, hovered=hovered)
        urls[name] = path.as_posix()
    return urls


def settings_qss() -> str:
    a = _arrow_urls()
    return f"""
QDialog {{ background:{BG_GRAD_QSS}; }}
QWidget {{ color:{TEXT}; font-size:13px; }}
QLabel#hint {{ color:{MUTED}; font-size:12px; }}
QLabel#pageTitle {{ font-size:18px; font-weight:600; color:#F3F5F8; }}
QLabel#cardTitle {{ color:#B4BAC6; font-size:11px; font-weight:600; letter-spacing:0.6px; }}
QLabel#groupTitle {{ color:#D7DBE3; font-size:12px; font-weight:600; padding-top:4px; }}
QPushButton#groupHead {{ background:transparent; border:none; color:#D7DBE3; font-size:12px; font-weight:600; padding:4px 0px; text-align:left; }}
QPushButton#groupHead:hover {{ color:{ACCENT}; }}
QFrame#card {{ background:{CARD_GRAD_QSS}; border:1px solid {BORDER}; border-radius:10px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}

QListWidget#nav {{ background:transparent; border:none; outline:none; }}
QListWidget#nav::item {{ padding:9px 12px; border-radius:7px; margin:2px 0; color:{MUTED};
    border:1px solid transparent; }}
QListWidget#nav::item:hover {{ background:rgba(255, 255, 255, 0.04); color:{TEXT}; }}
QListWidget#nav::item:selected {{
    background:qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(255, 179, 71, 0.20), stop:0.65 rgba(229, 97, 107, 0.10), stop:1 rgba(155, 123, 255, 0.08));
    border:1px solid rgba(255, 179, 71, 0.36);
    color:#F5F6F8;
}}

QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QTimeEdit {{
    background:{FIELD}; border:1px solid {BORDER}; border-radius:6px; padding:5px 8px;
    min-height:20px; selection-background-color:{ACCENT}; selection-color:{ACCENT_TEXT};
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTimeEdit:hover {{ border-color:{BORDER_HOVER}; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {{ border-color:{ACCENT}; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QCheckBox:disabled {{ color:{DISABLED}; }}

QComboBox {{ padding-right:28px; }}
QComboBox::drop-down {{ subcontrol-origin:border; subcontrol-position:center right; width:26px; border:none; }}
QComboBox::down-arrow {{ image:url("{a['down']}"); width:10px; height:6px; }}
QComboBox::down-arrow:disabled {{ image:url("{a['down_off']}"); }}
QComboBox QAbstractItemView {{ background:#22262E; border:1px solid {BORDER}; padding:4px;
    selection-background-color:rgba(255, 179, 71, 0.24); selection-color:#F5F6F8; outline:none; }}

QSpinBox, QDoubleSpinBox {{ padding-right:30px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin:border; subcontrol-position:top right; width:24px;
    border-left:1px solid {BORDER}; border-top-right-radius:6px; background:transparent; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin:border; subcontrol-position:bottom right; width:24px;
    border-left:1px solid {BORDER}; border-top:1px solid {BORDER};
    border-bottom-right-radius:6px; background:transparent; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background:{FIELD_HOVER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url("{a['up']}"); width:10px; height:6px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image:url("{a['down']}"); width:10px; height:6px; }}
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off,
QDoubleSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:off {{ image:url("{a['up_off']}"); }}
QSpinBox::down-arrow:disabled, QSpinBox::down-arrow:off,
QDoubleSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:off {{ image:url("{a['down_off']}"); }}

QPushButton {{ background:{BTN_GRAD_QSS}; border:1px solid {BORDER}; border-radius:7px; padding:6px 14px; }}
QPushButton:hover {{ background:{BTN_HOVER_GRAD_QSS}; border-color:{BORDER_WARM}; }}
QPushButton:pressed {{ background:#22262D; border-color:{ACCENT}; }}
QPushButton:default {{ border-color:{BORDER}; }}
QPushButton#primary {{ background:{PRIMARY_GRAD_QSS}; color:{ACCENT_TEXT}; border:none; font-weight:600; }}
QPushButton#primary:hover {{ background:{PRIMARY_HOVER_GRAD_QSS}; }}
QPushButton#primary:pressed {{ background:{ACCENT}; }}
QPushButton#flat {{ background:transparent; border:none; color:{MUTED}; padding:6px 0px; }}
QPushButton#flat:hover {{ color:{ACCENT}; }}
QPushButton#playBtn {{ padding:0px; min-width:28px; max-width:28px; min-height:26px; max-height:26px; }}
QPushButton#playBtn:disabled {{ background:{CARD}; border-color:{BORDER}; }}
QPushButton#section {{ background:transparent; border:none; color:{MUTED}; padding:4px 2px;
    font-weight:600; text-align:left; }}
QPushButton#section:hover, QPushButton#section:checked {{ color:{TEXT}; }}

QCheckBox {{ spacing:8px; }}
QCheckBox::indicator {{ width:16px; height:16px; border-radius:4px; }}
QCheckBox::indicator:unchecked {{ background:#23272F; border:1px solid {BORDER_HOVER}; }}
QCheckBox::indicator:unchecked:hover {{ border-color:{BORDER_WARM}; }}
QCheckBox::indicator:unchecked:disabled {{ background:#1F2329; border:1px solid #303540; }}
QCheckBox::indicator:checked {{ image:url("{a['check_on']}"); border:none; }}
QCheckBox::indicator:checked:hover {{ image:url("{a['check_on_hover']}"); border:none; }}
QCheckBox::indicator:checked:disabled {{ image:url("{a['check_off']}"); border:none; }}
QScrollBar:vertical {{ background:transparent; width:8px; margin:2px 0; }}
QScrollBar::handle:vertical {{ background:#393F4A; border-radius:4px; min-height:28px; }}
QScrollBar::handle:vertical:hover {{ background:#585E6B; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:none; height:0px; }}
QScrollBar:horizontal {{ background:transparent; height:8px; margin:0 2px; }}
QScrollBar::handle:horizontal {{ background:#393F4A; border-radius:4px; min-width:28px; }}
QScrollBar::handle:horizontal:hover {{ background:#585E6B; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background:none; width:0px; }}
QSlider:horizontal {{ min-height:24px; }}
QSlider::groove:horizontal {{ height:4px; background:#2A2F38; border-radius:2px; }}
QSlider::sub-page:horizontal {{ background:{AURORA_GRAD_QSS}; border-radius:2px; }}
QSlider::handle:horizontal {{ background:#FFF4DE; border:1px solid {ACCENT}; width:14px; height:14px; margin:-6px 0; border-radius:7px; }}
QSlider::handle:horizontal:hover {{ background:#FFFFFF; border-color:{ACCENT_HOVER}; }}
QToolTip {{ background:#22262E; color:{TEXT}; border:1px solid {BORDER_WARM}; }}

/* Color picker (QColorDialog) */
QColorDialog QLabel {{ color:{MUTED}; }}
QColorDialog QLineEdit {{ padding:4px 6px; }}
QColorDialog QSpinBox {{ padding:4px 28px 4px 6px; }}
"""
