"""Small vector icons drawn with QPainter, shared by the on-screen HUD and the tray UI,
so the same action always looks the same everywhere (no image files to ship)."""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def draw_skip(p: QPainter, rect: QRectF, color: QColor) -> None:
    """"Skip" (next-track style): a right-pointing triangle and a vertical bar."""
    s = min(rect.width(), rect.height())
    cx, cy = rect.center().x(), rect.center().y()
    h = s * 0.62                     # triangle height
    w = h * 0.78                     # triangle width
    bar_w = max(1.5, s * 0.13)
    gap = s * 0.06
    total = w + gap + bar_w
    x0 = cx - total / 2
    path = QPainterPath()
    path.moveTo(QPointF(x0, cy - h / 2))
    path.lineTo(QPointF(x0 + w, cy))
    path.lineTo(QPointF(x0, cy + h / 2))
    path.closeSubpath()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)
    p.drawRoundedRect(QRectF(x0 + w + gap, cy - h / 2, bar_w, h), bar_w / 3, bar_w / 3)
    p.restore()


def draw_start(p: QPainter, rect: QRectF, color: QColor) -> None:
    """"Start" (play): a right-pointing triangle, same size as the skip triangle."""
    s = min(rect.width(), rect.height())
    cx, cy = rect.center().x(), rect.center().y()
    h = s * 0.62
    w = h * 0.86
    x0 = cx - w / 2 + s * 0.04          # optical centering of a triangle
    path = QPainterPath()
    path.moveTo(QPointF(x0, cy - h / 2))
    path.lineTo(QPointF(x0 + w, cy))
    path.lineTo(QPointF(x0, cy + h / 2))
    path.closeSubpath()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)
    p.restore()


def draw_speaker(p: QPainter, rect: QRectF, color: QColor, on: bool) -> None:
    """Speaker with sound waves (on) or with a cross (muted)."""
    s = min(rect.width(), rect.height())
    x0 = rect.center().x() - s / 2
    y0 = rect.center().y() - s / 2
    body = QPainterPath()
    body.moveTo(QPointF(x0 + s * 0.12, y0 + s * 0.38))
    body.lineTo(QPointF(x0 + s * 0.30, y0 + s * 0.38))
    body.lineTo(QPointF(x0 + s * 0.52, y0 + s * 0.18))
    body.lineTo(QPointF(x0 + s * 0.52, y0 + s * 0.82))
    body.lineTo(QPointF(x0 + s * 0.30, y0 + s * 0.62))
    body.lineTo(QPointF(x0 + s * 0.12, y0 + s * 0.62))
    body.closeSubpath()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(body)
    pen = QPen(color, max(1.4, s * 0.08))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if on:
        for r in (0.16, 0.30):
            box = QRectF(x0 + s * 0.52 - s * r, y0 + s * 0.5 - s * r, 2 * s * r, 2 * s * r)
            p.drawArc(box, -50 * 16, 100 * 16)
    else:
        a, b = x0 + s * 0.64, x0 + s * 0.90
        p.drawLine(QPointF(a, y0 + s * 0.37), QPointF(b, y0 + s * 0.63))
        p.drawLine(QPointF(a, y0 + s * 0.63), QPointF(b, y0 + s * 0.37))
    p.restore()


def speaker_icon(on: bool, color: str = "#E8EAED", size: int = 32) -> QIcon:
    return _icon(lambda p, r, c: draw_speaker(p, r, c, on), color, size)


def _icon(draw, color: str, size: int) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw(p, QRectF(0, 0, size, size), QColor(color))
    p.end()
    return QIcon(pm)


def start_icon(color: str = "#E8EAED", size: int = 32) -> QIcon:
    return _icon(draw_start, color, size)


def skip_icon(color: str = "#E8EAED", size: int = 32) -> QIcon:
    """QIcon version for buttons and menus (Qt derives the disabled look itself)."""
    return _icon(draw_skip, color, size)
