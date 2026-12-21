"""Render the Softglow Break app icon into assets/app.ico and assets/logo.png.

Creates a proper multi-size PNG-in-ICO file (16, 24, 32, 48, 64, 128, 256 px) with
full alpha transparency outside the rounded squircle, plus a 512x512 logo PNG.

Design: "Aurora Arc + Soft Beam" — a dark rounded squircle with a glowing warm-to-cool
open arc, a wide soft light beam radiating upper-right, and a bright warm central orb.

Run by build.bat; failure is non-fatal (the build then simply has no custom icon).
"""
from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
MASTER_SIZE = 512


def _make_conical_arc_brush():
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QColor, QConicalGradient

    grad = QConicalGradient(QPointF(256.0, 256.0), 0.0)
    # QConicalGradient angles run CCW from 3 o'clock (0.0 -> 1.0 = 0° -> 360°).
    # Gap sits upper-right around 45° (t ≈ 0.125), so arc spans 95° -> 355° CCW.
    stops = (
        (0.00, "#2EC4B6"),  # 3 o'clock cap (teal)
        (0.125, "#FFB347"),  # inside hidden gap
        (0.26, "#FFB347"),  # top cap near beam (warm amber)
        (0.45, "#E5616B"),  # left (soft coral)
        (0.68, "#9B7BFF"),  # bottom-left (lavender)
        (0.84, "#4C9AFF"),  # bottom-right (cool blue)
        (0.99, "#2EC4B6"),  # right cap near beam (teal)
        (1.00, "#2EC4B6"),
    )
    for pos, hex_color in stops:
        grad.setColorAt(pos, QColor(hex_color))
    return grad


def _render_soft_beam(size: int = MASTER_SIZE):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QColor, QConicalGradient, QImage, QPainter, QRadialGradient

    beam = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    beam.fill(Qt.GlobalColor.transparent)

    p = QPainter(beam)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Radial warm light falloff from the center orb toward the upper-right corner.
    rad = QRadialGradient(QPointF(256.0, 256.0), 258.0)
    rad.setColorAt(0.00, QColor(255, 242, 200, 245))
    rad.setColorAt(0.22, QColor(255, 218, 142, 205))
    rad.setColorAt(0.48, QColor(255, 192, 106, 128))
    rad.setColorAt(0.76, QColor(255, 174, 84, 48))
    rad.setColorAt(1.00, QColor(255, 168, 76, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(rad)
    p.drawRect(0, 0, size, size)

    # Smooth bell-shaped angular mask pointing upper-right (45° = 0.125 turns).
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    ang = QConicalGradient(QPointF(256.0, 256.0), 0.0)
    center_deg = 45.0
    half_deg = 46.0  # wide, gentle fan filling the open arc gap
    ang.setColorAt(0.0, QColor(0, 0, 0, 0))
    ang.setColorAt(1.0, QColor(0, 0, 0, 0))
    steps = 32
    for i in range(steps + 1):
        u = -1.0 + 2.0 * (i / steps)  # -1 .. +1
        deg = center_deg + u * half_deg
        # Smooth cosine^1.8 falloff for soft, natural beam edges.
        a = int(round(255 * (max(0.0, math.cos(u * math.pi * 0.5)) ** 1.8)))
        ang.setColorAt((deg % 360.0) / 360.0, QColor(0, 0, 0, a))
    p.setBrush(ang)
    p.drawRect(0, 0, size, size)
    p.end()
    return beam


def render_logo_image(size: int = MASTER_SIZE):
    from PyQt6.QtCore import QPointF, QRectF, Qt
    from PyQt6.QtGui import (
        QColor,
        QImage,
        QLinearGradient,
        QPainter,
        QPainterPath,
        QPen,
        QRadialGradient,
    )

    img = QImage(MASTER_SIZE, MASTER_SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    # Outer squircle (generous Windows 11 footprint, transparent corners).
    sq_rect = QRectF(18.0, 18.0, 476.0, 476.0)
    sq_path = QPainterPath()
    sq_path.addRoundedRect(sq_rect, 112.0, 112.0)

    # Dark glass base fill.
    bg = QLinearGradient(18.0, 18.0, 494.0, 494.0)
    bg.setColorAt(0.0, QColor("#262B33"))
    bg.setColorAt(0.55, QColor("#1D2127"))
    bg.setColorAt(1.0, QColor("#15181D"))
    p.fillPath(sq_path, bg)

    # Clip all inner glow effects cleanly to the squircle.
    p.save()
    p.setClipPath(sq_path)

    # Subtle ambient color washes inside the dark glass so the arc feels luminous.
    for cx, cy, radius, color in (
        (160.0, 165.0, 210.0, QColor(255, 160, 82, 28)),
        (150.0, 355.0, 210.0, QColor(155, 123, 255, 28)),
        (365.0, 340.0, 200.0, QColor(46, 196, 182, 26)),
    ):
        wash = QRadialGradient(QPointF(cx, cy), radius)
        wash.setColorAt(0.0, color)
        wash.setColorAt(1.0, QColor(color.red(), color.green(), color.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(wash)
        p.drawEllipse(QPointF(cx, cy), radius, radius)

    # Soft wide light beam pointing upper-right (drawn behind the central orb).
    p.drawImage(0, 0, _render_soft_beam(MASTER_SIZE))

    # Aurora arc: open gap centered at 45° upper-right (~100° wide).
    arc_radius = 152.0
    arc_rect = QRectF(256.0 - arc_radius, 256.0 - arc_radius, arc_radius * 2.0, arc_radius * 2.0)
    start_16 = int(round(95.0 * 16.0))
    span_16 = int(round(260.0 * 16.0))
    arc_grad = _make_conical_arc_brush()

    # Smooth Gaussian-style multi-pass glow halo behind the main stroke (no banding).
    halo_steps = 24
    for i in range(halo_steps):
        t = i / (halo_steps - 1)  # 0 (outermost) -> 1 (innermost)
        width = 104.0 - t * 68.0
        # Gentle exponential rise toward the arc core; tiny per-step alpha stays silky smooth.
        opacity = 0.008 + 0.055 * (t ** 2.6)
        p.save()
        p.setOpacity(opacity)
        glow_pen = QPen(arc_grad, width)
        glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(glow_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc_rect, start_16, span_16)
        p.restore()

    # Crisp main aurora arc stroke.
    main_pen = QPen(arc_grad, 32.0)
    main_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(main_pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(arc_rect, start_16, span_16)

    # Velvety translucent inner light core (subtle lift without a hard stripe).
    for width, opacity in ((22.0, 0.07), (14.0, 0.08)):
        p.save()
        p.setOpacity(opacity)
        sheen_pen = QPen(QColor("#FFFFFF"), width)
        sheen_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(sheen_pen)
        p.drawArc(arc_rect, start_16, span_16)
        p.restore()

    # Large bright warm central orb (inspired by the dots variant).
    orb_halo = QRadialGradient(QPointF(256.0, 256.0), 118.0)
    orb_halo.setColorAt(0.00, QColor(255, 224, 152, 175))
    orb_halo.setColorAt(0.42, QColor(255, 190, 96, 86))
    orb_halo.setColorAt(0.75, QColor(255, 168, 72, 24))
    orb_halo.setColorAt(1.00, QColor(255, 160, 64, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(orb_halo)
    p.drawEllipse(QPointF(256.0, 256.0), 118.0, 118.0)

    orb_r = 56.0
    orb_grad = QRadialGradient(QPointF(248.0, 244.0), orb_r * 1.15)
    orb_grad.setColorAt(0.00, QColor("#FFFDF2"))
    orb_grad.setColorAt(0.38, QColor("#FFECBA"))
    orb_grad.setColorAt(0.72, QColor("#FFD082"))
    orb_grad.setColorAt(1.00, QColor("#FFB354"))
    p.setBrush(orb_grad)
    p.drawEllipse(QPointF(256.0, 256.0), orb_r, orb_r)

    p.restore()

    # Subtle glass rim border around the squircle for contrast on both dark & light themes.
    rim = QLinearGradient(18.0, 18.0, 494.0, 494.0)
    rim.setColorAt(0.0, QColor(255, 255, 255, 62))
    rim.setColorAt(0.5, QColor(255, 255, 255, 22))
    rim.setColorAt(1.0, QColor(255, 255, 255, 36))
    p.setPen(QPen(rim, 3.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(sq_rect.adjusted(1.5, 1.5, -1.5, -1.5), 110.5, 110.5)

    p.end()

    if size != MASTER_SIZE:
        return img.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
    return img


def _encode_png(image) -> bytes:
    from PyQt6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buf, "PNG"):
        raise RuntimeError("Qt could not encode PNG image")
    data = bytes(buf.data())
    buf.close()
    return data


def _write_ico(path: Path, master_img, sizes: tuple[int, ...] = ICO_SIZES) -> None:
    """Write a standard multi-size PNG-in-ICO file (supported since Windows Vista)."""
    from PyQt6.QtCore import Qt

    blobs: list[tuple[int, bytes]] = []
    for sz in sizes:
        scaled = master_img.scaled(
            sz, sz, Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        blobs.append((sz, _encode_png(scaled)))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    entries = bytearray()
    offset = 6 + 16 * len(blobs)
    for sz, png in blobs:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(png), offset)
        offset += len(png)

    with path.open("wb") as f:
        f.write(header)
        f.write(entries)
        for _, png in blobs:
            f.write(png)


def main() -> int:
    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication(sys.argv)  # noqa: F841 — initializes Qt GUI
        out_dir = ROOT / "assets"
        out_dir.mkdir(exist_ok=True)
        ico_path = out_dir / "app.ico"
        logo_path = out_dir / "logo.png"

        master = render_logo_image(MASTER_SIZE)
        if not master.save(str(logo_path), "PNG"):
            print("make_icon: could not write assets/logo.png")
            return 0
        _write_ico(ico_path, master, ICO_SIZES)
        print(f"make_icon: wrote {ico_path} ({len(ICO_SIZES)} sizes) and {logo_path}")
    except Exception as exc:  # never break the build over an icon
        print(f"make_icon: skipped ({exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
