"""Module B + C — click-through, no-focus, capture-excluded overlays.

Layers (all share one fade in/out):
  * ambient   — Warm Dim: one window per screen. Edge Glow: four thin windows per
                screen (top/bottom/left/right). A window's backing store costs
                4 bytes per pixel (≈33 MB for one 4K screen), so the edge strips use
                roughly a third of the memory and upload far fewer pixels per frame.
  * bar       — thin bar on the matching top/bottom edge that shrinks as the
                break runs out (over the taskbar when on bottom)
  * countdown — one compact HUD in a corner: time left + skip shortcut. Resting the
                cursor on it opens two equal, stacked buttons under the time:
                [+N min] and, lowest, [skip icon + "Skip"]; it is click-through
                otherwise (see CountdownWindow).
  * warning   — before a break: short glowing "brackets" in the screen corners that
                run along the edges (WarningOverlay). When the break starts the arms
                extend along the edges and dissolve into the break effect. A second
                instance shows short breaks (own color, steady or blinking).

The ambient layer can be shown for the whole break ("steady"), as N slow blinks that
end lit for the rest of the break ("blink_stay"), once for a few seconds ("once"), or
as a continuous animation. After "once" the ambient windows are destroyed, so only the
small HUD stays above a game.
"""
from __future__ import annotations

import bisect
import logging
import math
import random
import time
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QCursor, QFont, QFontMetrics, QGuiApplication, QImage,
    QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient, QScreen,
)
from PyQt6.QtWidgets import QWidget

from . import win32
from .config import HUD_CORNERS, Config, base_color, base_corner, effect_option
from .i18n import format_elapsed_short, tr
from .glow import GlowCache, gradient_stops, render_strip
from .icons import draw_skip

log = logging.getLogger(__name__)

EDGE_BREATH_S = 6.0
# Repaint rates once fully faded in. Fullscreen layered windows are re-uploaded on
# every repaint (UpdateLayeredWindow), so edge animations run at 24 FPS and a
# static layer needs no repaint at all. Fades always run at ~60 FPS.
EDGE_FPS = 24
WARM_DIM_FPS = 12
WARM_DIM_BREATH_PERIOD_S = 6.0
WARM_DIM_BREATH_AMP = 0.03     # subtle ±3% opacity swing every few seconds
BAR_STATIC_FPS = 4
COUNTDOWN_MARGIN = 16          # logical px from the screen/work-area edge
COUNTDOWN_NUMBER_PX = 22
COUNTDOWN_HINT_PX = 11
SINCE_LINE_H = 16              # extra row above the time for "without a break"
CHEVRON_SPACE = 6              # extra px on the opening edge of the pill, for the chevron
COUNTDOWN_H = 56 + CHEVRON_SPACE   # logical px: chevron strip + number + hotkey hint
HUD_BTN_H = 28                 # height of each stacked button
HUD_BTN_GAP = 6
HUD_PAD = 8                    # inner padding of the opened pill
HUD_NUMBER_H = 28
# Opened pill: time, [+N min], [skip] stacked, same width → easy to hit.
HUD_OPEN_H = HUD_PAD + HUD_NUMBER_H + HUD_BTN_GAP + 2 * HUD_BTN_H + HUD_BTN_GAP + HUD_PAD
HOVER_POLL_MS = 100            # cursor polling while the HUD is idle
HOVER_POLL_ACTIVE_MS = 33      # …while the cursor is on it (smooth "charging" line)
HOVER_OPEN_S = 0.1             # cursor rest time to open the HUD (normal windows)
HOVER_OPEN_FULLSCREEN_S = 0.7  # …over a fullscreen app / game: deliberate, not accidental
HOVER_CLOSE_S = 0.35           # cursor away this long → close again
HOVER_PAD = 6                  # px of tolerance around the opened pill
HUD_OPEN_S = 0.15              # open animation
HUD_CLOSE_S = 0.12             # close animation
HUD_CLICKABLE_AT = 0.85        # clicks are accepted once the pill is this far open
CHEVRON_INSET = 5              # px from the pill edge to the chevron (inside CHEVRON_SPACE)
# Pre-break warning brackets
WARNING_ARM_SHARE = 0.16       # arm length = 16% of the shorter screen side
WARNING_MASK_STOPS = 32        # gradient stops used to shape the arms
TOPMOST_MS = 1000              # re-assert "always on top" this often while visible
LAYOUT_CHECK_MS = 500          # re-check for a fullscreen app (taskbar hidden) this often

# Ambient styles. One blink = smooth glow up and back down over BLINK_PERIOD_S,
# i.e. at most 0.67 flashes per second — far below the 3 flashes/s photosensitivity
# threshold, independent of the user's fade setting.
BLINK_PERIOD_S = 1.5
ONCE_HOLD_S = 4.0              # "once": fully visible this long (fade-in included)
AMBIENT_ANIM_FPS = 30          # repaint rate while a once/blink envelope is moving
EDGE_MIN_PX = 24               # minimum glow thickness (logical px)
EDGE_PARTS = ("top", "bottom", "left", "right")


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _with_alpha(color: QColor, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


# Envelope phases
ANIM, HOLD, DONE = "anim", "hold", "done"
# Continuous Edge Glow animation styles (animated inside AmbientWindow._paint_edge_glow).
CONTINUOUS_EDGE_STYLES = (
    "perimeter", "enso", "runner", "twins", "wave", "pendulum",
    "corners", "aurora", "prism", "heartbeat", "warmup",
    "speed_lines", "sparkles", "fireflies", "lanterns", "spinner",
    "hourglass", "sunset", "candle", "eye_path", "breathing", "tide", "ripple",
    "frost", "fire", "roots", "mist",
)
# Styles that shape the glow with a global alpha mask (see _build_spatial_mask).
MASK_EDGE_STYLES = (
    "perimeter", "enso", "runner", "twins", "wave", "pendulum", "corners", "spinner",
    "hourglass", "sunset", "eye_path", "tide", "ripple",
)
VIGNETTE_COLOR = "#000000"
BREATH_PHASE_S = 4.0           # box breathing: inhale, hold, exhale, hold — 4 s each
EYE_MOVE_S = 2.6               # eye dot: travel time between two corners
EYE_DWELL_S = 1.4              # …and rest time in each corner

# Deterministic specs generated once so the 4 edge strips always agree across seams
# with zero per-frame allocations.
def _make_speed_line_specs(count: int = 72) -> tuple[tuple[float, float, float, float, float], ...]:
    rng = random.Random(202612)
    out = []
    for i in range(count):
        # Distribute evenly along the full perimeter (0..1) so corners get equal coverage.
        u = (i + rng.uniform(-0.30, 0.30)) / count % 1.0
        len_frac = rng.uniform(0.56, 0.94)     # fraction of strip depth
        half_w = rng.uniform(1.6, 3.8)         # half-width at outer screen edge (logical px)
        speed = rng.uniform(0.45, 0.95)        # gentle breathing speed
        phase = rng.uniform(0.0, 2.0 * math.pi)
        out.append((u, len_frac, half_w, speed, phase))
    return tuple(out)


def _make_sparkle_specs(count: int = 44) -> tuple[tuple[float, float, float, float, float, bool, float], ...]:
    rng = random.Random(914273)
    out = []
    for i in range(count):
        u = (i + rng.uniform(-0.32, 0.32)) / count % 1.0  # position around perimeter
        depth_frac = rng.uniform(0.20, 0.78)              # inward position inside strip
        size_norm = rng.uniform(0.075, 0.165)             # relative to strip thickness
        period = rng.uniform(3.4, 6.2)                    # seconds per twinkle cycle
        phase = rng.uniform(0.0, 1.0)
        is_star = rng.random() < 0.62
        rot_dir = rng.uniform(-1.0, 1.0)
        out.append((u, depth_frac, size_norm, period, phase, is_star, rot_dir))
    return tuple(out)


_SPEED_LINE_SPECS = _make_speed_line_specs()
_SPARKLE_SPECS = _make_sparkle_specs()


def _blend_qcolor(c1: QColor, c2: QColor, k: float) -> QColor:
    k = max(0.0, min(1.0, k))
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * k),
        round(c1.green() + (c2.green() - c1.green()) * k),
        round(c1.blue() + (c2.blue() - c1.blue()) * k),
    )


def _timer_intro(t_since: float, target: float = 0.20, duration_s: float = 2.2) -> float:
    """Smooth 0 -> target ramp over the first `duration_s` seconds of a break,
    independent of break duration."""
    return target * _smoothstep(max(0.0, t_since) / duration_s)


def _timer_sway(prog: float, t: float, amp: float = 0.035, period_s: float = 3.8,
                t_since: Optional[float] = None) -> float:
    """Noticeable back-and-forth offset for countdown-driven effects so slow timers
    stay visibly alive. Fades smoothly in after the break starts and to 0 at prog=1."""
    p = max(0.0, min(1.0, prog))
    start_t = t if t_since is None else t_since
    start_env = _smoothstep(max(0.0, start_t) / 1.8)
    end_env = _smoothstep((1.0 - p) / 0.06)
    return amp * start_env * end_env * math.sin(2.0 * math.pi * t / period_s)


def ambient_envelope(style: str, t: float, fade_s: float, blink_count: int) -> tuple[float, str]:
    """Ambient visibility 0..1 at `t` seconds after the break started, and the phase:
    ANIM (still animating), HOLD (settled, fully visible) or DONE (gone for good)."""
    if style in CONTINUOUS_EDGE_STYLES:
        return 1.0, ANIM
    blink = math.sin(math.pi * t / BLINK_PERIOD_S) ** 2
    if style == "blink_stay":
        # The last blink stops at its peak and stays lit: sin² reaches 1 exactly at
        # (N - 0.5) periods, so there is no jump.
        if t >= (blink_count - 0.5) * BLINK_PERIOD_S:
            return 1.0, HOLD
        return blink, ANIM
    if style == "once":
        fade_s = max(0.2, fade_s)
        if t < fade_s:
            return _smoothstep(t / fade_s), ANIM
        if t < ONCE_HOLD_S:
            return 1.0, ANIM
        k = (t - ONCE_HOLD_S) / fade_s
        if k >= 1.0:
            return 0.0, DONE
        return 1.0 - _smoothstep(k), ANIM
    return 1.0, HOLD  # steady


def edge_thickness(width: float, height: float, min_px: float, depth_pct: float) -> int:
    """Glow depth: `depth_pct` % of the shorter screen side, never thinner than min_px."""
    return max(int(round(min_px)), int(min(width, height) * depth_pct / 100.0))


def _ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def paint_edge_strip(p: QPainter, part: str, w: float, h: float, base: QColor, alpha: float) -> None:
    """Glow of one edge strip. Top/bottom strips span the full width and also paint the
    corner squares (where the side glow continues); left/right fill between them."""
    def grad(x1: float, y1: float, x2: float, y2: float) -> QBrush:
        g = QLinearGradient(x1, y1, x2, y2)
        for pos, a in gradient_stops(alpha):
            g.setColorAt(pos, _with_alpha(base, a))
        return QBrush(g)

    if part in ("top", "bottom"):
        t = h
        if part == "top":
            p.fillRect(QRectF(0, 0, w, t), grad(0, 0, 0, t))
        else:
            p.fillRect(QRectF(0, 0, w, t), grad(0, t, 0, 0))
        p.fillRect(QRectF(0, 0, t, t), grad(0, 0, t, 0))
        p.fillRect(QRectF(w - t, 0, t, t), grad(w, 0, w - t, 0))
    elif part == "left":
        p.fillRect(QRectF(0, 0, w, h), grad(0, 0, w, 0))
    elif part == "right":
        p.fillRect(QRectF(0, 0, w, h), grad(w, 0, 0, 0))


def strip_geometry(part: str, x: int, y: int, w: int, h: int, t: int) -> tuple[int, int, int, int]:
    """Rectangle (x, y, w, h) of one edge strip inside a screen rectangle."""
    return {
        "top": (x, y, w, t),
        "bottom": (x, y + h - t, w, t),
        "left": (x, y + t, t, max(1, h - 2 * t)),
        "right": (x + w - t, y + t, t, max(1, h - 2 * t)),
    }[part]


# --------------------------------------------------------------------------- #
# Artistic growth styles (frost, roots) and fire
# --------------------------------------------------------------------------- #
# Generated once per break in full-monitor logical coordinates, so the four edge
# strips agree across seams. Each segment has a normalized "birth" time 0..1; the
# windows draw newly born segments into a cached image (incremental, cheap).
ART_STYLES = ("frost", "roots")
FINALE_S = 1.8                 # "well done" ending after a break that ran to its end
ART_GROW_SHARE = 0.75          # growth finishes at 75% of the break (then it holds)
ART_START_SHARE = 0.20         # animates to 20% over the first ~2.2s of a break
_ART_CACHE: dict = {}
_ART_CACHE_MAX = 8


def art_growth(prog: float, t_since: float = 10.0) -> float:
    """Share of the structure that is visible at break progress `prog`."""
    intro = _timer_intro(t_since, ART_START_SHARE, 2.2)
    x = max(0.0, min(1.0, prog / ART_GROW_SHARE))
    return min(1.0, intro + (1.0 - ART_START_SHARE) * (x ** 0.9))


def _perimeter_point(u: float, sw: float, sh: float) -> tuple[float, float, float, float]:
    """Point on the screen border at perimeter fraction u (clockwise from the
    top-left corner) and the inward unit normal of that edge."""
    d = (u % 1.0) * 2.0 * (sw + sh)
    if d < sw:
        return d, 0.0, 0.0, 1.0
    if d < sw + sh:
        return sw, d - sw, -1.0, 0.0
    if d < 2.0 * sw + sh:
        return sw - (d - sw - sh), sh, 0.0, -1.0
    return 0.0, sh - (d - 2.0 * sw - sh), 1.0, 0.0


def _edge_distance(x: float, y: float, sw: float, sh: float) -> float:
    return min(x, y, sw - x, sh - y)


def _corner_closeness(x: float, y: float, sw: float, sh: float, reach: float) -> float:
    """1 in a screen corner, falling to 0 at `reach` px from the nearest corner."""
    d = min(math.hypot(x - cx, y - cy) for cx in (0.0, sw) for cy in (0.0, sh))
    return max(0.0, 1.0 - d / max(1.0, reach))


def _grow_frost(out: list, rng: random.Random, x: float, y: float, ang: float, length: float,
                width: float, t0: float, level: int, sw: float, sh: float, depth: float) -> None:
    """One ice needle with side needles at ±60° (hexagonal crystal habit)."""
    step = max(3.0, depth / 14.0)
    n = max(2, int(length / step))
    walked = 0.0
    for i in range(n):
        a = ang + rng.uniform(-0.07, 0.07)
        nx, ny = x + math.cos(a) * step, y + math.sin(a) * step
        if not (0.0 <= nx <= sw and 0.0 <= ny <= sh) or _edge_distance(nx, ny, sw, sh) > depth * 0.96:
            break
        k = i / n
        w = max(0.5, width * (1.0 - 0.65 * k))
        out.append((t0 + walked, x, y, nx, ny, w))
        walked += step
        x, y = nx, ny
        if level < 2 and i >= 1 and rng.random() < (0.55 if level == 0 else 0.35):
            side = rng.choice((-1.0, 1.0))
            sub_len = (length - walked) * rng.uniform(0.30, 0.55)
            if sub_len > step * 1.5:
                _grow_frost(out, rng, x, y, ang + side * (math.pi / 3.0 + rng.uniform(-0.12, 0.12)),
                            sub_len, w * 0.75, t0 + walked, level + 1, sw, sh, depth)
    # Small six-armed crystal at the tip of main needles.
    if level == 0 and rng.random() < 0.6:
        r = max(2.0, width * 2.6)
        for j in range(3):
            a = ang + j * math.pi / 3.0
            dx, dy = math.cos(a) * r, math.sin(a) * r
            out.append((t0 + walked, x - dx, y - dy, x + dx, y + dy, max(0.5, width * 0.45)))


def _frame_xy(edge: str, along: float, inward: float, sw: float, sh: float) -> tuple[float, float]:
    if edge == "top":
        return along, inward
    if edge == "bottom":
        return along, sh - inward
    if edge == "left":
        return inward, along
    return sw - inward, along


def _grow_frame_root(out: list, tips: list, rng: random.Random, edge: str, length: float,
                     sw: float, sh: float, depth: float, scale: float, *, forward: bool, t0: float) -> None:
    """One long root running along an edge, weaving in and out of the band next to it."""
    step = max(3.0, depth / 24.0)
    start, end = -0.05 * length, 1.05 * length
    n = int((end - start) / step)
    centre = depth * rng.uniform(0.14, 0.42)
    amp = depth * rng.uniform(0.14, 0.28)
    wave = depth * rng.uniform(2.2, 4.2)
    wave2 = wave * rng.uniform(0.33, 0.5)
    ph, ph2 = rng.uniform(0.0, 2.0 * math.pi), rng.uniform(0.0, 2.0 * math.pi)
    width = (rng.uniform(9.0, 12.5) if rng.random() < 0.4 else rng.uniform(5.0, 8.0)) * scale

    def inward_at(a: float) -> float:
        v = centre + amp * math.sin(2.0 * math.pi * a / wave + ph) + 0.35 * amp * math.sin(2.0 * math.pi * a / wave2 + ph2)
        return max(2.0, min(depth * 0.85, v))

    prev = None
    for i in range(n + 1):
        k = i / n
        a = start + (k if forward else 1.0 - k) * (end - start)
        x, y = _frame_xy(edge, a, inward_at(a), sw, sh)
        if prev is not None:
            # Thick along the middle of the edge, thinner where it runs past the corners.
            w = max(0.8, width * (0.45 + 0.55 * math.sin(math.pi * k) ** 0.6))
            out.append((t0 + i * step, prev[0], prev[1], x, y, w))
            # Richer organic branching: twigs leave the main root towards centre (and occasionally edge).
            if 0.05 < k < 0.95 and rng.random() < 0.048:
                _grow_twig(out, tips, rng, edge, a, inward_at(a), sw, sh, depth, w, t0 + i * step,
                           towards_centre=rng.random() < 0.82)
        prev = (x, y)


def _grow_twig(out: list, tips: list, rng: random.Random, edge: str, a: float, n0: float,
               sw: float, sh: float, depth: float, width: float, t0: float, *,
               towards_centre: bool, branch_level: int = 0) -> None:
    """A short, slightly bent branch leaving a frame root; its end can blossom."""
    sign = 1.0 if towards_centre else -1.0
    length = depth * rng.uniform(0.18, 0.44) * (1.0 if towards_centre else 0.45) * (0.62 if branch_level else 1.0)
    slant = rng.uniform(-0.95, 0.95)               # lean along the edge
    bend = rng.uniform(-0.045, 0.045)
    steps = max(3, int(length / max(2.5, depth / 30.0)))
    seg = length / steps
    along, inward = a, n0
    ang = slant
    px, py = _frame_xy(edge, along, inward, sw, sh)
    for i in range(steps):
        ang += bend + rng.gauss(0.0, 0.05)
        along += math.sin(ang) * seg
        inward = max(0.0, min(depth * 0.95, inward + sign * math.cos(ang) * seg))
        x, y = _frame_xy(edge, along, inward, sw, sh)
        w = max(0.6, width * (0.48 if branch_level == 0 else 0.36) * (1.0 - i / steps))
        out.append((t0 + i * seg, px, py, x, y, w))
        # Occasional delicate sub-branch for a fuller organic root silhouette.
        if branch_level == 0 and towards_centre and i == steps // 2 and rng.random() < 0.45:
            _grow_twig(out, tips, rng, edge, along, inward, sw, sh, depth, w * 1.6, t0 + i * seg,
                       towards_centre=True, branch_level=1)
        px, py = x, y
    if towards_centre and rng.random() < (0.72 if branch_level == 0 else 0.55):
        tips.append((t0 + length, px, py, rng.uniform(3.2, 5.5), rng.uniform(0.0, 0.35), rng.uniform(0.0, 72.0)))


def _art_build(style: str, sw: float, sh: float, depth: float, seed: int) -> tuple[list, list]:
    rng = random.Random(f"{style}:{seed}")
    out: list[tuple] = []
    tips: list[tuple] = []
    perim = 2.0 * (sw + sh)
    if style == "frost":
        # Like frost on a window: dense, long feathers in the corners, sparse short
        # needles along the middle of the edges. Corner feathers lean diagonally.
        reach = min(sw, sh) * 0.45
        spacing = max(17.0, depth * 0.28)
        count = max(8, int(perim / spacing))
        for i in range(count):
            u = (i + rng.uniform(-0.4, 0.4)) / count
            bx, by, nx, ny = _perimeter_point(u, sw, sh)
            c = _corner_closeness(bx, by, sw, sh, reach)
            if rng.random() > 0.25 + 0.75 * c:
                continue
            normal = math.atan2(ny, nx)
            diag = math.atan2(sh / 2.0 - by, sw / 2.0 - bx)      # towards the centre
            ang = normal + (math.atan2(math.sin(diag - normal), math.cos(diag - normal)) * 0.6 * c)
            ang += rng.uniform(-0.35, 0.35)
            length = depth * (0.28 + 0.70 * c) * rng.uniform(0.75, 1.05)
            _grow_frost(out, rng, bx, by, ang, length, rng.uniform(1.0, 1.6) * (0.8 + 0.4 * c),
                        rng.uniform(0.0, depth * 0.35), 0, sw, sh, depth)
    else:
        # A frame of roots woven along the edges (like a carved root frame): on each
        # edge several long roots run side by side, wandering in and out so they
        # cross one another again and again; short twigs branch off towards the
        # centre. Every root reaches a little past the corners, so the edges
        # interlock there too. Roots grow from one corner along their edge.
        scale = max(0.7, min(1.6, depth / 110.0))
        for edge, length in (("top", sw), ("bottom", sw), ("left", sh), ("right", sh)):
            for r in range(3):
                _grow_frame_root(out, tips, rng, edge, length, sw, sh, depth, scale,
                                 forward=(r % 2 == 0), t0=rng.uniform(0.0, 0.25) * length)
    top = max((seg[0] for seg in out), default=1.0) or 1.0
    out = sorted(((seg[0] / top,) + seg[1:] for seg in out), key=lambda seg: seg[0])
    tips = [(tip[0] / top,) + tip[1:] for tip in tips]
    return out, tips


def _art_cached(style: str, sw: float, sh: float, depth: float, seed: int) -> tuple[list, list]:
    key = (style, round(sw), round(sh), round(depth), seed)
    cached = _ART_CACHE.get(key)
    if cached is None:
        if len(_ART_CACHE) >= _ART_CACHE_MAX:
            _ART_CACHE.clear()
        cached = _ART_CACHE[key] = _art_build(style, sw, sh, depth, seed)
    return cached


def art_segments(style: str, sw: float, sh: float, depth: float, seed: int) -> list[tuple]:
    """[(birth 0..1, x1, y1, x2, y2, width)] sorted by birth, full-monitor logical px."""
    return _art_cached(style, sw, sh, depth, seed)[0]


def art_tips(style: str, sw: float, sh: float, depth: float, seed: int) -> list[tuple]:
    """Root tips that blossom in the finale: (birth, x, y, size, delay, rotation)."""
    return _art_cached(style, sw, sh, depth, seed)[1]


def art_colors(style: str, accent: QColor) -> tuple[QColor, QColor]:
    """(halo, core) colors of a growth style."""
    if style == "frost":
        return _blend_qcolor(accent, QColor("#CFEAFF"), 0.55), _blend_qcolor(accent, QColor("#F4FBFF"), 0.85)
    # Roots: soft warm bark shadow halo and a luminous wood core tinted by accent.
    return _blend_qcolor(accent, QColor("#241509"), 0.52), _blend_qcolor(accent, QColor("#FFF0D4"), 0.28)


# --------------------------------------------------------------------------- #
# Fire
# --------------------------------------------------------------------------- #
FIRE_GLOW = "#FF5A14"
FIRE_SIDE_REACH = 0.6          # flames climb the side edges up to 60% of the screen height


def _make_fire_specs() -> tuple[tuple, tuple, tuple]:
    rng = random.Random(4711)
    bottom = tuple(((i + rng.uniform(-0.3, 0.3)) / 70.0, rng.uniform(0.55, 1.0), rng.uniform(0.8, 1.6),
                    rng.uniform(0.0, 2.0 * math.pi)) for i in range(70))
    side = tuple(((i + rng.uniform(-0.3, 0.3)) / 16.0 * FIRE_SIDE_REACH, rng.uniform(0.5, 1.0),
                  rng.uniform(0.8, 1.6), rng.uniform(0.0, 2.0 * math.pi)) for i in range(16))
    embers = tuple((rng.random(), rng.uniform(0.25, 0.55), rng.random(), rng.uniform(1.0, 2.4),
                    rng.uniform(-1.0, 1.0)) for _ in range(46))
    return bottom, side, embers


_FIRE_BOTTOM, _FIRE_SIDE, _FIRE_EMBERS = _make_fire_specs()


FIRE_STOPS = ((0.0, "#FFB84D", 0.62), (0.3, "#FF8A2A", 0.55), (0.65, "#FF5A14", 0.30), (1.0, "#B4140A", 0.0))
FIRE_CORE_STOPS = ((0.0, "#FFE9B8", 0.45), (0.5, "#FFD27A", 0.30), (1.0, "#FFB347", 0.0))


def _make_firefly_specs() -> tuple:
    rng = random.Random(2026)
    # (perimeter_u, depth_frac, size_norm, drift_speed, pulse_period, phase, sway_amp)
    return tuple((
        rng.random(),
        rng.uniform(0.18, 0.82),
        rng.uniform(0.032, 0.062),
        rng.uniform(-0.012, 0.012),
        rng.uniform(3.6, 6.8),
        rng.random(),
        rng.uniform(0.4, 1.0),
    ) for _ in range(28))


def _make_lantern_specs() -> tuple:
    rng = random.Random(8842)
    # (side: 0=left, 1=right, 2=bottom, pos_u, depth_frac, radius_norm, speed, phase, drift_amp)
    specs = []
    for i in range(18):
        side = i % 3
        specs.append((
            side,
            rng.uniform(0.05, 0.95),
            rng.uniform(0.25, 0.78),
            rng.uniform(0.16, 0.30),
            rng.uniform(0.025, 0.055),
            rng.random(),
            rng.uniform(4.0, 11.0),
        ))
    return tuple(specs)


def _make_mist_specs() -> tuple:
    rng = random.Random(5109)
    # (side: 0=left, 1=right, depth_frac, len_frac, speed, phase, width_px)
    return tuple((
        i % 2,
        rng.uniform(0.12, 0.86),
        rng.uniform(0.10, 0.24),
        rng.uniform(0.06, 0.14),
        rng.random(),
        rng.uniform(1.0, 2.2),
    ) for i in range(34))


_FIREFLY_SPECS = _make_firefly_specs()
_LANTERN_SPECS = _make_lantern_specs()
_MIST_SPECS = _make_mist_specs()


# How much faster time runs during the finale (seconds gained ≈ value × k²):
# moving effects accelerate in their own direction instead of fighting a new motion.
FINALE_TIME_WARP = {
    "runner": 9.0, "spinner": 6.0, "pendulum": 4.0, "corners": 3.0,
    "aurora": 18.0, "sparkles": 2.0,
}
# Extra brightness at the height of each finale.
FINALE_SWELL = {"steady": 0.55, "once": 0.7, "blink_stay": 0.5, "heartbeat": 0.6, "breathing": 0.4,
                "warmup": 0.8, "aurora": 0.6, "prism": 0.45, "enso": 0.35, "tide": 0.25,
                "speed_lines": 0.25, "sparkles": 0.3, "fireflies": 0.3, "lanterns": 0.35,
                "twins": 0.45, "candle": 0.4, "mist": 0.25, "roots": 0.2}


def finale_envelope(k: float, start: float = 1.0) -> float:
    """Ambient level during the finale: brightens to full, holds, then fades out."""
    rise = start + (1.0 - start) * _smoothstep(k / 0.15)
    return rise * (1.0 - _smoothstep((k - 0.6) / 0.4))


def _flame_path(bx: float, by: float, dx: float, dy: float, w: float, h: float,
                sway: float, lean: tuple[float, float]) -> tuple[QPainterPath, QPointF]:
    """A flame tongue standing on (bx, by), pointing along (dx, dy)."""
    px, py = -dy, dx
    lx, ly = lean
    tx, ty = bx + dx * h + px * sway + lx * h, by + dy * h + py * sway + ly * h
    mx, my = bx + dx * h * 0.42 + px * sway * 0.35 + lx * h * 0.4, by + dy * h * 0.42 + py * sway * 0.35 + ly * h * 0.4
    hw = w / 2.0
    path = QPainterPath()
    path.moveTo(bx - px * hw, by - py * hw)
    # A full, rounded body that narrows into a soft tip (a tongue, not a spike).
    ux, uy = mx + dx * h * 0.26, my + dy * h * 0.26          # upper body, between middle and tip
    path.cubicTo(QPointF(bx - px * hw * 1.3 + dx * h * 0.22, by - py * hw * 1.3 + dy * h * 0.22),
                 QPointF(ux - px * hw * 0.6, uy - py * hw * 0.6), QPointF(tx, ty))
    path.cubicTo(QPointF(ux + px * hw * 0.6, uy + py * hw * 0.6),
                 QPointF(bx + px * hw * 1.3 + dx * h * 0.22, by + py * hw * 1.3 + dy * h * 0.22),
                 QPointF(bx + px * hw, by + py * hw))
    path.closeSubpath()
    return path, QPointF(tx, ty)


def fire_height(prog: float, t_since: float = 0.0) -> float:
    """Flame height over the break: lights up over the first ~2.5s (independent
    of break duration), then slowly burns down."""
    ignite = 0.35 + 0.65 * _smoothstep(max(0.0, t_since) / 2.5)
    return ignite * (1.0 - 0.4 * _smoothstep(prog))


# --------------------------------------------------------------------------- #
# Which screens show what
# --------------------------------------------------------------------------- #
def describe_screens() -> str:
    """Compact one-line summary of connected monitors for diagnostic logs."""
    primary = QGuiApplication.primaryScreen()
    parts = []
    for s in QGuiApplication.screens():
        if s is None:
            continue
        try:
            g = s.geometry()
            dpr = s.devicePixelRatio()
            mark = "*" if s is primary else ""
            parts.append(f"{s.name()}{mark} {g.width()}x{g.height()}@({g.x()},{g.y()}) dpr={dpr:g}")
        except RuntimeError:
            continue
    return "; ".join(parts) or "none"


def hud_screen(cfg: Config) -> Optional[QScreen]:
    """Screen for the progress bar and the countdown (decided when a break starts)."""
    screens = [s for s in QGuiApplication.screens() if s is not None]
    choice = cfg.hud_screen
    if choice == "cursor":
        scr = QGuiApplication.screenAt(QCursor.pos())
        if scr is not None:
            return scr
    elif choice not in ("primary", ""):
        for scr in screens:
            if scr.name() == choice:
                return scr
    return QGuiApplication.primaryScreen() or (screens[0] if screens else None)


def effect_screens(cfg: Config) -> list[QScreen]:
    """Screens for the glow / dim effect and the pre-break warning."""
    if cfg.effect_screens == "hud":
        scr = hud_screen(cfg)
        return [scr] if scr is not None else []
    return [s for s in QGuiApplication.screens() if s is not None]


def glow_qimage(part: str, phys: tuple[int, int], screen_phys: tuple[int, int], depth_px: float,
                color: QColor, alpha: float, arm: Optional[float], dpr: float) -> QImage:
    """Dithered glow strip (see glow.py) as a QImage drawn 1:1 onto physical pixels."""
    w, h = max(1, phys[0]), max(1, phys[1])
    data = render_strip(part, w, h, screen_phys[0], screen_phys[1], depth_px,
                        (color.red(), color.green(), color.blue()), alpha, arm)
    img = QImage(data, w, h, 4 * w, QImage.Format.Format_ARGB32_Premultiplied).copy()
    img.setDevicePixelRatio(dpr)
    return img


def format_remaining(seconds: float) -> str:
    """mm:ss (h:mm:ss from one hour). Rounded up so a 5 s test shows 00:05 first."""
    s = max(0, int(math.ceil(seconds - 1e-6)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


class _OverlayBase(QWidget):
    """Frameless, translucent, click-through, never-activating window."""

    steady_fps = 0      # repaint rate once faded in; 0 = static
    dynamic = False     # True: repaint whenever refresh_key() changes
    accepts_input = False   # True: may become clickable (see CountdownWindow)

    def __init__(self, manager: "OverlayManager", screen: QScreen) -> None:
        # DWM-safe order (spec B.2): frameless + translucent are set BEFORE the
        # native window exists; capture affinity is applied only after show().
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if not self.accepts_input:
            # Input-capable windows manage WS_EX_TRANSPARENT themselves, because
            # toggling this Qt flag later would recreate the native window.
            flags |= Qt.WindowType.WindowTransparentForInput
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not self.accepts_input)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._manager = manager
        self._screen = screen
        self._hwnd: int | None = None
        self._snapping = False
        self.phys: Optional[tuple[int, int]] = None          # placed size, physical px
        self.screen_phys: Optional[tuple[int, int]] = None   # monitor size, physical px
        self.last_paint = 0.0
        self.last_key: object = None
        self.setScreen(screen)
        # Taskbar shown/hidden/moved while visible → follow the new work area.
        screen.availableGeometryChanged.connect(self.refit)

    # --- geometry hooks (subclasses) -----------------------------------------
    def logical_geometry(self) -> QRect:
        raise NotImplementedError

    def physical_rect(self, monitor: tuple, work: tuple, dpr: float) -> tuple[int, int, int, int]:
        raise NotImplementedError

    def refresh_key(self) -> object:
        return None

    def click_through(self) -> bool:
        return True

    def refit(self, *_args) -> None:
        if self._hwnd:
            self.setGeometry(self.logical_geometry())
            self.apply_native()
            self.update()

    # --- native plumbing -----------------------------------------------------
    def show_overlay(self) -> None:
        self.setGeometry(self.logical_geometry())
        self.show()                       # 1) native HWND now exists
        self._hwnd = int(self.winId())    # 2) grab it
        self.apply_native()               # 3) styles, pixel snap, capture exclusion
        handle = self.windowHandle()
        if handle is not None:
            handle.screenChanged.connect(self._on_screen_changed)

    def _on_screen_changed(self, screen: QScreen | None) -> None:
        if screen is not None and screen is not self._screen:
            try:
                self._screen.availableGeometryChanged.disconnect(self.refit)
            except (TypeError, RuntimeError):
                pass
            self._screen = screen
            screen.availableGeometryChanged.connect(self.refit)
        self.apply_native()

    def apply_native(self) -> None:
        if not self._hwnd:
            return
        win32.apply_overlay_styles(self._hwnd, click_through=self.click_through())
        self._snap_to_monitor()
        win32.set_capture_exclusion(self._hwnd, self._manager.config().exclude_from_capture)

    def _snap_to_monitor(self) -> None:
        """Align in physical pixels: avoids 1px seams at 125%/150% scaling."""
        if self._snapping:
            return
        mon = win32.monitor_rect_for_window(self._hwnd)
        if mon is None:
            return
        work = win32.monitor_work_rect_for_window(self._hwnd) or mon
        # A borderless fullscreen app on this monitor hides the taskbar behind it, so
        # the bar and the countdown go down to the real screen edge.
        if getattr(self._manager, "fullscreen_monitor", None) == mon:
            work = mon
        x, y, w, h = self.physical_rect(mon, work, self._screen.devicePixelRatio())
        self.phys = (w, h)
        self.screen_phys = (mon[2] - mon[0], mon[3] - mon[1])
        self._snapping = True
        try:
            win32.place_window(self._hwnd, x, y, w, h)
        finally:
            self._snapping = False

    def keep_on_top(self) -> None:
        if self._hwnd:
            win32.raise_topmost(self._hwnd)

    @staticmethod
    def _clear(p: QPainter) -> None:
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(p.window(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)


class AmbientWindow(_OverlayBase):
    """Warm Dim (part="full", the whole screen) or one strip of Edge Glow.

    Edge strips: top/bottom span the full width and also draw the corner squares;
    left/right fill the space between them. Together they paint exactly what a single
    full-screen glow window used to, without the transparent middle.
    """

    def __init__(self, manager: "OverlayManager", screen: QScreen, mode: str, part: str = "full") -> None:
        super().__init__(manager, screen)
        self._mode = mode
        self._part = part
        self._base_fps = EDGE_FPS if mode == "edge_glow" else WARM_DIM_FPS
        self._glow = GlowCache(glow_qimage)
        # Frost / roots: segments of this strip, and the image they are drawn into.
        self._art_key: object = None
        self._art_segs: list[tuple] = []
        self._art_births: list[float] = []
        self._art_halo_img: Optional[QImage] = None
        self._art_core_img: Optional[QImage] = None
        self._art_drawn = 0
        # Vignette finale: an accent-colored glow (the vignette glow itself is black).
        self._fx_glow = GlowCache(glow_qimage)

    @property
    def steady_fps(self) -> int:  # type: ignore[override]
        if self._manager.ambient_animating():
            return AMBIENT_ANIM_FPS
        return self._base_fps

    def _depth(self) -> int:
        return self._manager.config().edge_depth

    def logical_geometry(self) -> QRect:
        g = QRect(self._screen.geometry())
        if self._part == "full":
            return g
        t = edge_thickness(g.width(), g.height(), EDGE_MIN_PX, self._depth())
        return QRect(*strip_geometry(self._part, g.x(), g.y(), g.width(), g.height(), t))

    def physical_rect(self, monitor, work, dpr):
        left, top, right, bottom = monitor
        w, h = right - left, bottom - top
        if self._part == "full":
            return left, top, w, h
        t = edge_thickness(w, h, EDGE_MIN_PX * dpr, self._depth())
        return strip_geometry(self._part, left, top, w, h, t)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt naming)
        p = QPainter(self)
        self._clear(p)
        m = self._manager
        intensity = m.ambient_level()
        if intensity > 0.001:
            cfg = m.config()
            if self._mode == "edge_glow":
                self._paint_edge_glow(p, cfg, intensity)
            else:
                # Pure alpha composition in DWM: no gamma ramps / color profiles
                # touched, so HDR and Night Light keep working.
                breath = WARM_DIM_BREATH_AMP * math.sin(2.0 * math.pi * m.t / WARM_DIM_BREATH_PERIOD_S)
                alpha = max(0.0, min(1.0, cfg.dim_opacity + breath)) * intensity
                p.fillRect(self.rect(), _with_alpha(QColor(cfg.dim_color), alpha))
                fk = m.finale_k()
                if fk is not None:
                    # "Sunrise": a warm light rises from the bottom while the dim lifts.
                    h = float(self.height())
                    grad = QLinearGradient(0.0, h, 0.0, h * 0.35)
                    grad.setColorAt(0.0, _with_alpha(QColor("#FFC27A"), 0.28 * math.sin(math.pi * fk)))
                    grad.setColorAt(1.0, _with_alpha(QColor("#FFC27A"), 0.0))
                    p.fillRect(self.rect(), QBrush(grad))
        p.end()

    def _paint_edge_glow(self, p: QPainter, cfg: Config, intensity: float) -> None:
        m = self._manager
        style = m._ambient_style()
        accent = m.accent_color()
        prog = m.progress()
        fk = m.finale_k()
        speed = float(effect_option(cfg, style, "speed", 1.0))
        raw_dir = str(effect_option(cfg, style, "direction", "random"))
        if raw_dir == "random":
            direction = ("up" if m.rand_dir_flip else "down") if style == "wave" else ("ccw" if m.rand_dir_flip else "cw")
        else:
            direction = raw_dir
        raw_start = str(effect_option(cfg, style, "start_corner", "random"))
        start_corner = m.start_corner if raw_start == "random" else raw_start
        dwell_s = float(effect_option(cfg, "eye_path", "dwell_s", EYE_DWELL_S)) if style == "eye_path" else EYE_DWELL_S
        # Finale: each effect ends in its own way. Moving effects speed up in their
        # own direction (time warp) and merge into a fully lit frame.
        t_anim = m.t * speed + (FINALE_TIME_WARP.get(style, 0.0) * fk * fk if fk is not None else 0.0)
        t_since = m.ambient_elapsed()

        opacity_factor = self._edge_opacity_factor(style, t_anim, prog, fk)
        level = max(0.0, min(1.0, intensity * opacity_factor))
        swell = 0.0         # extra brightness on top of the normal glow (0..1)
        if fk is not None and style not in ("vignette", "fire", "frost"):
            swell = FINALE_SWELL.get(style, 0.5) * math.sin(math.pi * min(1.0, fk / 0.6))
        # Vignette: the same soft edge falloff, but darkening instead of glowing.
        glow_color = VIGNETTE_COLOR if style == "vignette" else accent
        # Styles that light only a small part of the border get a brighter base glow.
        boost = {"vignette": 1.6, "eye_path": 2.2, "ripple": 1.5}.get(style, 1.0)
        glow_alpha = min(0.85, cfg.overlay_opacity * boost)

        if self.phys is None or self.screen_phys is None:   # not placed yet
            paint_edge_strip(p, self._part, self.width(), self.height(),
                             QColor(glow_color), glow_alpha * level)
            return
        try:
            dpr = self._screen.devicePixelRatio()
        except RuntimeError:
            return  # QScreen was just destroyed before the rebuild ran
        strip_t = self.phys[1] if self._part in ("top", "bottom") else self.phys[0]
        key = (self._part, self.phys, self.screen_phys, glow_color, glow_alpha, strip_t)
        img = self._glow.get(key, self._part, self.phys, self.screen_phys, float(strip_t),
                             QColor(glow_color), glow_alpha, None, dpr)

        bg_gain = {"speed_lines": 0.42, "sparkles": 0.56, "fireflies": 0.34, "lanterns": 0.36,
                   "mist": 0.32, "frost": 0.48, "roots": 0.28, "fire": 0.45, "candle": 0.42}.get(style, 1.0)
        p.setOpacity(level * bg_gain)
        p.drawImage(QPointF(0, 0), img)
        if swell > 0.01:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.setOpacity(min(1.0, swell * level * bg_gain))
            p.drawImage(QPointF(0, 0), img)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setOpacity(1.0)

        ox, oy, sw, sh = self._global_frame(dpr)

        # Color-shifting styles recolor the dithered pixels via SourceAtop (zero allocations).
        if style == "aurora":
            self._apply_aurora_tint(p, accent, t_anim, ox, oy, sw, sh)
        elif style == "prism":
            self._apply_prism_tint(p, accent, t_anim, ox, oy, sw, sh, fk)
        elif style == "warmup":
            # Finale: the escalation cools back down to the calm start color.
            self._apply_warmup_tint(p, accent, prog if fk is None else prog * (1.0 - _smoothstep(fk / 0.7)), oy, sh)
        elif style == "sunset":
            # Finale: sunrise — the colors run back from dusk to a warm morning.
            self._apply_sunset_tint(p, accent, prog if fk is None else prog * (1.0 - _smoothstep(fk / 0.6)), oy, sh)

        # Spatial animation styles multiply alpha via a global screen-space mask so all
        # four edge windows share the exact same continuous field (zero corner seams).
        if style in MASK_EDGE_STYLES:
            mask = self._build_spatial_mask(style, t_anim, prog, ox, oy, sw, sh, m.corner(), fk,
                                            direction=direction, dwell_s=dwell_s, t_since=t_since,
                                            start_corner=start_corner)
            if mask is not None:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                p.fillRect(self.rect(), mask)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            if style == "tide" and fk is None:
                # Subtle soft shoreline crest sheen right along the rising/falling wave.
                swell = 0.5 + 0.5 * math.sin(2.0 * math.pi * t_anim / 7.5)
                crest_y = sh * (1.0 - (0.28 + 0.44 * swell))
                band_h = max(18.0, sh * 0.06)
                crest = QLinearGradient(0.0, crest_y - band_h - oy, 0.0, crest_y + band_h - oy)
                sheen_c = _blend_qcolor(QColor(accent), QColor("#FFFFFF"), 0.55)
                crest.setColorAt(0.0, _with_alpha(sheen_c, 0.0))
                crest.setColorAt(0.5, _with_alpha(sheen_c, 0.22 * level))
                crest.setColorAt(1.0, _with_alpha(sheen_c, 0.0))
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                p.fillRect(self.rect(), QBrush(crest))
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            elif style in ("runner", "twins") and fk is None:
                # Luminous comet-head glint on the leading edge of each beam.
                glint_c = _blend_qcolor(QColor(accent), QColor("#FFFFFF"), 0.72)
                tl_d = self._tl_angle_deg(sw, sh)
                if style == "runner":
                    t_dir = -t_anim if direction == "ccw" else t_anim
                    angles = ((tl_d - (t_dir / 6.0) * 360.0) % 360.0,)
                else:
                    osc = 0.5 - 0.5 * math.cos(2.0 * math.pi * t_anim / 4.2)
                    angles = ((90.0 + osc * 180.0) % 360.0, (90.0 - osc * 180.0) % 360.0)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                for ang in angles:
                    cg = QConicalGradient(sw / 2.0 - ox, sh / 2.0 - oy, ang)
                    cg.setColorAt(0.0, _with_alpha(glint_c, 0.55 * level))
                    cg.setColorAt(0.035, _with_alpha(glint_c, 0.0))
                    cg.setColorAt(0.965, _with_alpha(glint_c, 0.0))
                    cg.setColorAt(1.0, _with_alpha(glint_c, 0.55 * level))
                    p.fillRect(self.rect(), QBrush(cg))
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        elif style == "speed_lines":
            strip_l = strip_t / dpr
            retract = _smoothstep((fk - 0.15) / 0.65) if fk is not None else 0.0
            self._paint_speed_lines(p, accent, cfg.overlay_opacity, level, t_anim, ox, oy, sw, sh, strip_l, retract)
        elif style == "sparkles":
            strip_l = strip_t / dpr
            burst = math.sin(math.pi * min(1.0, fk / 0.6)) if fk is not None else 0.0
            self._paint_sparkles(p, accent, cfg.overlay_opacity, level, t_anim, ox, oy, sw, sh, strip_l, burst)
        elif style == "fireflies":
            strip_l = strip_t / dpr
            self._paint_fireflies(p, accent, cfg.overlay_opacity, level, t_anim, ox, oy, sw, sh, strip_l, fk)
        elif style == "lanterns":
            strip_l = strip_t / dpr
            self._paint_lanterns(p, accent, cfg.overlay_opacity, level, t_anim, ox, oy, sw, sh, strip_l, fk)
        elif style == "mist":
            strip_l = strip_t / dpr
            self._paint_mist(p, accent, cfg.overlay_opacity, level, t_anim, ox, oy, sw, sh, strip_l, fk)
        elif style == "steady" and fk is not None:
            # Finale distinct from "once": a soft shimmer expands from edge centers outward.
            cx, cy = sw / 2.0 - ox, sh / 2.0 - oy
            rad = max(1.0, math.hypot(sw, sh) * (0.15 + 0.55 * _smoothstep(fk / 0.65)))
            band = QRadialGradient(cx, cy, rad)
            peak = 0.35 * math.sin(math.pi * min(1.0, fk / 0.7))
            band.setColorAt(0.0, _with_alpha(QColor(accent), 0.0))
            band.setColorAt(0.75, _with_alpha(QColor("#FFFFFF"), peak * intensity))
            band.setColorAt(1.0, _with_alpha(QColor(accent), 0.0))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
            p.fillRect(self.rect(), QBrush(band))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        elif style == "fire":
            use_accent = bool(effect_option(cfg, "fire", "use_accent", False))
            self._apply_fire_tint(p, oy, sh, accent if use_accent else None)
            self._paint_fire(p, level, prog, t_anim, ox, oy, sw, sh, strip_t / dpr, fk,
                             cfg.overlay_opacity, accent if use_accent else None, t_since=t_since)
        elif style == "candle":
            self._paint_candle(p, level, prog, t_anim, ox, oy, sw, sh, strip_t / dpr, fk,
                               cfg.overlay_opacity, t_since=t_since)
        elif style in ART_STYLES:
            strip_l = strip_t / dpr
            self._paint_art(p, style, accent, cfg.overlay_opacity, level, prog,
                            ox, oy, sw, sh, strip_l, dpr, m.art_seed, fk, t_since)
        elif style == "vignette" and fk is not None:
            # Finale: matching dark-neutral exhale — soft charcoal/mist lift instead of
            # an unrelated accent color.
            light = self._fx_glow.get((self._part, self.phys, self.screen_phys, "#1E2228", strip_t), self._part,
                                      self.phys, self.screen_phys, float(strip_t), QColor("#1E2228"),
                                      min(0.85, cfg.overlay_opacity * 1.4), None, dpr)
            p.setOpacity(0.55 * math.sin(math.pi * min(1.0, fk / 0.75)) * intensity)
            p.drawImage(QPointF(0, 0), light)
            p.setOpacity(1.0)

    def _paint_candle(
        self, p: QPainter, level: float, prog: float, t: float, ox: float, oy: float,
        sw: float, sh: float, strip_l: float, fk: Optional[float], base_opacity: float = 0.35,
        t_since: Optional[float] = None,
    ) -> None:
        """Soft blurred vertical candle pillars burning down both side edges.
        Finale: flame snuffs out at its exact last height and releases warm smoke."""
        if strip_l <= 8.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        # Always keep the exact current/last burn height — gently breathing during a break.
        burn = max(0.0, min(1.0, prog + (_timer_sway(prog, t, amp=0.025, t_since=t_since) if fk is None else 0.0)))
        wax_y = sh * (0.14 + 0.72 * burn)
        wax_grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
        wax_grad.setColorAt(0.0, QColor("#FFAA3B"))
        wax_grad.setColorAt(1.0, QColor("#D96B1E"))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(wax_grad))
        mask = QLinearGradient(0.0, -oy, 0.0, sh - oy)
        top_f = max(0.0, min(0.94, (wax_y - sh * 0.10) / sh))
        mid_f = max(top_f + 0.02, min(0.99, (wax_y + sh * 0.04) / sh))
        mask.setColorAt(0.0, QColor(0, 0, 0, 42))
        mask.setColorAt(top_f, QColor(0, 0, 0, 55))
        mask.setColorAt(mid_f, QColor(0, 0, 0, 185))
        mask.setColorAt(1.0, QColor(0, 0, 0, 215))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.fillRect(self.rect(), QBrush(mask))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        view = QRectF(ox - 48.0, oy - 48.0, self.width() + 96.0, self.height() + 96.0)
        pillar_w = max(28.0, strip_l * 0.56)
        cx_left = pillar_w * 0.42
        cx_right = sw - pillar_w * 0.42

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)

        # Seamless soft-blurred candle body: no hard rectangle top, no hard oval seam.
        body_op = level * min(0.75, 0.30 + 0.72 * base_opacity)
        for cx, edge_x, inner_x in ((cx_left, 0.0, pillar_w), (cx_right, sw, sw - pillar_w)):
            left_x = min(edge_x, inner_x)
            top_pad = 36.0
            body_rect = QRectF(left_x, wax_y - top_pad, pillar_w, max(0.0, sh - wax_y + top_pad))
            if body_rect.intersects(view):
                # Draw in soft horizontal slices blended smoothly vertically at the top
                # so the wax dissolves organically into the flame glow with zero seam.
                hg = QLinearGradient(edge_x, wax_y, inner_x, wax_y)
                hg.setColorAt(0.0, _with_alpha(QColor("#FFF0D2"), 0.56 * body_op))
                hg.setColorAt(0.42, _with_alpha(QColor("#FFD096"), 0.38 * body_op))
                hg.setColorAt(0.78, _with_alpha(QColor("#E89B4D"), 0.14 * body_op))
                hg.setColorAt(1.0, _with_alpha(QColor("#E89B4D"), 0.0))
                p.save()
                # Soft curved vertical fade over the top of the candle body.
                fade_h = 44.0
                steps = 8
                p.setBrush(QBrush(hg))
                for s_i in range(steps):
                    t0 = s_i / steps
                    y0 = wax_y - 6.0 + t0 * fade_h
                    slice_h = fade_h / steps + 0.8
                    p.setOpacity(_smoothstep((t0 + 0.15) / 1.0))
                    p.drawRect(QRectF(left_x, y0, pillar_w, slice_h))
                p.setOpacity(1.0)
                if sh > wax_y + fade_h - 6.0:
                    p.drawRect(QRectF(left_x, wax_y - 6.0 + fade_h, pillar_w, sh - (wax_y - 6.0 + fade_h)))
                p.restore()
            # Soft diffused warm halo bridging the wax top and the flame base.
            pool_r = pillar_w * 0.88
            if QRectF(cx - pool_r, wax_y - pool_r, 2.0 * pool_r, 2.0 * pool_r).intersects(view):
                pool = QRadialGradient(QPointF(cx, wax_y + 4.0), pool_r)
                pool.setColorAt(0.0, _with_alpha(QColor("#FFE8B8"), 0.42 * body_op))
                pool.setColorAt(0.45, _with_alpha(QColor("#FFB347"), 0.22 * body_op))
                pool.setColorAt(1.0, _with_alpha(QColor("#FFB347"), 0.0))
                p.setBrush(QBrush(pool))
                p.drawEllipse(QPointF(cx, wax_y + 4.0), pool_r, pool_r * 0.72)

        # Pure vertical teardrop flames with soft rounded bases (no hard diagonal cut).
        flame_env = 1.0 if fk is None else max(0.0, 1.0 - _smoothstep(fk / 0.30))
        if flame_env > 0.01:
            fl_level = level * min(1.0, 0.46 + 1.15 * base_opacity) * flame_env
            flick = 0.90 + 0.10 * math.sin(t * 7.2) + 0.05 * math.sin(t * 13.7 + 1.1)
            sway = math.sin(t * 4.9) * min(5.0, strip_l * 0.06)
            fw = max(14.0, strip_l * 0.22)
            fh = max(36.0, strip_l * 0.92 * flick * (0.45 + 0.55 * flame_env))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            for bx in (cx_left, cx_right):
                by = wax_y + 6.0
                if not QRectF(bx - fw * 2.5, by - fh - 24.0, fw * 5.0, fh + 48.0).intersects(view):
                    continue
                # Soft base glow so the flame sits naturally inside the warm aura.
                glow_r = fw * 1.9
                bg = QRadialGradient(QPointF(bx, by - fh * 0.18), glow_r)
                bg.setColorAt(0.0, _with_alpha(QColor("#FFD98A"), 0.46 * fl_level))
                bg.setColorAt(0.5, _with_alpha(QColor("#FF8A2A"), 0.20 * fl_level))
                bg.setColorAt(1.0, _with_alpha(QColor("#FF5A14"), 0.0))
                p.setBrush(QBrush(bg))
                p.drawEllipse(QPointF(bx, by - fh * 0.18), glow_r, glow_r * 1.15)
                # Teardrop outer flame & hot inner core.
                for stops, wk, hk in ((FIRE_STOPS, 1.0, 1.0), (FIRE_CORE_STOPS, 0.46, 0.52)):
                    w_i, h_i = fw * wk, fh * hk
                    tip_x, tip_y = bx + sway * hk, by - h_i
                    path = QPainterPath()
                    path.moveTo(bx, by + w_i * 0.18)
                    path.cubicTo(bx - w_i * 0.95, by + w_i * 0.08,
                                 bx - w_i * 0.72, by - h_i * 0.52,
                                 tip_x, tip_y)
                    path.cubicTo(bx + w_i * 0.72, by - h_i * 0.52,
                                 bx + w_i * 0.95, by + w_i * 0.08,
                                 bx, by + w_i * 0.18)
                    path.closeSubpath()
                    grad = QLinearGradient(QPointF(bx, by), QPointF(tip_x, tip_y))
                    for pos, col, a in stops:
                        grad.setColorAt(pos, _with_alpha(QColor(col), a * fl_level))
                    p.setBrush(QBrush(grad))
                    p.drawPath(path)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Finale: soft curling puffs of warm-grey smoke rising from the EXACT last wick position.
        if fk is not None and fk > 0.05:
            sm_k = (fk - 0.05) / 0.95
            smoke_c = QColor("#C8C2BC")
            for cx, drift_sign in ((cx_left, 1.0), (cx_right, -1.0)):
                for i in range(6):
                    local = sm_k - i * 0.075
                    if local <= 0.0 or local >= 1.0:
                        continue
                    rise = local * min(strip_l * 1.5, sh * 0.28)
                    swirl = math.sin(local * 7.5 + i * 1.3) * (8.0 + local * 18.0) * drift_sign
                    px = cx + drift_sign * local * 16.0 + swirl
                    py = wax_y - rise
                    r = (14.0 + local * 34.0) * max(0.7, strip_l / 120.0)
                    bounds = QRectF(px - r, py - r, 2.0 * r, 2.0 * r)
                    if not bounds.intersects(view):
                        continue
                    a = level * math.sin(math.pi * local) * (1.0 - local * 0.45) * 0.28
                    grad = QRadialGradient(QPointF(px, py), r)
                    grad.setColorAt(0.0, _with_alpha(smoke_c, a))
                    grad.setColorAt(0.55, _with_alpha(smoke_c, a * 0.45))
                    grad.setColorAt(1.0, _with_alpha(smoke_c, 0.0))
                    p.setBrush(QBrush(grad))
                    p.drawEllipse(QPointF(px, py), r, r)

        p.restore()

    def _apply_fire_tint(self, p: QPainter, oy: float, sh: float, accent: Optional[str] = None) -> None:
        """Recolor the base glow to embers: hotter and stronger towards the bottom."""
        tint = QLinearGradient(0.0, -oy, 0.0, sh - oy)
        if accent:
            base = QColor(accent)
            tint.setColorAt(0.0, _blend_qcolor(base, QColor("#FFFFFF"), 0.25))
            tint.setColorAt(1.0, base)
        else:
            tint.setColorAt(0.0, QColor("#FF8C3A"))
            tint.setColorAt(1.0, QColor(FIRE_GLOW))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(tint))
        fade = QLinearGradient(0.0, -oy, 0.0, sh - oy)
        fade.setColorAt(0.0, QColor(0, 0, 0, 70))
        fade.setColorAt(0.6, QColor(0, 0, 0, 150))
        fade.setColorAt(1.0, QColor(0, 0, 0, 210))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.fillRect(self.rect(), QBrush(fade))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def _paint_fire(self, p: QPainter, level: float, prog: float, t: float, ox: float, oy: float,
                    sw: float, sh: float, strip_l: float, fk: Optional[float],
                    base_opacity: float = 0.25, accent: Optional[str] = None,
                    t_since: Optional[float] = None) -> None:
        """Flames along the bottom edge that climb the sides, plus rising embers.
        Additive blending, so overlapping tongues glow hotter in the middle."""
        if strip_l <= 8.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        # Follows "Glow brightness" like every other effect: at the default 35% the
        # flames are see-through, so the taskbar and windows stay readable.
        level *= min(1.0, 0.35 + 1.3 * base_opacity)
        flare, ember_speed = 1.0, 1.0
        max_h_mul = 1.4
        if fk is not None:      # finale: one taller flare, then the fire settles into embers
            flare = (1.0 + 1.35 * math.sin(math.pi * min(1.0, fk / 0.50))) * (1.0 - 0.85 * _smoothstep((fk - 0.40) / 0.45))
            ember_speed = 2.4
            max_h_mul = 2.0
        hmul = fire_height(prog, t if t_since is None else t_since) * flare
        if accent:
            ac = QColor(accent)
            hot = _blend_qcolor(ac, QColor("#FFFFFF"), 0.55)
            deep = _blend_qcolor(ac, QColor("#0E1018"), 0.45)
            flame_stops = (
                (0.0, hot.name(), 0.62),
                (0.3, _blend_qcolor(ac, hot, 0.4).name(), 0.55),
                (0.65, ac.name(), 0.30),
                (1.0, deep.name(), 0.0),
            )
            core_stops = (
                (0.0, _blend_qcolor(ac, QColor("#FFFFFF"), 0.78).name(), 0.45),
                (0.5, hot.name(), 0.30),
                (1.0, ac.name(), 0.0),
            )
            ember_c = hot
        else:
            flame_stops, core_stops = FIRE_STOPS, FIRE_CORE_STOPS
            ember_c = QColor("#FFC468")
        view = QRectF(ox - 4.0, oy - 4.0, self.width() + 8.0, self.height() + 8.0)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        def flame(bx: float, by: float, dx: float, dy: float, w: float, h: float, sway: float,
                  lean: tuple[float, float]) -> None:
            if h < 2.0:
                return
            box = QRectF(min(bx, bx + dx * h) - w - abs(sway) - h * 0.4, min(by, by + dy * h) - w - abs(sway) - h * 0.4,
                         abs(dx * h) + 2 * w + 2 * abs(sway) + h * 0.8, abs(dy * h) + 2 * w + 2 * abs(sway) + h * 0.8)
            if not box.intersects(view):
                return
            for stops, wk, hk in ((flame_stops, 1.0, 1.0), (core_stops, 0.45, 0.5)):   # flame + hot core
                path, tip = _flame_path(bx, by, dx, dy, w * wk, h * hk, sway * hk, lean)
                grad = QLinearGradient(QPointF(bx, by), tip)
                for pos, col, a in stops:
                    grad.setColorAt(pos, _with_alpha(QColor(col), a * level))
                p.setBrush(QBrush(grad))
                p.drawPath(path)

        base_w = max(16.0, sw / 70.0 * 3.2)
        for u, hf, sp, ph in _FIRE_BOTTOM:
            flick = 0.80 + 0.16 * math.sin(t * sp * 2.0 * math.pi + ph) + 0.06 * math.sin(t * sp * 5.3 + 2.0 * ph)
            h = strip_l * 0.8 * hf * hmul * flick       # lower at the bottom (taskbar)
            w = base_w * (0.75 + 0.45 * hf)
            flame(u * sw, sh, 0.0, -1.0, w, min(h, strip_l * max_h_mul), w * 0.45 * math.sin(t * sp * 3.1 + ph), (0.0, 0.0))
        side_w = max(16.0, sh * FIRE_SIDE_REACH / 16.0 * 2.6)
        for v, hf, sp, ph in _FIRE_SIDE:
            reach = (1.0 - v / FIRE_SIDE_REACH) ** 0.8          # flames get smaller further up
            flick = 0.80 + 0.16 * math.sin(t * sp * 2.0 * math.pi + ph) + 0.06 * math.sin(t * sp * 4.7 + ph)
            h = strip_l * 0.95 * hf * reach * hmul * flick
            w = side_w * (0.7 + 0.4 * hf) * (0.5 + 0.5 * reach)
            y = sh - v * sh
            sway = w * 0.35 * math.sin(t * sp * 2.9 + ph)
            flame(0.0, y, 1.0, 0.0, w, h, sway, (0.0, -0.35))
            flame(sw, y, -1.0, 0.0, w, h, -sway, (0.0, -0.35))

        for u, sp, ph, size, drift in _FIRE_EMBERS:
            local = (t * sp * 0.45 * ember_speed + ph) % 1.0
            x = u * sw + drift * 16.0 * math.sin(local * 7.0 + ph * 6.0)
            y = sh - local * strip_l * 0.95
            if not view.contains(QPointF(x, y)):
                continue
            tw = 0.75 + 0.25 * math.sin(t * 9.0 + ph * 40.0)
            a = level * (1.0 - local) ** 1.3 * tw * min(1.0, local * 8.0) * (0.6 + 0.4 * min(1.0, hmul))
            if a <= 0.02:
                continue
            p.setBrush(_with_alpha(ember_c, a * 0.25))
            p.drawEllipse(QPointF(x, y), size * 2.6, size * 2.6)
            p.setBrush(_with_alpha(ember_c, a))
            p.drawEllipse(QPointF(x, y), size, size)
        if fk is not None:
            # Subtle warm rim glow on the glass during the fire flare.
            rim_a = level * 0.20 * math.sin(math.pi * min(1.0, fk / 0.55))
            if rim_a > 0.01:
                rim = QLinearGradient(0.0, sh, 0.0, sh - strip_l * 1.6)
                rim.setColorAt(0.0, _with_alpha(ember_c, rim_a))
                rim.setColorAt(1.0, _with_alpha(ember_c, 0.0))
                p.setBrush(QBrush(rim))
                p.drawRect(QRectF(0.0, sh - strip_l * 1.6, sw, strip_l * 1.6))
        p.restore()

    def _global_frame(self, dpr: float) -> tuple[float, float, float, float]:
        """(ox, oy, sw, sh) of this strip inside the full monitor, in logical px."""
        if not self.phys or not self.screen_phys or dpr <= 0:
            return 0.0, 0.0, float(self.width()), float(self.height())
        sw = self.screen_phys[0] / dpr
        sh = self.screen_phys[1] / dpr
        t_l = (self.phys[1] if self._part in ("top", "bottom") else self.phys[0]) / dpr
        if self._part == "top":
            return 0.0, 0.0, sw, sh
        if self._part == "bottom":
            return 0.0, sh - t_l, sw, sh
        if self._part == "left":
            return 0.0, t_l, sw, sh
        return sw - t_l, t_l, sw, sh

    def _edge_opacity_factor(self, style: str, t: float, prog: float, fk: Optional[float] = None) -> float:
        if fk is not None:
            if style == "blink_stay":          # two quick blinks
                return 0.35 + 0.65 * (0.5 + 0.5 * math.cos(2.0 * math.pi * min(1.0, fk / 0.6) * 2.0))
            if style == "heartbeat":           # one last strong beat, then calm
                return 0.25 + 0.75 * max(math.exp(-((fk - 0.18) / 0.07) ** 2),
                                         0.6 * math.exp(-((fk - 0.36) / 0.08) ** 2), 0.4)
            if style == "breathing":           # one deep breath in … and out
                return 0.15 + 0.85 * (_smoothstep(fk / 0.35) if fk < 0.35 else 1.0 - _smoothstep((fk - 0.35) / 0.65))
            if style == "vignette":            # the darkening lifts
                return 1.0 - _smoothstep(fk / 0.6)
            if style in ("steady", "once", "warmup", "aurora"):
                return 1.0
        if style == "heartbeat":
            c = t % 5.0
            p1 = math.exp(-((c - 0.45) / 0.16) ** 2)
            p2 = 0.85 * math.exp(-((c - 0.95) / 0.18) ** 2)
            return 0.24 + 0.76 * max(p1, p2)
        if style == "warmup":
            breath = 0.80 + 0.20 * math.sin(2.0 * math.pi * t / EDGE_BREATH_S)
            return min(1.0, (0.68 + 0.37 * prog) * breath)
        if style == "breathing":
            # Box breathing: inhale (glow rises), hold, exhale (glow falls), hold.
            phase, k = divmod(t % (4.0 * BREATH_PHASE_S), BREATH_PHASE_S)
            k /= BREATH_PHASE_S
            v = (_smoothstep(k), 1.0, 1.0 - _smoothstep(k), 0.0)[int(phase)]
            return 0.22 + 0.78 * v
        if style in MASK_EDGE_STYLES or style in ART_STYLES or style in (
                "speed_lines", "sparkles", "fireflies", "lanterns", "mist", "prism", "candle", "vignette"):
            return 1.0
        breath = 0.5 + 0.5 * math.sin(2 * math.pi * t / EDGE_BREATH_S)
        return 0.65 + 0.35 * breath

    @staticmethod
    def _tl_angle_deg(sw: float, sh: float) -> float:
        """Qt QConicalGradient angle (0=right, CCW) pointing to the top-left corner."""
        return math.degrees(math.atan2(sh / 2.0, -sw / 2.0))

    @staticmethod
    def _corner_angle_deg(corner: str, sw: float, sh: float) -> float:
        """Qt QConicalGradient angle (0=right, CCW) pointing to the given corner."""
        tr = math.degrees(math.atan2(sh / 2.0, sw / 2.0))
        tl = math.degrees(math.atan2(sh / 2.0, -sw / 2.0))
        return {
            "top_left": tl,
            "top_right": tr,
            "bottom_right": -tr,
            "bottom_left": -tl,
        }.get(corner, tl)

    @staticmethod
    def _build_spatial_mask(
        style: str, t: float, prog: float, ox: float, oy: float, sw: float, sh: float,
        corner: str = "bottom_right", fk: Optional[float] = None,
        direction: str = "cw", dwell_s: float = EYE_DWELL_S,
        t_since: Optional[float] = None, start_corner: str = "top_left",
    ) -> Optional[QBrush]:
        """The effect's alpha mask; during the finale each style ends in its own way
        and then merges into a fully lit frame (which the finale level fades out)."""
        base = AmbientWindow._base_spatial_mask
        if fk is None:
            return base(style, t, prog, ox, oy, sw, sh, corner, direction, dwell_s, False, t_since, start_corner)
        lift = _smoothstep((fk - 0.25) / 0.35)
        if style == "perimeter":
            # The spent border refills clockwise from the top-left, then glows whole.
            brush = base(style, t, 1.0 - _smoothstep(fk / 0.5), ox, oy, sw, sh, corner, direction, dwell_s, True, t_since, start_corner)
            return brush
        if style == "enso":
            # The open Zen brush gap closes into a complete serene circle, then dissolves.
            rem = _smoothstep(fk / 0.55)
            return AmbientWindow._lift_mask(
                base(style, t, 0.90 + 0.10 * rem, ox, oy, sw, sh, corner, direction, dwell_s, True, t_since, start_corner), rem * 0.6)
        if style == "hourglass":
            # Full glass; one bright shine rises from the bottom to the top.
            y = sh * (1.0 - min(1.0, fk / 0.55))
            soft = max(1.0, sh * 0.08)
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            for i in range(33):
                f = i / 32
                a = 0.75 + 0.25 * math.exp(-((f * sh - y) / soft) ** 2)
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * a)))
            return QBrush(grad)
        if style == "sunset":
            brush = base(style, t, prog * (1.0 - _smoothstep(fk / 0.6)), ox, oy, sw, sh, corner)
        elif style == "tide":
            # One long calm ebb sliding gently back down toward the bottom edge.
            ebb = 1.0 - _smoothstep(fk / 0.85)
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            for i in range(17):
                f = i / 16
                a = max(0.05, (f ** 1.6) * (0.35 + 0.65 * ebb))
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * min(1.0, a))))
            return QBrush(grad)
        elif style == "wave":
            # Guaranteed calm final wave rising bottom → top (never trapped in dark gap).
            yc = sh * (1.15 - 1.35 * _smoothstep(fk / 0.65))
            sigma = max(1.0, sh * 0.24)
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            for i in range(25):
                f = i / 24
                a = 0.14 + 0.86 * math.exp(-((f * sh - yc) / sigma) ** 2)
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            brush = QBrush(grad)
        elif style == "ripple":
            # One broad celebratory ring expanding gently from the panel corner.
            cx0 = 0.0 if corner.endswith("left") else sw
            cy0 = 0.0 if corner.startswith("top") else sh
            radius = max(1.0, math.hypot(sw, sh))
            r_wave = _smoothstep(fk / 0.72) * 1.15
            grad = QRadialGradient(cx0 - ox, cy0 - oy, radius)
            for i in range(49):
                f = i / 48
                ring = math.exp(-((f - r_wave) / 0.14) ** 2)
                a = 0.12 + 0.88 * ring
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            brush = QBrush(grad)
        elif style in ("corners", "eye_path"):
            # All four corners bloom calmly together and meet along the edges.
            # (For eye_path this avoids whipping the eyes rapidly around the screen.)
            cx, cy = sw / 2.0 - ox, sh / 2.0 - oy
            tl = AmbientWindow._tl_angle_deg(sw, sh)
            tr = math.degrees(math.atan2(sh / 2.0, sw / 2.0))
            centers = (tl / 360.0, tr / 360.0, (360.0 - tr) / 360.0, (360.0 - tl) / 360.0)
            spread = 0.08 + 0.5 * _smoothstep(fk / 0.55)
            grad = QConicalGradient(cx, cy, 0.0)
            for i in range(49):
                pos = i / 48
                a = max(math.exp(-((min(abs(pos - c), 1.0 - abs(pos - c)) / spread) ** 2)) for c in centers)
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)
        elif style == "twins":
            # Finale: both bouncing beams meet symmetrically and bloom into full frame.
            cx, cy = sw / 2.0 - ox, sh / 2.0 - oy
            spread = 0.09 + 0.48 * _smoothstep(fk / 0.6)
            grad = QConicalGradient(cx, cy, 0.0)
            for i in range(65):
                pos = i / 64
                d_top = min(abs(pos - 0.25), 1.0 - abs(pos - 0.25))
                d_bot = min(abs(pos - 0.75), 1.0 - abs(pos - 0.75))
                a = max(math.exp(-((d_top / spread) ** 2)), math.exp(-((d_bot / spread) ** 2)))
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)
        elif style == "pendulum":
            # The swing settles in the middle: both sides glow equally.
            settle = _smoothstep(fk / 0.5)
            phase = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 5.0) * (1.0 - settle)
            grad = QLinearGradient(-ox, 0.0, sw - ox, 0.0)
            grad.setColorAt(0.0, QColor(0, 0, 0, int(255 * (0.12 + 0.88 * phase))))
            grad.setColorAt(1.0, QColor(0, 0, 0, int(255 * (0.12 + 0.88 * (1.0 - phase)))))
            brush = QBrush(grad)
            lift = _smoothstep((fk - 0.2) / 0.3)
        else:
            # runner, spinner: already sped up by the time warp.
            brush = base(style, t, prog, ox, oy, sw, sh, corner, direction, dwell_s)
        return AmbientWindow._lift_mask(brush, lift)

    @staticmethod
    def _lift_mask(brush: Optional[QBrush], lift: float) -> Optional[QBrush]:
        """Raise every alpha of a mask towards fully opaque (lift 0..1)."""
        if brush is None or lift <= 0.001:
            return brush
        grad = brush.gradient()
        if grad is None:
            c = brush.color()
            return QBrush(QColor(0, 0, 0, int(c.alpha() + (255 - c.alpha()) * lift)))
        grad.setStops([(pos, QColor(0, 0, 0, int(c.alpha() + (255 - c.alpha()) * lift)))
                       for pos, c in grad.stops()])
        return QBrush(grad)

    @staticmethod
    def _base_spatial_mask(
        style: str, t: float, prog: float, ox: float, oy: float, sw: float, sh: float,
        corner: str = "bottom_right", direction: str = "cw", dwell_s: float = EYE_DWELL_S,
        is_finale: bool = False, t_since: Optional[float] = None,
        start_corner: str = "top_left",
    ) -> Optional[QBrush]:
        elapsed = t if t_since is None else t_since
        if style == "wave":
            ph = (t % 3.6) / 3.0
            span = (1.2 - ph * 1.4) if direction == "up" else (ph * 1.4 - 0.2)
            yc = span * sh
            sigma = max(1.0, sh * 0.22)
            wave_env = 1.0 if ph <= 1.0 else max(0.0, 1.0 - (ph - 1.0) / 0.2)
            # Global vertical gradient shared by all four windows → zero seam at y = t.
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            steps = 24
            for i in range(steps + 1):
                f = i / steps
                sy = f * sh
                a = 0.18 + 0.82 * wave_env * math.exp(-((sy - yc) / sigma) ** 2)
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "hourglass":
            # The lit part rises from the bottom edge as the break runs, with a
            # slightly brighter "surface" line where the fill currently ends.
            intro = 0.0 if is_finale else _timer_intro(elapsed, 0.20, 2.2)
            prog_dyn = max(0.02, min(1.0, intro + prog * 0.80 + _timer_sway(prog, t, amp=0.035, t_since=elapsed)))
            surface = sh * (1.0 - prog_dyn)
            soft = max(1.0, sh * 0.06)
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            steps = 32
            for i in range(steps + 1):
                f = i / steps
                sy = f * sh
                filled = _smoothstep((sy - (surface - soft)) / (2.0 * soft))
                rim = 0.35 * math.exp(-((sy - surface) / soft) ** 2) if prog < 1.0 else 0.0
                a = 0.18 + 0.82 * filled + rim
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "sunset":
            # Bright "horizon" at the bottom; the sky above fades out as the break runs.
            prog_dyn = max(0.0, min(1.0, prog + _timer_sway(prog, t, amp=0.040, period_s=4.2, t_since=elapsed)))
            top = 0.05 + 0.40 * (1.0 - prog_dyn)
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            steps = 16
            for i in range(steps + 1):
                f = i / steps
                a = top + (1.0 - top) * f ** 1.4
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "tide":
            # Calm tidal swell along the bottom rising and falling softly like a shoreline.
            swell = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 7.5)
            shore = 0.28 + 0.44 * swell
            grad = QLinearGradient(0.0, -oy, 0.0, sh - oy)
            for i in range(25):
                f = i / 24
                a = 0.06 + 0.94 * (_smoothstep((f - (1.0 - shore)) / max(0.18, shore)) ** 1.35)
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "ripple":
            # Rings travelling outward from the corner that holds the countdown.
            cx0 = 0.0 if corner.endswith("left") else sw
            cy0 = 0.0 if corner.startswith("top") else sh
            radius = max(1.0, math.hypot(sw, sh))
            grad = QRadialGradient(cx0 - ox, cy0 - oy, radius)
            spacing = 0.16
            shift = (t / 2.4) % 1.0
            steps = 120
            for i in range(steps + 1):
                f = i / steps
                ring = 0.0
                k = math.floor(f / spacing - shift)
                for j in (k, k + 1):
                    r = (j + shift) * spacing
                    ring = max(ring, math.exp(-((f - r) / 0.028) ** 2))
                a = 0.10 + 0.90 * ring * (1.0 - 0.55 * f)
                grad.setColorAt(f, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "pendulum":
            phase = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 5.0)
            a_l = 0.12 + 0.88 * phase
            a_r = 0.12 + 0.88 * (1.0 - phase)
            # Global horizontal gradient shared by all four windows → zero corner seam.
            grad = QLinearGradient(-ox, 0.0, sw - ox, 0.0)
            grad.setColorAt(0.0, QColor(0, 0, 0, int(255 * a_l)))
            grad.setColorAt(1.0, QColor(0, 0, 0, int(255 * a_r)))
            return QBrush(grad)

        cx, cy = sw / 2.0 - ox, sh / 2.0 - oy
        tl_deg = AmbientWindow._tl_angle_deg(sw, sh)
        start_deg = AmbientWindow._corner_angle_deg(start_corner, sw, sh)

        if style == "enso":
            # Organic Zen brush circle: anchored cleanly at the starting corner with a
            # smooth rounded start (origin_soft) and a soft feathered moving tip (head_soft).
            intro = 0.0 if is_finale else _timer_intro(elapsed, 0.20, 2.2)
            sweep_base = prog * 0.92 if is_finale else (intro + prog * 0.72)
            sweep = max(0.02, min(0.95, sweep_base + _timer_sway(prog, t, amp=0.034, t_since=elapsed)))
            if sweep >= 0.995:
                return None
            grad = QConicalGradient(cx, cy, start_deg)
            origin_soft = 0.048
            head_soft = 0.055
            steps = 160
            for i in range(steps + 1):
                pos = i / steps
                painted = pos if direction == "ccw" else (1.0 - pos)
                if painted <= sweep:
                    head = _smoothstep((sweep - painted) / head_soft) if sweep < 0.98 else 1.0
                    tail = _smoothstep(painted / origin_soft) if sweep < 0.98 else 1.0
                    a = 0.15 + 0.85 * min(head, tail)
                else:
                    a = 0.15
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "perimeter":
            # Decreasing effect: smaller opening intro (10%) animated smoothly over ~2s.
            intro = 0.0 if is_finale else _timer_intro(elapsed, 0.10, 2.0)
            cut_base = prog if is_finale else (intro + prog * 0.90)
            cut = max(0.0, min(1.0, cut_base + _timer_sway(prog, t, amp=0.038, t_since=elapsed)))
            rem = 1.0 - cut
            if rem >= 0.999:
                return None
            if rem <= 0.001:
                return QBrush(QColor(0, 0, 0, 0))
            grad = QConicalGradient(cx, cy, start_deg)
            # Clockwise from TL = decreasing Qt angle = pos going 1.0 -> 0.0.
            # Smooth rounded feather at both the fixed top-left origin (origin_soft)
            # and the receding front (head_soft), sampled densely to avoid sharp cuts.
            origin_soft = 0.050
            head_soft = 0.050
            origin_fade = _smoothstep(cut / head_soft)
            steps = 160
            for i in range(steps + 1):
                pos = i / steps
                p_dir = (1.0 - pos) if direction == "ccw" else pos
                head = _smoothstep((p_dir - (cut - head_soft)) / head_soft)
                tail = 1.0 - origin_fade * (1.0 - _smoothstep((1.0 - p_dir) / origin_soft))
                a = min(head, tail)
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "twins":
            # Two symmetric beams travelling toward each other, meeting at top/bottom,
            # and smoothly bouncing back in opposite directions.
            osc = 0.5 - 0.5 * math.cos(2.0 * math.pi * t / 4.2)  # 0..1..0
            p1 = (0.25 + osc * 0.5) % 1.0
            p2 = (0.25 - osc * 0.5) % 1.0
            spread = 0.075
            grad = QConicalGradient(cx, cy, 0.0)
            for i in range(73):
                pos = i / 72
                d1 = min(abs(pos - p1), 1.0 - abs(pos - p1))
                d2 = min(abs(pos - p2), 1.0 - abs(pos - p2))
                g = min(1.0, math.exp(-((d1 / spread) ** 2)) + math.exp(-((d2 / spread) ** 2)))
                a = 0.08 + 0.92 * g
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "runner":
            t_dir = -t if direction == "ccw" else t
            head_deg = (start_deg - (t_dir / 6.0) * 360.0) % 360.0
            grad = QConicalGradient(cx, cy, head_deg)
            tail = 0.30
            lead = 0.04
            steps = 24
            for i in range(steps + 1):
                pos = i / steps
                if pos <= tail:
                    a = 0.10 + 0.90 * ((1.0 - _smoothstep(pos / tail)) ** 1.5)
                elif pos >= 1.0 - lead:
                    a = 0.10 + 0.90 * _smoothstep((pos - (1.0 - lead)) / lead)
                else:
                    a = 0.10
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)

        if style == "spinner":
            # Dual opposing elastic arcs: both head and tail glide in the chosen direction.
            t_dir = -t if direction == "ccw" else t
            ph = 2.0 * math.pi * t / 2.8
            head_turn = t_dir * 0.30 + 0.095 * math.sin(ph)
            tail_turn = t_dir * 0.30 + 0.095 * math.sin(ph - 1.15) - 0.16
            arc_len = (head_turn - tail_turn) % 1.0
            heads = ((-head_turn) % 1.0, (-(head_turn + 0.5)) % 1.0)
            soft = 0.028
            floor = 0.08
            grad = QConicalGradient(cx, cy, 0.0)
            steps = 72
            for i in range(steps + 1):
                pos = i / steps
                peak = 0.0
                for h_pos in heads:
                    # Clockwise = increasing QConicalGradient pos behind head_pos.
                    d = (pos - h_pos) % 1.0
                    if d <= arc_len:
                        if d < soft:
                            val = _smoothstep(d / soft)
                        elif d > arc_len - soft:
                            val = _smoothstep((arc_len - d) / soft)
                        else:
                            val = 1.0
                        if val > peak:
                            peak = val
                a = floor + (1.0 - floor) * peak
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)
        if style == "eye_path":
            # One small light that travels between corners and rests in each corner,
            # so the eyes have something to follow (a simple eye-movement exercise).
            order = ("top_left", "bottom_left", "bottom_right", "top_right") if direction == "ccw" else (
                "top_left", "top_right", "bottom_right", "bottom_left")
            idx0 = order.index(start_corner) if start_corner in order else 0
            rot = order[idx0:] + order[:idx0] + (order[idx0],)
            stops_list = [AmbientWindow._corner_angle_deg(rot[0], sw, sh)]
            for cname in rot[1:]:
                ang = AmbientWindow._corner_angle_deg(cname, sw, sh)
                prev = stops_list[-1]
                if direction == "ccw":
                    while ang <= prev:
                        ang += 360.0
                else:
                    while ang >= prev:
                        ang -= 360.0
                stops_list.append(ang)
            stops_deg = tuple(stops_list)
            seg = EYE_MOVE_S + max(0.5, dwell_s)
            idx, k = divmod(t % (4.0 * seg), seg)
            idx = int(idx)
            move = _smoothstep((k - max(0.5, dwell_s)) / EYE_MOVE_S) if k > max(0.5, dwell_s) else 0.0
            head = (stops_deg[idx] + (stops_deg[idx + 1] - stops_deg[idx]) * move) % 360.0
            grad = QConicalGradient(cx, cy, head)
            width = 0.028
            floor = 0.15
            for pos in (0.0, 0.007, 0.014, 0.021, 0.028, 0.038, 0.05, 0.065, 0.09, 0.5):
                a = floor + (1.0 - floor) * math.exp(-((pos / width) ** 2))
                c = QColor(0, 0, 0, int(255 * a))
                grad.setColorAt(pos, c)
                if pos > 0.0:
                    grad.setColorAt(1.0 - pos, c)
            grad.setColorAt(1.0, QColor(0, 0, 0, 255))
            return QBrush(grad)

        if style == "corners":
            diag = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 4.0)
            w_d1 = 0.22 + 0.78 * diag          # TL + BR
            w_d2 = 0.22 + 0.78 * (1.0 - diag)  # TR + BL
            tr_deg = math.degrees(math.atan2(sh / 2.0, sw / 2.0))
            peaks = (
                (tl_deg / 360.0, w_d1),
                (tr_deg / 360.0, w_d2),
                ((360.0 - tr_deg) / 360.0, w_d1),
                ((360.0 - tl_deg) / 360.0, w_d2),
            )
            spread = 0.075 + 0.045 * (0.5 + 0.5 * math.sin(2.0 * math.pi * t / 8.0))
            grad = QConicalGradient(cx, cy, 0.0)
            steps = 48
            for i in range(steps + 1):
                pos = i / steps
                a = 0.14
                for center, weight in peaks:
                    dist = abs(pos - center)
                    dist = min(dist, 1.0 - dist)
                    a = max(a, weight * math.exp(-((dist / spread) ** 2)))
                grad.setColorAt(pos, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, a)))))
            return QBrush(grad)
        return None

    def _apply_aurora_tint(
        self, p: QPainter, accent: str, t: float, ox: float, oy: float, sw: float, sh: float
    ) -> None:
        base = QColor(accent)
        h = base.hueF()
        if h < 0:
            h = 0.5
        s = max(0.60, base.saturationF())
        l = max(0.48, min(0.68, base.lightnessF()))
        rot_deg = (t / 10.0 * 360.0) % 360.0
        grad = QConicalGradient(sw / 2.0 - ox, sh / 2.0 - oy, rot_deg)
        stops = 8
        for i in range(stops + 1):
            pos = i / stops
            hue = (h + 0.14 * math.sin(2.0 * math.pi * pos)) % 1.0
            grad.setColorAt(pos, QColor.fromHslF(hue, s, l))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(grad))
        # Subtle second counter-drifting veil for multi-layer aurora depth.
        rot2 = (-t / 17.0 * 360.0 + 140.0) % 360.0
        veil = QConicalGradient(sw / 2.0 - ox, sh / 2.0 - oy, rot2)
        for i in range(stops + 1):
            pos = i / stops
            hue2 = (h - 0.11 * math.cos(2.0 * math.pi * pos)) % 1.0
            c2 = QColor.fromHslF(hue2, s, min(0.76, l + 0.06))
            c2.setAlphaF(0.32)
            veil.setColorAt(pos, c2)
        p.fillRect(self.rect(), QBrush(veil))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def _apply_prism_tint(
        self, p: QPainter, accent: str, t: float, ox: float, oy: float, sw: float, sh: float,
        fk: Optional[float] = None,
    ) -> None:
        """Almost-static soft iridescent light bands along the edges (calmer than aurora)."""
        base = QColor(accent)
        h = base.hueF()
        if h < 0:
            h = 0.55
        s = max(0.38, min(0.72, base.saturationF()))
        l = max(0.56, min(0.76, base.lightnessF()))
        spread = 0.16 * (1.0 - _smoothstep(fk / 0.7)) if fk is not None else 0.16
        drift = 0.03 * math.sin(2.0 * math.pi * t / 18.0)
        grad = QLinearGradient(-ox, -oy, sw - ox, sh - oy)
        for i in range(9):
            pos = i / 8
            hue = (h + spread * math.sin(math.pi * (pos + drift))) % 1.0
            grad.setColorAt(pos, QColor.fromHslF(hue, s, l))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(grad))
        # Soft secondary refraction band shifted diagonally for subtle optical depth.
        grad2 = QLinearGradient(sw - ox, -oy, -ox, sh - oy)
        for i in range(7):
            pos = i / 6
            hue2 = (h - spread * 0.7 * math.cos(math.pi * (pos - drift * 0.8))) % 1.0
            c2 = QColor.fromHslF(hue2, s, min(0.80, l + 0.05))
            c2.setAlphaF(0.28)
            grad2.setColorAt(pos, c2)
        p.fillRect(self.rect(), QBrush(grad2))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def _apply_warmup_tint(self, p: QPainter, accent: str, prog: float,
                           oy: float = 0.0, sh: float = 1.0) -> None:
        cool = QColor(accent)
        amber = QColor("#FFB347")
        coral = QColor("#E5616B")
        c = _blend_qcolor(cool, amber, prog * 2.0) if prog < 0.5 else _blend_qcolor(amber, coral, (prog - 0.5) * 2.0)
        # Subtle sky temperature depth: slightly cooler aloft, warmer at the bottom.
        grad = QLinearGradient(0.0, -oy, 0.0, max(1.0, sh) - oy)
        grad.setColorAt(0.0, _blend_qcolor(c, cool, 0.25))
        grad.setColorAt(1.0, _blend_qcolor(c, QColor("#FFD08A"), 0.22))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(grad))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def _apply_sunset_tint(self, p: QPainter, accent: str, prog: float,
                           oy: float = 0.0, sh: float = 1.0) -> None:
        start = QColor(accent)
        gold = QColor("#FF9A3C")
        dusk = QColor("#C8416A")
        top_c = _blend_qcolor(start, dusk, 0.35 + 0.55 * prog)
        bot_c = _blend_qcolor(start, gold, prog * 2.0) if prog < 0.5 else _blend_qcolor(gold, dusk, (prog - 0.5) * 1.1)
        grad = QLinearGradient(0.0, -oy, 0.0, max(1.0, sh) - oy)
        grad.setColorAt(0.0, top_c)
        grad.setColorAt(1.0, _blend_qcolor(bot_c, QColor("#FFC07A"), 0.25))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        p.fillRect(self.rect(), QBrush(grad))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def _paint_art(
        self, p: QPainter, style: str, accent: str, base_opacity: float, level: float, prog: float,
        ox: float, oy: float, sw: float, sh: float, strip_l: float, dpr: float, seed: int,
        fk: Optional[float] = None, t: float = 10.0,
    ) -> None:
        """Frost / roots growing in from the edges. Newly born segments are drawn into
        a cached image, so a frame costs only a few line draws plus one blit."""
        if strip_l <= 6.0 or sw <= 0.0 or sh <= 0.0 or self.phys is None:
            return
        key = (style, round(sw), round(sh), round(strip_l), seed, accent, base_opacity,
               self.phys, round(ox), round(oy), dpr)
        if key != self._art_key:
            margin = 12.0
            view = QRectF(ox - margin, oy - margin, self.width() + 2 * margin, self.height() + 2 * margin)
            segs = []
            for seg in art_segments(style, sw, sh, strip_l, seed):
                _b, x1, y1, x2, y2, _w = seg
                if view.intersects(QRectF(min(x1, x2), min(y1, y2), abs(x2 - x1) + 0.1, abs(y2 - y1) + 0.1)):
                    segs.append(seg)
            self._art_segs = segs
            self._art_births = [seg[0] for seg in segs]
            halo_img = QImage(max(1, self.phys[0]), max(1, self.phys[1]), QImage.Format.Format_ARGB32_Premultiplied)
            halo_img.setDevicePixelRatio(dpr)
            halo_img.fill(0)
            core_img = QImage(max(1, self.phys[0]), max(1, self.phys[1]), QImage.Format.Format_ARGB32_Premultiplied)
            core_img.setDevicePixelRatio(dpr)
            core_img.fill(0)
            self._art_halo_img = halo_img
            self._art_core_img = core_img
            self._art_drawn = 0
            self._art_key = key
        halo_img = self._art_halo_img
        core_img = self._art_core_img
        if halo_img is None or core_img is None:
            return
        upto = bisect.bisect_right(self._art_births, art_growth(prog, t))
        if upto < self._art_drawn:          # progress went back (new preview): start over
            halo_img.fill(0)
            core_img.fill(0)
            self._art_drawn = 0
        if upto > self._art_drawn:
            halo_c, core_c = art_colors(style, QColor(accent))
            if style == "roots":
                # Separate halo and core layers so incremental frame batches NEVER
                # stamp dark rounded halo caps across the previous frame's light core.
                # Keep alphas airy/translucent to match frost and fire.
                halo_c = _with_alpha(halo_c, 0.26)
                core_c = _with_alpha(core_c, 0.62)
                halo_scale = 2.0
            else:
                gain = min(1.0, 0.72 + 0.9 * base_opacity)
                halo_c = _with_alpha(halo_c, 0.30 * gain)
                core_c = _with_alpha(core_c, 0.96 * gain)
                halo_scale = 3.4
            batch = self._art_segs[self._art_drawn:upto]
            for target_img, col, scale in ((halo_img, halo_c, halo_scale), (core_img, core_c, 1.0)):
                ip = QPainter(target_img)
                ip.setRenderHint(QPainter.RenderHint.Antialiasing)
                ip.translate(-ox, -oy)
                pen = QPen(col)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                for _b, x1, y1, x2, y2, w in batch:
                    pen.setWidthF(w * scale)
                    ip.setPen(pen)
                    ip.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                ip.end()
            self._art_drawn = upto
        if fk is not None and style == "frost":
            # Finale: the actual frost crystals shatter like broken glass — slices
            # break apart visibly while bright crystalline fracture flashes run
            # along the real frost needles, then everything dissolves away.
            shatter = _smoothstep((fk - 0.08) / 0.62)
            fade_out = 1.0 - _smoothstep((fk - 0.32) / 0.62)
            w_l, h_l = float(self.width()), float(self.height())
            iw, ih = float(core_img.width()), float(core_img.height())
            n_shards = 14
            p.setOpacity(level * fade_out)
            if self._part in ("top", "bottom"):
                slice_w = w_l / n_shards
                src_w = iw / n_shards
                for i in range(n_shards):
                    dx = ((i % 3) - 1) * 14.0 * shatter
                    dy = (18.0 + (i % 4) * 11.0) * shatter * (1.0 if self._part == "top" else -1.0)
                    src = QRectF(i * src_w, 0.0, src_w, ih)
                    dst = QRectF(i * slice_w + dx, dy, slice_w + 0.5, h_l)
                    p.drawImage(dst, halo_img, src)
                    p.drawImage(dst, core_img, src)
            else:
                slice_h = h_l / n_shards
                src_h = ih / n_shards
                for i in range(n_shards):
                    dx = (16.0 + (i % 3) * 10.0) * shatter * (1.0 if self._part == "left" else -1.0)
                    dy = ((i % 3) - 1) * 12.0 * shatter + 14.0 * shatter
                    src = QRectF(0.0, i * src_h, iw, src_h)
                    dst = QRectF(dx, i * slice_h + dy, w_l, slice_h + 0.5)
                    p.drawImage(dst, halo_img, src)
                    p.drawImage(dst, core_img, src)
            p.setOpacity(1.0)
            # Strong crisp white-ice fracture flash along actual frost segments.
            flash = math.sin(math.pi * min(1.0, fk / 0.55))
            glint_a = min(1.0, level * flash * 1.35)
            if glint_a > 0.03 and self._art_segs:
                ice_c = _blend_qcolor(QColor(accent), QColor("#FFFFFF"), 0.90)
                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.translate(-ox, -oy)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                pen = QPen(_with_alpha(ice_c, glint_a), 2.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                stride = max(1, len(self._art_segs) // 160)
                grown = art_growth(prog)
                for seg in self._art_segs[::stride]:
                    _b, x1, y1, x2, y2, sw_seg = seg
                    if _b > grown:
                        continue
                    pen.setWidthF(max(1.2, sw_seg * 1.65))
                    p.setPen(pen)
                    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                p.restore()
            return
        if style == "roots":
            op = level * min(0.65, 0.28 + 0.72 * base_opacity)
            p.setOpacity(op)
            p.drawImage(QPointF(0, 0), halo_img)
            p.drawImage(QPointF(0, 0), core_img)
            p.setOpacity(1.0)
        else:
            p.setOpacity(level)
            p.drawImage(QPointF(0, 0), halo_img)
            p.drawImage(QPointF(0, 0), core_img)
            p.setOpacity(1.0)
        if fk is not None and style == "roots":
            self._paint_blossoms(p, accent, level, prog, fk, ox, oy, sw, sh, strip_l, seed)

    def _paint_blossoms(self, p: QPainter, accent: str, level: float, prog: float, fk: float,
                        ox: float, oy: float, sw: float, sh: float, strip_l: float, seed: int) -> None:
        """Finale of the roots: small five-petal flowers open on the grown tips."""
        grown = art_growth(prog)
        petal = _blend_qcolor(QColor(accent), QColor("#FFE3EE"), 0.6)
        heart = QColor("#FFE08A")
        scale = max(1.0, strip_l / 110.0)
        view = QRectF(ox - 20.0, oy - 20.0, self.width() + 40.0, self.height() + 40.0)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)
        for birth, x, y, size, delay, rot in art_tips("roots", sw, sh, strip_l, seed):
            if birth > grown or not view.contains(QPointF(x, y)):
                continue
            k = (fk - delay * 0.6) / 0.3
            if k <= 0.0:
                continue
            k = min(1.0, k)
            s = _ease_out(k) * (1.0 + 0.18 * math.sin(math.pi * k))   # a small bounce
            r = size * 1.6 * scale * s
            p.save()
            p.translate(x, y)
            p.rotate(rot + 30.0 * k)
            p.setBrush(_with_alpha(petal, 0.92 * level))
            for _ in range(5):
                p.rotate(72.0)
                p.drawEllipse(QPointF(0.0, -r * 0.55), r * 0.40, r * 0.60)
            p.setBrush(_with_alpha(heart, level))
            p.drawEllipse(QPointF(0.0, 0.0), r * 0.30, r * 0.30)
            p.restore()
        p.restore()

    def _paint_speed_lines(
        self, p: QPainter, accent: str, base_opacity: float, level: float,
        t: float, ox: float, oy: float, sw: float, sh: float, strip_l: float,
        retract: float = 0.0,
    ) -> None:
        """Delicate radial speed lines fading inward from the screen edges.

        All rays are computed in full-monitor logical coordinates and shifted by
        (-ox, -oy) so the four edge windows align seamlessly at every corner.
        """
        if strip_l <= 4.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        cx, cy = sw * 0.5, sh * 0.5
        perim = 2.0 * (sw + sh)
        accent_c = QColor(accent)
        rim_c = _blend_qcolor(accent_c, QColor("#FFFFFF"), 0.42)
        # Keep lines soft and clearly visible even at calm opacity defaults (20–30%).
        gain = min(0.88, 0.36 + 0.92 * base_opacity) * level
        view = QRectF(ox - 12.0, oy - 12.0, self.width() + 24.0, self.height() + 24.0)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)

        for u, len_frac, half_w, speed, phase in _SPEED_LINE_SPECS:
            # Anchor evenly around the outer perimeter so all four corners are framed too.
            # (nx, ny) = inward normal of the edge the ray starts on.
            d = u * perim
            if d < sw:
                bx, by, nx, ny = d, 0.0, 0.0, 1.0
            elif d < sw + sh:
                bx, by, nx, ny = sw, d - sw, -1.0, 0.0
            elif d < 2.0 * sw + sh:
                bx, by, nx, ny = sw - (d - sw - sh), sh, 0.0, -1.0
            else:
                bx, by, nx, ny = 0.0, sh - (d - 2.0 * sw - sh), 1.0, 0.0

            # Unit vector pointing gently inward toward the screen center.
            vx, vy = cx - bx, cy - by
            dist_c = math.hypot(vx, vy)
            if dist_c < 1.0:
                continue
            inx, iny = vx / dist_c, vy / dist_c

            # Scale inward length naturally so rays stay smoothly inside the glowing border.
            # Diagonal corner rays extend slightly further for classic speed-line framing.
            corner_boost = 1.0 + 0.42 * min(abs(inx), abs(iny))
            max_s = strip_l * corner_boost

            pulse = 0.5 + 0.5 * math.sin(2.0 * math.pi * t * speed * 0.55 + phase)
            length = max_s * len_frac * (0.68 + 0.32 * pulse) * max(0.0, 1.0 - retract)
            # Soft cap keeps rays inside the strip rectangle (corners have depth = strip_l on both axes).
            cap_x = (strip_l * 0.96) / abs(inx) if abs(inx) > 1e-6 else float("inf")
            cap_y = (strip_l * 0.96) / abs(iny) if abs(iny) > 1e-6 else float("inf")
            length = min(length, max(cap_x, cap_y) * 0.98)
            ex = bx + inx * length
            ey = by + iny * length

            halo_w = half_w * 3.8
            # The ray is tilted towards the screen centre, so a base perpendicular to
            # the ray would cross the screen edge at an angle and show a sharp oblique
            # cut. Start the wedge far enough behind the edge that its whole base lies
            # off-screen: the visible start is then cut by the screen edge itself.
            along_n = abs(inx * nx + iny * ny)              # ray direction · edge normal
            across = abs(-iny * nx + inx * ny)              # base direction · edge normal
            back = (halo_w * across) / max(0.25, along_n) + 2.0
            sx, sy = bx - inx * back, by - iny * back
            total = back + length
            edge_f = back / total                           # where the screen edge cuts the ray

            ray_rect = QRectF(min(sx, ex) - halo_w, min(sy, ey) - halo_w,
                              abs(ex - sx) + 2.0 * halo_w, abs(ey - sy) + 2.0 * halo_w)
            if not ray_rect.intersects(view):
                continue

            alpha = gain * (0.38 + 0.62 * (pulse ** 1.2))
            if alpha <= 0.01:
                continue

            # Layered feathered wedges produce a silky-soft luminous ray (no hard edges).
            # The ray also fades in over its first stretch, so it grows out of the edge.
            rest = 1.0 - edge_f
            f_peak = edge_f + 0.14 * rest
            f_mid = edge_f + 0.50 * rest
            for w_now, a_now, c_start in (
                (halo_w, alpha * 0.14, accent_c),
                (half_w * 2.3, alpha * 0.22, accent_c),
                (half_w * 1.25, alpha * 0.34, rim_c),
                (half_w * 0.55, alpha * 0.48, rim_c),
            ):
                px, py = -iny * w_now, inx * w_now
                poly = QPolygonF([
                    QPointF(sx + px, sy + py),
                    QPointF(ex, ey),
                    QPointF(sx - px, sy - py),
                ])
                grad = QLinearGradient(sx, sy, ex, ey)
                grad.setColorAt(0.0, _with_alpha(c_start, 0.0))
                grad.setColorAt(edge_f, _with_alpha(c_start, a_now * 0.35))
                grad.setColorAt(f_peak, _with_alpha(c_start, a_now))
                grad.setColorAt(f_mid, _with_alpha(accent_c, a_now * 0.55))
                grad.setColorAt(1.0, _with_alpha(accent_c, 0.0))
                p.setBrush(QBrush(grad))
                p.drawPolygon(poly)

        p.restore()

    def _paint_sparkles(
        self, p: QPainter, accent: str, base_opacity: float, level: float,
        t: float, ox: float, oy: float, sw: float, sh: float, strip_l: float, burst: float = 0.0,
    ) -> None:
        """Dreamy 4-point star sparkles and bokeh motes drifting softly along the border.

        Rendered in global monitor coordinates shifted by (-ox, -oy) so corners match
        pixel-for-pixel across all four edge strips.
        """
        if strip_l <= 8.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        perim = 2.0 * (sw + sh)
        accent_c = QColor(accent)
        halo_c = _blend_qcolor(accent_c, QColor("#FFFFFF"), 0.42)
        core_c = _blend_qcolor(accent_c, QColor("#FFFFFF"), 0.78)
        gain = min(0.92, 0.40 + 0.90 * base_opacity) * level * (1.0 + 0.5 * burst)
        view = QRectF(ox, oy, float(self.width()), float(self.height()))

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)

        for u, depth_frac, size_norm, period, phase, is_star, rot_dir in _SPARKLE_SPECS:
            local = ((t / period) + phase) % 1.0
            # Quiet pause between twinkles (active for 70% of each particle's cycle).
            if local > 0.70 and burst < 0.3:
                continue
            life = local / 0.70 if local <= 0.70 else 0.5
            life += (0.5 - life) * burst      # finale: every sparkle shines at once
            env = math.sin(math.pi * life) ** 1.5
            alpha = gain * env
            if alpha <= 0.015:
                continue

            r_base = max(4.5, min(20.0, strip_l * size_norm))
            r = r_base * (0.65 + 0.45 * math.sin(math.pi * life))
            r_halo = r * 2.8

            # Safe inward distance keeps halo cleanly inside the strip depth.
            pad = min(strip_l * 0.48, r_halo * 0.72)
            inward = pad + depth_frac * max(0.0, strip_l - 2.0 * pad)
            drift = (life - 0.5) * min(12.0, strip_l * 0.12)

            d = u * perim
            if d < sw:
                gx, gy = d + drift * 0.4, inward + drift * 0.25
            elif d < sw + sh:
                gx, gy = sw - inward - drift * 0.25, (d - sw) + drift * 0.4
            elif d < 2.0 * sw + sh:
                gx, gy = sw - (d - sw - sh) - drift * 0.4, sh - inward - drift * 0.25
            else:
                gx, gy = inward + drift * 0.25, sh - (d - 2.0 * sw - sh) - drift * 0.4

            bounds = QRectF(gx - r_halo, gy - r_halo, 2.0 * r_halo, 2.0 * r_halo)
            if not bounds.intersects(view):
                continue

            # Soft outer luminous halo (extra-feathered for dreamy sparkles).
            rad = QRadialGradient(QPointF(gx, gy), r_halo)
            rad.setColorAt(0.0, _with_alpha(halo_c, alpha * 0.46))
            rad.setColorAt(0.38, _with_alpha(accent_c, alpha * 0.22))
            rad.setColorAt(0.75, _with_alpha(accent_c, alpha * 0.06))
            rad.setColorAt(1.0, _with_alpha(accent_c, 0.0))
            p.setBrush(QBrush(rad))
            p.drawEllipse(QPointF(gx, gy), r_halo, r_halo)

            if is_star:
                # Soft-feathered 4-point starlight sparkle (gradient fill instead of crisp hard edge).
                p.save()
                p.translate(gx, gy)
                p.rotate(rot_dir * 18.0 * (life - 0.5))
                w = r * 0.28
                star = QPainterPath()
                star.moveTo(0.0, -r)
                star.quadTo(w, -w, r, 0.0)
                star.quadTo(w, w, 0.0, r)
                star.quadTo(-w, w, -r, 0.0)
                star.quadTo(-w, -w, 0.0, -r)
                star.closeSubpath()
                star_grad = QRadialGradient(QPointF(0.0, 0.0), r)
                star_grad.setColorAt(0.0, _with_alpha(core_c, alpha * 0.58))
                star_grad.setColorAt(0.45, _with_alpha(halo_c, alpha * 0.30))
                star_grad.setColorAt(1.0, _with_alpha(accent_c, 0.0))
                p.setBrush(QBrush(star_grad))
                p.drawPath(star)
                p.restore()
            else:
                # Soft glowing bokeh mote.
                mote_r = r * 0.62
                mote = QRadialGradient(QPointF(gx, gy), mote_r)
                mote.setColorAt(0.0, _with_alpha(core_c, alpha * 0.55))
                mote.setColorAt(0.55, _with_alpha(halo_c, alpha * 0.22))
                mote.setColorAt(1.0, _with_alpha(halo_c, 0.0))
                p.setBrush(QBrush(mote))
                p.drawEllipse(QPointF(gx, gy), mote_r, mote_r)

        p.restore()

    def _paint_fireflies(
        self, p: QPainter, accent: str, base_opacity: float, level: float,
        t: float, ox: float, oy: float, sw: float, sh: float, strip_l: float,
        fk: Optional[float] = None,
    ) -> None:
        """Warm drifting fireflies glowing lazily along the screen perimeter.
        Finale: every firefly rises gently upward and dissolves."""
        if strip_l <= 8.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        perim = 2.0 * (sw + sh)
        accent_c = QColor(accent)
        warm_c = _blend_qcolor(accent_c, QColor("#FFF2B8"), 0.58)
        lift_y = -strip_l * 1.4 * (_smoothstep(fk / 0.85) ** 1.2) if fk is not None else 0.0
        gain = min(0.95, 0.42 + 0.90 * base_opacity) * level
        view = QRectF(ox - 24.0, oy - 24.0, self.width() + 48.0, self.height() + 48.0)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)

        for idx, (u0, depth_frac, size_norm, drift_spd, period, phase, sway_amp) in enumerate(_FIREFLY_SPECS):
            fg = idx % 2 == 1   # parallax: foreground brighter/larger, background softer/slower
            u = (u0 + t * drift_spd * (1.15 if fg else 0.72)) % 1.0
            pulse = 0.5 + 0.5 * math.sin(2.0 * math.pi * (t / period + phase))
            if fk is not None:
                pulse = max(pulse, math.sin(math.pi * min(1.0, fk / 0.7)))
            env = pulse ** 1.6
            alpha = gain * env * (1.0 if fg else 0.52)
            if alpha <= 0.02:
                continue
            r = max(3.5, min(11.0, strip_l * size_norm * (1.18 if fg else 0.78))) * (0.75 + 0.4 * env)
            r_halo = r * 3.0
            inward = strip_l * depth_frac + math.sin(t * 0.9 + phase * 12.0) * min(10.0, strip_l * 0.14) * sway_amp
            inward = max(r, min(strip_l - r * 0.5, inward))
            d = u * perim
            if d < sw:
                gx, gy = d, inward
            elif d < sw + sh:
                gx, gy = sw - inward, d - sw
            elif d < 2.0 * sw + sh:
                gx, gy = sw - (d - sw - sh), sh - inward
            else:
                gx, gy = inward, sh - (d - 2.0 * sw - sh)
            gy += lift_y
            bounds = QRectF(gx - r_halo, gy - r_halo, 2.0 * r_halo, 2.0 * r_halo)
            if not bounds.intersects(view):
                continue
            rad = QRadialGradient(QPointF(gx, gy), r_halo)
            rad.setColorAt(0.0, _with_alpha(warm_c, alpha * 0.92))
            rad.setColorAt(0.32, _with_alpha(accent_c, alpha * 0.38))
            rad.setColorAt(1.0, _with_alpha(accent_c, 0.0))
            p.setBrush(QBrush(rad))
            p.drawEllipse(QPointF(gx, gy), r_halo, r_halo)

        p.restore()

    def _paint_lanterns(
        self, p: QPainter, accent: str, base_opacity: float, level: float,
        t: float, ox: float, oy: float, sw: float, sh: float, strip_l: float,
        fk: Optional[float] = None,
    ) -> None:
        """Large soft bokeh orbs floating gently upward along the edges.
        Finale: orbs accelerate upward and glow warmly as they fade out."""
        if strip_l <= 10.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        accent_c = QColor(accent)
        core_c = _blend_qcolor(accent_c, QColor("#FFE8C2"), 0.50)
        boost_t = 3.2 * fk * fk if fk is not None else 0.0
        gain = min(0.85, 0.34 + 0.85 * base_opacity) * level
        view = QRectF(ox - 40.0, oy - 40.0, self.width() + 80.0, self.height() + 80.0)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        p.setPen(Qt.PenStyle.NoPen)

        for idx, (side, pos_u, depth_frac, r_norm, spd, phase, drift_amp) in enumerate(_LANTERN_SPECS):
            fg = idx % 2 == 1   # parallax depth layer
            life = ((t + boost_t) * spd * (1.18 if fg else 0.68) + phase) % 1.0
            env = math.sin(math.pi * life) ** 1.15
            alpha = gain * env * (1.0 if fg else 0.52)
            if alpha <= 0.015:
                continue
            r = max(14.0, min(58.0, strip_l * r_norm * (1.15 if fg else 0.76)))
            sway = math.sin(life * 2.0 * math.pi + phase * 6.0) * drift_amp
            if side == 0:
                gx = strip_l * depth_frac + sway
                gy = sh * (1.0 - life)
            elif side == 1:
                gx = sw - strip_l * depth_frac + sway
                gy = sh * (1.0 - life)
            else:
                gx = pos_u * sw + sway
                gy = sh - strip_l * (0.20 + 0.65 * life)
            bounds = QRectF(gx - r, gy - r, 2.0 * r, 2.0 * r)
            if not bounds.intersects(view):
                continue
            rad = QRadialGradient(QPointF(gx, gy), r)
            rad.setColorAt(0.0, _with_alpha(core_c, alpha * 0.42))
            rad.setColorAt(0.55, _with_alpha(accent_c, alpha * 0.24))
            rad.setColorAt(1.0, _with_alpha(accent_c, 0.0))
            p.setBrush(QBrush(rad))
            p.drawEllipse(QPointF(gx, gy), r, r)

        p.restore()

    def _paint_mist(
        self, p: QPainter, accent: str, base_opacity: float, level: float,
        t: float, ox: float, oy: float, sw: float, sh: float, strip_l: float,
        fk: Optional[float] = None,
    ) -> None:
        """Delicate vertical rain/mist streaks drifting slowly down the side edges.
        Finale: clearing sky — streaks fade while a soft warm beam opens from the top."""
        if strip_l <= 8.0 or sw <= 0.0 or sh <= 0.0 or level <= 0.001:
            return
        accent_c = QColor(accent)
        drop_c = _blend_qcolor(accent_c, QColor("#EBF4FF"), 0.55)
        fade_rain = 1.0 - _smoothstep(fk / 0.55) if fk is not None else 1.0
        gain = min(0.85, 0.36 + 0.85 * base_opacity) * level * fade_rain
        view = QRectF(ox - 12.0, oy - 12.0, self.width() + 24.0, self.height() + 24.0)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-ox, -oy)
        if gain > 0.01:
            for idx, (side, depth_frac, len_frac, spd, phase, width_px) in enumerate(_MIST_SPECS):
                fg = idx % 2 == 1   # parallax: closer streaks slightly faster & brighter
                local = (t * spd * (1.2 if fg else 0.7) + phase) % 1.0
                length = sh * len_frac * (1.15 if fg else 0.80)
                y1 = local * (sh + length) - length
                y2 = y1 + length
                x = strip_l * depth_frac if side == 0 else sw - strip_l * depth_frac
                if not view.intersects(QRectF(x - 4.0, y1, 8.0, length)):
                    continue
                grad = QLinearGradient(x, y1, x, y2)
                grad.setColorAt(0.0, _with_alpha(drop_c, 0.0))
                grad.setColorAt(0.65, _with_alpha(drop_c, gain * (0.46 if fg else 0.24)))
                grad.setColorAt(1.0, _with_alpha(drop_c, 0.0))
                pen = QPen(QBrush(grad), width_px * (1.15 if fg else 0.8))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(x, y1), QPointF(x, y2))

        if fk is not None:
            # Soft warm sky clearing along the top edge.
            clear = math.sin(math.pi * min(1.0, fk / 0.85))
            sky = QLinearGradient(0.0, 0.0, 0.0, min(sh * 0.45, strip_l * 2.2))
            sky.setColorAt(0.0, _with_alpha(QColor("#FFE4B8"), 0.36 * clear * level))
            sky.setColorAt(1.0, _with_alpha(QColor("#FFE4B8"), 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.fillRect(QRectF(0.0, 0.0, sw, min(sh * 0.45, strip_l * 2.2)), QBrush(sky))

        p.restore()


class TopBarWindow(_OverlayBase):
    """Thin progress bar on the matching screen edge: bottom edge when the countdown
    is in a bottom corner, top edge when the countdown is in a top corner. Its length
    is the share of the break that is still left, anchored on the countdown's side."""

    def __init__(self, manager: "OverlayManager", screen: QScreen) -> None:
        super().__init__(manager, screen)
        self.steady_fps = BAR_STATIC_FPS

    def _at_top(self) -> bool:
        return self._manager.corner().startswith("top")

    def _at_right(self) -> bool:
        return self._manager.corner().endswith("right")

    def logical_geometry(self) -> QRect:
        h = self._manager.config().top_bar_height
        g = QRect(self._screen.geometry())
        y = g.y() if self._at_top() else g.y() + g.height() - h
        return QRect(g.x(), y, g.width(), h)

    def physical_rect(self, monitor, work, dpr):
        height = max(1, round(self._manager.config().top_bar_height * dpr))
        left, top, right, bottom = monitor
        y = top if self._at_top() else bottom - height
        return left, y, right - left, height

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        self._clear(p)
        m = self._manager
        intensity = m.hud_intensity()
        if intensity > 0.001:
            cfg = m.config()
            w, h = self.width(), self.height()
            alpha = cfg.bar_opacity * intensity * 0.9
            base = QColor(m.accent_color())
            p.fillRect(QRectF(0, 0, w, h), _with_alpha(base, alpha * 0.25))   # faint track
            # Remaining time sits on the same side as the countdown corner.
            prog = m.progress()
            if self._at_right():
                rx, rw = w * prog, w * (1.0 - prog)
            else:
                rx, rw = 0.0, w * (1.0 - prog)
            # Brighter edge towards the outer screen border, softer towards the content.
            grad = QLinearGradient(0, 0, 0, h) if self._at_top() else QLinearGradient(0, h, 0, 0)
            grad.setColorAt(0.0, _with_alpha(base, alpha))
            grad.setColorAt(1.0, _with_alpha(base, alpha * 0.35))
            p.fillRect(QRectF(rx, 0, rw, h), QBrush(grad))
        p.end()


class CountdownWindow(_OverlayBase):
    """One universal HUD in a corner: remaining time + skip shortcut, compact by default.

    The window always has its EXPANDED size; only the drawn pill changes, so nothing
    is resized while visible (no flash at the end of a break).

      * compact: time, the skip shortcut (if that hotkey is on) and a small chevron
        hinting that it opens. Fully click-through.
      * opening: when the cursor rests on it, the shortcut hint fades out and the pill
        grows away from the screen corner. Under the time two equal, full-width
        buttons appear, one above the other: [+N min], and lowest [⏭ Skip].
        Clicks are accepted only once it is HUD_CLICKABLE_AT open; it still never
        takes focus (WS_EX_NOACTIVATE).
      * over a fullscreen app / game the cursor must rest longer; a thin line along
        the opening edge fills up meanwhile, so the wait never looks like a lag.
    Hover is detected by polling the cursor (OverlayManager): a click-through window
    receives no mouse events at all.
    """

    dynamic = True
    accepts_input = True

    def __init__(self, manager: "OverlayManager", screen: QScreen) -> None:
        self._open = 0.0                # drawn openness 0..1
        self._open_target = 0.0
        self._interactive = False
        self._hover: Optional[str] = None     # "end" | "later" | None
        self._pressed: Optional[str] = None
        self.charge: Optional[float] = None   # 0..1 while waiting over a fullscreen app
        self._long_countdown = manager.remaining() >= 3600
        super().__init__(manager, screen)
        self.setMouseTracking(True)

    # --- state ---------------------------------------------------------------
    @property
    def expanded(self) -> bool:
        return self._open_target >= 1.0

    def click_through(self) -> bool:
        return not self._interactive

    def set_expanded(self, value: bool) -> None:
        """Start opening / closing. Closing disables clicks right away."""
        target = 1.0 if value else 0.0
        if target == self._open_target:
            return
        self._open_target = target
        if not value:
            self.set_interactive(False)

    def set_interactive(self, value: bool) -> None:
        """Input only. The look is untouched (also used when the HUD fades out)."""
        if value == self._interactive:
            return
        self._interactive = value
        self._hover = self._pressed = None
        self.unsetCursor()
        self.apply_native()   # toggles WS_EX_TRANSPARENT; geometry stays the same

    def step_animation(self, dt: float, animate: bool) -> bool:
        """Advance the open/close animation. Returns True while still moving."""
        target = self._open_target
        # The first frame after an idle period can arrive up to HOVER_POLL_MS late;
        # cap the step so the animation always starts from its first frames.
        dt = min(dt, 1.0 / 30.0)
        if self._open != target:
            if not animate:
                self._open = target
            elif target > self._open:
                self._open = min(target, self._open + dt / HUD_OPEN_S)
            else:
                self._open = max(target, self._open - dt / HUD_CLOSE_S)
            self.update()
        if target >= 1.0 and self._open >= HUD_CLICKABLE_AT and not self._interactive:
            self.set_interactive(True)
        return self._open != target

    # --- content / sizing ----------------------------------------------------
    def _hint_text(self) -> str:
        cfg = self._manager.config()
        return tr("hud.skip_hint", key=cfg.hotkey_skip) if cfg.hotkey_skip_enabled else ""

    def _texts(self) -> tuple[str, str]:
        return format_remaining(self._manager.remaining()), self._hint_text()

    def _later_label(self) -> str:
        return tr("hud.later", m=self._manager.config().postpone_minutes)

    @staticmethod
    def _fonts() -> tuple[QFont, QFont, QFont]:
        number = QFont("Segoe UI")
        number.setPixelSize(COUNTDOWN_NUMBER_PX)
        number.setWeight(QFont.Weight.DemiBold)
        hint = QFont("Segoe UI")
        hint.setPixelSize(COUNTDOWN_HINT_PX)
        button = QFont("Segoe UI")
        button.setPixelSize(12)
        button.setWeight(QFont.Weight.DemiBold)
        return number, hint, button

    def _since_info(self) -> tuple[str, bool]:
        cfg = self._manager.config()
        if not cfg.show_since_break:
            return "", False
        secs, skipped = self._manager.since_break()
        if secs < 60:
            return "", False
        warn = skipped > 0 or secs >= cfg.work_minutes * 60 * 1.5
        return tr("hud.since_break", t=format_elapsed_short(secs)), warn

    def _since_extra(self) -> int:
        return SINCE_LINE_H if self._since_info()[0] else 0

    def _compact_width(self) -> int:
        number_font, hint_font, _ = self._fonts()
        self._long_countdown = self._manager.remaining() >= 3600
        widest = "8:88:88" if self._long_countdown else "88:88"
        hint = self._hint_text()
        since, _ = self._since_info()
        hf = QFontMetrics(hint_font)
        return max(
            QFontMetrics(number_font).horizontalAdvance(widest),
            hf.horizontalAdvance(hint) if hint else 0,
            hf.horizontalAdvance(since) if since else 0,
        ) + 28

    def _skip_label(self) -> str:
        return tr("hud.skip")

    def logical_size(self) -> tuple[int, int]:
        _, _, button_font = self._fonts()
        fm = QFontMetrics(button_font)
        icon = 14 + 6
        widest = max(fm.horizontalAdvance(self._later_label()),
                     icon + fm.horizontalAdvance(self._skip_label()))
        buttons = widest + 28 + 2 * HUD_PAD
        extra = self._since_extra()
        return max(self._compact_width(), buttons, 120), max(COUNTDOWN_H + extra, HUD_OPEN_H + extra)

    def _anchor_bottom(self) -> bool:
        return self._manager.corner().startswith("bottom")

    def _anchor_right(self) -> bool:
        return self._manager.corner().endswith("right")

    def _bar_gap(self, monitor_top: float, monitor_bottom: float,
                 work_top: float, work_bottom: float, dpr: float) -> int:
        """Space to keep away from the progress bar (matching the HUD's top/bottom edge).
        Not needed when the taskbar sits between them; needed when the taskbar is hidden
        or when the HUD is at the top edge."""
        if not self._manager.bar_visible():
            return 0
        bar = round(self._manager.config().top_bar_height * dpr)
        if self._anchor_bottom():
            if monitor_bottom - work_bottom >= bar + 2:
                return 0
        else:
            if work_top - monitor_top >= bar + 2:
                return 0
        return bar + round(4 * dpr)

    def logical_geometry(self) -> QRect:
        w, h = self.logical_size()
        area = QRect(self._screen.availableGeometry())
        g = QRect(self._screen.geometry())
        gap = self._bar_gap(g.y(), g.y() + g.height(), area.y(), area.y() + area.height(), 1.0)
        m = COUNTDOWN_MARGIN + gap
        x = area.right() + 1 - w - COUNTDOWN_MARGIN if self._anchor_right() else area.left() + COUNTDOWN_MARGIN
        y = area.bottom() + 1 - h - m if self._anchor_bottom() else area.top() + m
        return QRect(x, y, w, h)

    def physical_rect(self, monitor, work, dpr):
        w, h = self.logical_size()
        pw, ph = round(w * dpr), round(h * dpr)
        mx = round(COUNTDOWN_MARGIN * dpr)
        my = round(COUNTDOWN_MARGIN * dpr) + self._bar_gap(monitor[1], monitor[3], work[1], work[3], dpr)
        left, top, right, bottom = work
        x = right - pw - mx if self._anchor_right() else left + mx
        y = bottom - ph - my if self._anchor_bottom() else top + my
        return x, y, pw, ph

    def fit(self) -> None:
        """Re-measure after the shortcut text, corner, language or bar changed."""
        self.setGeometry(self.logical_geometry())
        self.apply_native()

    def refresh_key(self) -> object:
        return self._texts(), self._since_info(), self._open, self._hover, self._pressed, self.charge

    # --- local geometry (window coordinates) --------------------------------
    def compact_rect(self) -> QRectF:
        """The pill in compact state, aligned to the screen corner."""
        cw = self._compact_width()
        ch = COUNTDOWN_H + self._since_extra()
        x = self.width() - cw if self._anchor_right() else 0
        y = self.height() - ch if self._anchor_bottom() else 0
        return QRectF(x, y, cw, ch)

    def pill_rect(self) -> QRectF:
        """Current pill: interpolated between compact and fully open."""
        c = self.compact_rect()
        e = _ease_out(self._open)
        if e <= 0.0:
            return c
        full_w, full_h = float(self.width()), float(self.height())
        w = c.width() + (full_w - c.width()) * e
        h = c.height() + (full_h - c.height()) * e
        x = full_w - w if self._anchor_right() else 0.0
        y = full_h - h if self._anchor_bottom() else 0.0
        return QRectF(x, y, w, h)

    # Vertical layout. Compact: [chevron strip] [since] time, hint (in the corner).
    # Open (whole window): [since] time, [+N min], [skip] — skip is the lowest button.
    def _since_y(self, e: float) -> float:
        ch = COUNTDOWN_H + self._since_extra()
        area_top = self.height() - ch + CHEVRON_SPACE if self._anchor_bottom() else 0.0
        compact = area_top + 4.0
        opened = float(HUD_PAD - 1)
        return compact + (opened - compact) * e

    def _number_y(self, e: float, has_hint: bool) -> float:
        extra = self._since_extra()
        text_h = COUNTDOWN_H - CHEVRON_SPACE
        ch = COUNTDOWN_H + extra
        if self._anchor_bottom():
            area_top = self.height() - ch + CHEVRON_SPACE
        else:
            area_top = 0.0
        compact = area_top + extra + (5.0 if has_hint else (text_h - HUD_NUMBER_H) / 2)
        opened = float(HUD_PAD + extra)
        return compact + (opened - compact) * e

    def _hint_y(self) -> float:
        extra = self._since_extra()
        ch = COUNTDOWN_H + extra
        if self._anchor_bottom():
            return self.height() - ch + CHEVRON_SPACE + extra + 33.0
        return extra + 33.0

    def _button_rects(self) -> dict[str, QRectF]:
        """Full width of the opened pill (= the window), stacked; they never move."""
        extra = self._since_extra()
        x, w = float(HUD_PAD), float(self.width() - 2 * HUD_PAD)
        y_later = float(HUD_PAD + extra + HUD_NUMBER_H + HUD_BTN_GAP)
        y_skip = y_later + HUD_BTN_H + HUD_BTN_GAP
        return {
            "later": QRectF(x, y_later, w, HUD_BTN_H),
            "end": QRectF(x, y_skip, w, HUD_BTN_H),
        }

    def _hit(self, pos: QPointF) -> Optional[str]:
        if not self._interactive or self._open < HUD_CLICKABLE_AT:
            return None
        for name, r in self._button_rects().items():
            if r.contains(pos):
                return name
        return None

    # --- mouse (only reached while interactive) ------------------------------
    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        hit = self._hit(QPointF(e.position()))
        if hit != self._hover:
            self._hover = hit
            if hit:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        if self._hover or self._pressed:
            self._hover = self._pressed = None
            self.unsetCursor()
            self.update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._hit(QPointF(e.position()))
            self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        was, self._pressed = self._pressed, None
        if was and e.button() == Qt.MouseButton.LeftButton and self._hit(QPointF(e.position())) == was:
            self._manager.request_action(was)
        self.update()

    # --- painting ------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        self._clear(p)
        intensity = self._manager.hud_intensity()
        if intensity > 0.001:
            number, hint = self._texts()
            number_font, hint_font, button_font = self._fonts()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            e = _ease_out(self._open)
            pill = self.pill_rect()
            p.setPen(Qt.PenStyle.NoPen)
            # Soft dark pill: legible on any background, a bit denser when opened.
            p.setBrush(QColor(0, 0, 0, int((110 + 45 * e) * intensity)))
            p.drawRoundedRect(pill, 10, 10)

            since_text, since_warn = self._since_info()
            if since_text:
                p.setFont(hint_font)
                sc = QColor(255, 179, 71, int(225 * intensity)) if since_warn else QColor(255, 255, 255, int(165 * intensity))
                p.setPen(sc)
                p.drawText(QRectF(pill.left(), self._since_y(e), pill.width(), SINCE_LINE_H),
                           int(Qt.AlignmentFlag.AlignCenter), since_text)

            fk = self._manager.finale_k()
            number_rect = QRectF(pill.left(), self._number_y(e, bool(hint)), pill.width(), 28)
            number_alpha = 1.0 if fk is None else 1.0 - _smoothstep(fk / 0.12)
            if number_alpha > 0.01:
                p.setFont(number_font)
                p.setPen(QColor(255, 255, 255, int(225 * intensity * number_alpha)))
                p.drawText(number_rect, int(Qt.AlignmentFlag.AlignCenter), number)
            if fk is not None:
                # Break completed: the time turns into a check mark.
                k = _smoothstep(fk / 0.18)
                c = number_rect.center()
                pen = QPen(_with_alpha(_blend_qcolor(QColor(self._manager.accent_color()), QColor("#FFFFFF"), 0.5),
                                       intensity * k), 3.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                sz = 8.0 * (0.7 + 0.3 * k)
                p.drawPolyline([QPointF(c.x() - sz, c.y()), QPointF(c.x() - sz * 0.3, c.y() + sz * 0.7),
                                QPointF(c.x() + sz, c.y() - sz * 0.8)])

            hint_alpha = max(0.0, 1.0 - 2.0 * e) * intensity * number_alpha   # gone at half-open
            if hint and hint_alpha > 0.01:
                p.setFont(hint_font)
                p.setPen(QColor(255, 255, 255, int(150 * hint_alpha)))
                p.drawText(QRectF(pill.left(), self._hint_y(), pill.width(), 16),
                           int(Qt.AlignmentFlag.AlignCenter), hint)

            buttons_alpha = max(0.0, (e - 0.35) / 0.65) * intensity
            if buttons_alpha > 0.01:
                p.save()
                p.setClipRect(pill)
                p.setFont(button_font)
                for name, r in self._button_rects().items():
                    fill = 100 if self._pressed == name else (75 if self._hover == name else 40)
                    p.setBrush(QColor(255, 255, 255, int(fill * buttons_alpha)))
                    p.setPen(QColor(255, 255, 255, int(70 * buttons_alpha)))
                    p.drawRoundedRect(r, 7, 7)
                    fg = QColor(255, 255, 255, int(240 * buttons_alpha))
                    p.setPen(fg)
                    if name == "end":
                        # Word + icon on its right (same order as in the tray panel),
                        # centered as one group.
                        label = self._skip_label()
                        tw = QFontMetrics(button_font).horizontalAdvance(label)
                        icon = 14.0
                        gx = r.center().x() - (tw + 6 + icon) / 2
                        p.drawText(QRectF(gx, r.top(), tw + 2, r.height()),
                                   int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), label)
                        draw_skip(p, QRectF(gx + tw + 6, r.center().y() - icon / 2, icon, icon), fg)
                    else:
                        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), self._later_label())
                p.restore()

            chevron_alpha = (1.0 - e) * intensity
            if self._manager.config().countdown_clickable and chevron_alpha > 0.01:
                # Affordance: a small chevron on the edge that opens.
                cx = pill.center().x()
                cy = pill.top() + CHEVRON_INSET if self._anchor_bottom() else pill.bottom() - CHEVRON_INSET
                d = -2.5 if self._anchor_bottom() else 2.5
                pen = QPen(QColor(255, 255, 255, int(120 * chevron_alpha)), 1.6)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawPolyline([QPointF(cx - 5, cy - d), QPointF(cx, cy + d), QPointF(cx + 5, cy - d)])

            if self.charge is not None and e <= 0.0:
                # Waiting over a fullscreen app: a line fills along the opening edge.
                c = self.compact_rect()
                y = c.top() + 1.5 if self._anchor_bottom() else c.bottom() - 1.5
                inset = 10.0
                length = (c.width() - 2 * inset) * max(0.0, min(1.0, self.charge))
                pen = QPen(_with_alpha(QColor(self._manager.accent_color()), 0.9 * intensity), 2.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                x0 = c.center().x() - length / 2
                p.drawLine(QPointF(x0, y), QPointF(x0 + length, y))
        p.end()


def _arm_mask(dist: float, arm: float) -> float:
    """1 at the screen corner, fading smoothly to 0 at `arm` px along the edge."""
    return 1.0 - _smoothstep(dist / max(1.0, arm))


def _masked_glow(p: QPainter, x: float, y: float, w: float, h: float,
                 base: QColor, alpha: float, glow_from: str, depth: float,
                 mask_horizontal: bool, dist_at: Callable[[float], float], arm: float) -> None:
    """Paint one glow component into (x, y, w, h): a gradient fading inwards from the
    screen edge `glow_from` ("top"/"bottom"/"left"/"right") over `depth` px, multiplied
    by the arm mask along the other axis. Painted on its own layer, so the mask only
    affects this component — that keeps the corner squares and the side strips
    continuous (no cut where two windows meet)."""
    iw, ih = max(1, int(math.ceil(w))), max(1, int(math.ceil(h)))
    img = QImage(iw, ih, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    q = QPainter(img)
    d = max(1.0, depth)
    if glow_from == "top":
        g = QLinearGradient(0, 0, 0, d)
    elif glow_from == "bottom":
        g = QLinearGradient(0, ih, 0, ih - d)
    elif glow_from == "left":
        g = QLinearGradient(0, 0, d, 0)
    else:
        g = QLinearGradient(iw, 0, iw - d, 0)
    for pos, a in gradient_stops(alpha):
        g.setColorAt(pos, _with_alpha(base, a))
    q.fillRect(QRectF(0, 0, iw, ih), QBrush(g))
    length = float(iw if mask_horizontal else ih)
    m = QLinearGradient(0, 0, length, 0) if mask_horizontal else QLinearGradient(0, 0, 0, length)
    for i in range(WARNING_MASK_STOPS + 1):
        f = i / WARNING_MASK_STOPS
        m.setColorAt(f, QColor(0, 0, 0, int(255 * _arm_mask(dist_at(f * length), arm))))
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    q.fillRect(QRectF(0, 0, iw, ih), QBrush(m))
    q.end()
    p.drawImage(QPointF(x, y), img)


class _WarnStrip(_OverlayBase):
    """One edge strip of the pre-break warning ("brackets" in the corners).

    The strip is as thick as the deeper of the warning and break glow, so it can grow
    into the break glow without resizing. Every glow component is masked along its
    OWN edge (top glow by the distance to the left/right screen edge, side glow by the
    distance to the top/bottom edge), so the bracket arms are seamless.
    """

    def __init__(self, manager: "WarningOverlay", screen: QScreen, part: str) -> None:
        super().__init__(manager, screen)  # type: ignore[arg-type]
        self._part = part
        self._glow = GlowCache(glow_qimage)

    def _thickness_pct(self) -> int:
        cfg = self._manager.config()
        return max(cfg.warning_depth, cfg.edge_depth)

    def logical_geometry(self) -> QRect:
        g = QRect(self._screen.geometry())
        t = edge_thickness(g.width(), g.height(), EDGE_MIN_PX, self._thickness_pct())
        return QRect(*strip_geometry(self._part, g.x(), g.y(), g.width(), g.height(), t))

    def physical_rect(self, monitor, work, dpr):
        left, top, right, bottom = monitor
        w, h = right - left, bottom - top
        t = edge_thickness(w, h, EDGE_MIN_PX * dpr, self._thickness_pct())
        return strip_geometry(self._part, left, top, w, h, t)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        self._clear(p)
        m = self._manager
        alpha = m.current_alpha()   # type: ignore[attr-defined]
        if alpha > 0.002:
            cfg = m.config()
            base = QColor(m.color())   # type: ignore[attr-defined]
            try:
                sg = QRect(self._screen.geometry())
                dpr = self._screen.devicePixelRatio()
            except RuntimeError:
                p.end()
                return  # QScreen was just destroyed before the rebuild ran
            sw, sh = float(sg.width()), float(sg.height())
            depth = m.current_depth(sw, sh)   # type: ignore[attr-defined]
            arm = m.arm_length(sw, sh)        # type: ignore[attr-defined]
            w, h = float(self.width()), float(self.height())
            part = self._part
            if not m.growing and not m.retracting and self.phys is not None and self.screen_phys is not None:  # type: ignore[attr-defined]
                # Static warning: smooth dithered image, rendered once.
                spw, sph = self.screen_phys
                d_px = m.current_depth(float(spw), float(sph))   # type: ignore[attr-defined]
                arm_px = m.arm_length(float(spw), float(sph))   # type: ignore[attr-defined]
                full = cfg.warning_opacity
                key = (part, self.phys, self.screen_phys, base.name(), full, d_px, round(arm_px))
                img = self._glow.get(key, part, self.phys, self.screen_phys, d_px,
                                     base, full, arm_px, dpr)
                p.setOpacity(max(0.0, min(1.0, m.level)))   # type: ignore[attr-defined]
                p.drawImage(QPointF(0, 0), img)
                p.end()
                return
            if part in ("top", "bottom"):
                t = h   # strip thickness == corner square size
                # Edge glow along the whole strip, masked by distance to the side edges.
                _masked_glow(p, 0, 0, w, h, base, alpha, part, depth,
                             True, lambda x: min(x, sw - x), arm)
                # Corner squares: the side glow, masked by distance to this top/bottom edge.
                if part == "top":
                    dist = lambda y: y                     # noqa: E731
                else:
                    dist = lambda y: t - y                 # noqa: E731
                _masked_glow(p, 0, 0, t, h, base, alpha, "left", depth, False, dist, arm)
                _masked_glow(p, w - t, 0, t, h, base, alpha, "right", depth, False, dist, arm)
            else:
                offset = w   # side strips start below the top strip (same thickness)
                _masked_glow(p, 0, 0, w, h, base, alpha, part, depth,
                             False, lambda y: min(offset + y, sh - (offset + y)), arm)
        p.end()


class WarningOverlay(QObject):
    """Pre-break warning: short, soft glowing brackets in the screen corners.

    Own brightness and depth (subtler than the break). Static while shown (no repaints).
    When the break starts it "grows into" the break: the arms extend along the edges
    while depth and brightness move to the break glow values, then it hands over to the
    break effect and disappears.
    """

    FRAME_MS = 16
    GROW_MIN_S = 0.9            # the grow-into-break animation is never shorter than this
    GROW_HANDOVER = 0.65        # fraction of the grow after which the warning fades out
    RETRACT_S = 0.56            # elastic rubber-band overshoot + snap-back duration
    RETRACT_PEAK_K = 0.30       # outward tug peaks at 30% of RETRACT_S
    RETRACT_OVERSHOOT = 0.42    # +42% outward stretch before snapping back into corners

    def __init__(self, config_provider: Callable[[], Config], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._windows: list[_WarnStrip] = []
        self._want_visible = False
        self._effect_screens = config_provider().effect_screens
        self.color_override: Optional[str] = None   # e.g. the short-break color
        self.blink = False          # slow pulse while shown (short breaks)
        self._shown_at = 0.0
        self.level = 0.0            # visibility 0..1
        self.grow = 0.0             # 0 = warning, 1 = break glow (full arms, break depth/alpha)
        self._target = 0.0
        self._growing = False
        self._retracting = False
        self._retract_scale = 1.0
        self._t0 = 0.0
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._step)
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(TOPMOST_MS)
        self._top_timer.timeout.connect(lambda: [w.keep_on_top() for w in self._windows])
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.setInterval(250)
        self._rebuild_timer.timeout.connect(self._finish_rebuild)
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _s: self._on_screens_changed("screenAdded"))
        app.screenRemoved.connect(lambda _s: self._on_screens_changed("screenRemoved"))
        app.primaryScreenChanged.connect(lambda _s: self._on_screens_changed("primaryScreenChanged"))

    def config(self) -> Config:
        return self._config()

    def color(self) -> str:
        return self.color_override or base_color(self._config())

    def set_color(self, color: Optional[str]) -> None:
        if color != self.color_override:
            self.color_override = color
            for w in self._windows:
                w.update()

    @property
    def growing(self) -> bool:
        return self._growing

    @property
    def retracting(self) -> bool:
        return self._retracting

    # --- values read by the strips -------------------------------------------
    def _g(self) -> float:
        return _ease_out(self.grow)

    def current_alpha(self) -> float:
        cfg = self._config()
        a = cfg.warning_opacity + (cfg.overlay_opacity - cfg.warning_opacity) * self._g()
        if self._retracting:
            # Lift brightness slightly during the elastic tug so the motion reads clearly.
            tug = min(1.0, max(0.0, self._retract_scale - 1.0) / self.RETRACT_OVERSHOOT)
            a = min(0.85, a * (1.0 + 0.55 * tug))
        return max(0.0, min(1.0, a)) * self.level

    def current_depth(self, screen_w: float, screen_h: float) -> float:
        cfg = self._config()
        pct = cfg.warning_depth + (cfg.edge_depth - cfg.warning_depth) * self._g()
        base = float(edge_thickness(screen_w, screen_h, EDGE_MIN_PX, pct))
        if self._retracting:
            return max(1.0, base * max(0.05, self._retract_scale))
        return base

    def arm_length(self, screen_w: float, screen_h: float) -> float:
        base = min(screen_w, screen_h) * WARNING_ARM_SHARE
        full = max(screen_w, screen_h) / 2.0 + 1.0
        length = base + (full - base) * self._g()
        if self._retracting:
            return max(0.0, length * max(0.0, self._retract_scale))
        return length

    # --- control -------------------------------------------------------------
    @property
    def visible(self) -> bool:
        return bool(self._windows)

    def _create_windows(self) -> None:
        cfg = self._config()
        self._effect_screens = cfg.effect_screens
        screens = effect_screens(cfg)
        self._windows = [_WarnStrip(self, s, part) for s in screens for part in EDGE_PARTS]
        for w in self._windows:
            w.show_overlay()
        if self._windows:
            self._top_timer.start()

    def _clear_windows(self) -> None:
        self._top_timer.stop()
        for w in self._windows:
            w.hide()
            w.deleteLater()
        self._windows.clear()

    def _finish_rebuild(self) -> None:
        if self._want_visible and not self._windows:
            self._create_windows()

    def _rebuild_windows(self) -> None:
        self._clear_windows()
        if self._want_visible:
            self._create_windows()

    def _on_screens_changed(self, reason: str = "changed") -> None:
        if self._want_visible:
            log.info("Screen layout changed (%s) — warning rebuild scheduled [%s]", reason, describe_screens())
            self._clear_windows()
            self._rebuild_timer.start()

    def show(self, blink: bool = False) -> None:
        if self._growing or self._retracting:
            return
        if not self._want_visible:
            self._shown_at = time.monotonic()
            self.level, self.grow = 0.0, 0.0
            self._retract_scale = 1.0
        self.blink = blink
        self._target = 1.0
        self._want_visible = True
        if not self._windows:
            self._create_windows()
        self._start()

    def hide(self) -> None:
        if self._growing or self._retracting or not self._want_visible:
            return
        self._target = 0.0
        self._start()

    def grow_into_break(self) -> None:
        """Break started: extend along the edges, deepen, brighten, then hand over."""
        if not self._windows:
            return
        self._retracting = False
        self._retract_scale = 1.0
        self._growing = True
        self._t0 = time.monotonic()
        self._start()

    def retract_with_overshoot(self) -> None:
        """Rubber-band dismissal: pull noticeably outward, then snap back into corners."""
        if not self._windows or self._retracting:
            return
        self._growing = False
        self._retracting = True
        self._retract_scale = 1.0
        self.grow = 0.0
        self.level = max(self.level, 0.9)
        self._t0 = time.monotonic()
        self._start()

    def hide_immediately(self) -> None:
        self._timer.stop()
        self._growing = False
        self._retracting = False
        self._retract_scale = 1.0
        self._destroy()

    def refresh(self) -> None:
        if self._want_visible and self._config().effect_screens != self._effect_screens:
            self._rebuild_windows()
            return
        for w in self._windows:
            w.refit()

    def _destroy(self) -> None:
        self._want_visible = False
        self._rebuild_timer.stop()
        self._clear_windows()
        self.level, self.grow, self._target = 0.0, 0.0, 0.0

    def _start(self) -> None:
        if not self._timer.isActive():
            self._last = time.monotonic()
            self._timer.start()

    def _step(self) -> None:
        now = time.monotonic()
        dt, self._last = now - self._last, now
        fade_s = max(0.2, self._config().fade_ms / 1000.0)
        if self._retracting:
            k = min(1.0, (now - self._t0) / self.RETRACT_S)
            pk = self.RETRACT_PEAK_K
            peak = 1.0 + self.RETRACT_OVERSHOOT
            if k <= pk:
                # Phase 1: stretched elastic anticipation outward (+42%).
                u = k / pk
                self._retract_scale = 1.0 + self.RETRACT_OVERSHOOT * (1.0 - (1.0 - u) ** 2.2)
                self.level = 1.0
            else:
                # Phase 2: brisk snap back into the four corners.
                u = (k - pk) / (1.0 - pk)
                self._retract_scale = peak * (1.0 - u ** 2.1)
                self.level = 1.0 if u < 0.45 else max(0.0, 1.0 - _smoothstep((u - 0.45) / 0.55))
            done = k >= 1.0
        elif self._growing:
            dur = max(self.GROW_MIN_S, fade_s)
            k = min(1.0, (now - self._t0) / dur)
            self.grow = k
            h = self.GROW_HANDOVER
            self.level = 1.0 if k < h else 1.0 - _smoothstep((k - h) / (1.0 - h))
            done = k >= 1.0
        elif self.blink and self._target > 0:
            # Slow pulse (1.5 s, like the break blinks; never fully off), faded in.
            t = now - self._shown_at
            fade_in = min(1.0, t / fade_s)
            pulse = 0.35 + 0.65 * math.cos(math.pi * t / BLINK_PERIOD_S) ** 2
            self.level = fade_in * pulse
            done = False
        else:
            if self.level < self._target:
                self.level = min(self._target, self.level + dt / fade_s)
            elif self.level > self._target:
                self.level = max(self._target, self.level - dt / fade_s)
            done = self.level == self._target
        for w in self._windows:
            w.update()
        if done:
            self._timer.stop()
            if self._growing or self._retracting or self._target == 0.0:
                self._growing = False
                self._retracting = False
                self._retract_scale = 1.0
                self._destroy()


class _ToastWindow(QWidget):
    """Compact click-through pill showing e.g. '+10 хв' after a shake postpone."""

    def __init__(self, text: str, accent: str, screen: QScreen, corner: str, exclude_capture: bool) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.NoDropShadowWindowHint
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._text = text
        self._accent = QColor(accent)
        self._opacity = 0.0
        self.setScreen(screen)
        font = QFont("Segoe UI", 14)
        font.setWeight(QFont.Weight.DemiBold)
        self._font = font
        fm = QFontMetrics(font)
        w = max(92, fm.horizontalAdvance(text) + 36)
        h = max(40, fm.height() + 18)
        self.resize(w, h)
        ag = screen.availableGeometry()
        pad = 24
        x = ag.x() + ag.width() - w - pad if corner.endswith("right") else ag.x() + pad
        y = ag.y() + pad if corner.startswith("top") else ag.y() + ag.height() - h - pad
        self.move(x, y)
        self.show()
        hwnd = int(self.winId())
        win32.apply_overlay_styles(hwnd, click_through=True)
        win32.set_capture_exclusion(hwnd, exclude_capture)

    def set_level(self, level: float) -> None:
        self._opacity = max(0.0, min(1.0, level))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self._opacity <= 0.005:
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self._opacity)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        grad = QLinearGradient(0.0, 0.0, float(self.width()), float(self.height()))
        grad.setColorAt(0.0, QColor("#252A33"))
        grad.setColorAt(1.0, QColor("#181B21"))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(_with_alpha(self._accent, 0.85), 1.6))
        p.drawRoundedRect(r, r.height() / 2.0, r.height() / 2.0)
        p.setFont(self._font)
        p.setPen(QColor("#FFF6E5"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class PostponeToast(QObject):
    """Short transient '+N min' badge confirming a mouse-shake postpone."""

    FADE_IN_S = 0.16
    HOLD_S = 1.25
    FADE_OUT_S = 0.38

    def __init__(self, config_provider: Callable[[], Config], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._win: Optional[_ToastWindow] = None
        self._t0 = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)

    def show_minutes(self, minutes: int, accent: str, corner: Optional[str] = None) -> None:
        self.hide_immediately()
        cfg = self._config()
        scr = hud_screen(cfg)
        if scr is None:
            return
        text = tr("toast.postponed", m=minutes)
        # Use the clicked HUD corner when passed; default to bottom_right otherwise.
        self._win = _ToastWindow(text, accent, scr, corner or "bottom_right", cfg.exclude_from_capture)
        self._t0 = time.monotonic()
        self._timer.start()

    def hide_immediately(self) -> None:
        self._timer.stop()
        if self._win is not None:
            self._win.hide()
            self._win.deleteLater()
            self._win = None

    def _step(self) -> None:
        if self._win is None:
            self._timer.stop()
            return
        t = time.monotonic() - self._t0
        if t < self.FADE_IN_S:
            level = _smoothstep(t / self.FADE_IN_S)
        elif t < self.FADE_IN_S + self.HOLD_S:
            level = 1.0
        elif t < self.FADE_IN_S + self.HOLD_S + self.FADE_OUT_S:
            level = 1.0 - _smoothstep((t - self.FADE_IN_S - self.HOLD_S) / self.FADE_OUT_S)
        else:
            self.hide_immediately()
            return
        self._win.set_level(level)


class OverlayManager(QObject):
    """Owns the overlay windows and drives fade + animation.

    Windows exist only while an effect is visible; they are destroyed after the
    fade-out, so nothing sits on top of games between breaks.
    """

    FRAME_MS = 16
    end_requested = pyqtSignal()       # "End break" clicked on the HUD
    postpone_requested = pyqtSignal()  # "+N min" clicked on the HUD
    released = pyqtSignal()        # large overlay windows were destroyed (memory can be trimmed)

    def __init__(
        self,
        config_provider: Callable[[], Config],
        progress_provider: Callable[[], float],
        remaining_provider: Callable[[], float],
        parent: QObject | None = None,
        *,
        corner_provider: Optional[Callable[[], str]] = None,
        color_provider: Optional[Callable[[], str]] = None,
        style_provider: Optional[Callable[[], Optional[str]]] = None,
        since_break_provider: Optional[Callable[[], tuple[float, int]]] = None,
    ) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._progress = progress_provider
        self._remaining = remaining_provider
        self._corner_provider = corner_provider
        self._color_provider = color_provider
        self._style_provider = style_provider
        self._since_break_provider = since_break_provider
        self._windows: list[_OverlayBase] = []
        self._spec: tuple = (None, False, False)
        self._want_visible = False
        self._linear = 0.0          # linear fade parameter 0..1
        self._target = 0.0
        self.intensity = 0.0        # eased value read by windows
        self.t = 0.0                # running animation clock (seconds)
        self._last_step = 0.0
        self._ambient_t0 = 0.0      # when the current break's ambient effect started
        self._ambient_level = 1.0
        self._ambient_phase = ANIM
        self._ambient_dropped = False   # ambient windows destroyed after once/blink
        self.art_seed = 0               # frost / roots pattern of the current break
        self.start_corner = "top_left"  # per-break random starting corner
        self.rand_dir_flip = False      # per-break random direction flip
        self._finale_t0: Optional[float] = None   # "well done" ending is running
        self._finale_from = 1.0
        self._hover_since: Optional[float] = None
        self._hover_need = HOVER_OPEN_S
        self._away_since: Optional[float] = None
        self._last_hover_poll = 0.0
        self._last_fs_reason: Optional[str] = "?"
        self._animate = True
        self.fullscreen_monitor: Optional[tuple[int, int, int, int]] = None
        self._hud_screen: Optional[QScreen] = None
        # While visible: keep above fullscreen games after Alt+Tab, and follow a
        # fullscreen app hiding / revealing the taskbar.
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(TOPMOST_MS)
        self._top_timer.timeout.connect(self._keep_on_top)
        self._layout_timer = QTimer(self)
        self._layout_timer.setInterval(LAYOUT_CHECK_MS)
        self._layout_timer.timeout.connect(self._check_layout)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._step)
        self._rebuild_timer = QTimer(self)
        self._rebuild_timer.setSingleShot(True)
        self._rebuild_timer.setInterval(250)
        self._rebuild_timer.timeout.connect(self._finish_rebuild)

        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _s: self._on_screens_changed("screenAdded"))
        app.screenRemoved.connect(lambda _s: self._on_screens_changed("screenRemoved"))
        app.primaryScreenChanged.connect(lambda _s: self._on_screens_changed("primaryScreenChanged"))

    def config(self) -> Config:
        return self._config()

    def corner(self) -> str:
        return self._corner_provider() if self._corner_provider else base_corner(self._config())

    def accent_color(self) -> str:
        return self._color_provider() if self._color_provider else base_color(self._config())

    def since_break(self) -> tuple[float, int]:
        return self._since_break_provider() if self._since_break_provider else (0.0, 0)

    def progress(self) -> float:
        return max(0.0, min(1.0, self._progress()))

    def remaining(self) -> float:
        return max(0.0, self._remaining())

    def ambient_elapsed(self) -> float:
        """Seconds elapsed since the current break/preview ambient started."""
        if self._ambient_t0 <= 0.0:
            return 0.0
        return max(0.0, time.monotonic() - self._ambient_t0)

    # --- ambient once/blink --------------------------------------------------
    def _ambient_style(self) -> str:
        if self._style_provider is not None:
            override = self._style_provider()
            if override is not None:
                return override
        mode = self._spec[0]
        if mode in ("edge_glow", "warm_dim"):
            return "steady"
        return "steady"

    def ambient_animating(self) -> bool:
        if self._finale_t0 is not None:
            return True
        return self._ambient_style() != "steady" and self._ambient_phase == ANIM

    def finale_k(self) -> Optional[float]:
        """0..1 through the finale, or None when no finale is running."""
        if self._finale_t0 is None:
            return None
        return max(0.0, min(1.0, (time.monotonic() - self._finale_t0) / FINALE_S))

    def hud_intensity(self) -> float:
        """The panel and bar stay during the first half of the finale (check mark)."""
        k = self.finale_k()
        if k is None:
            return self.intensity
        return self.intensity * (1.0 - _smoothstep((k - 0.55) / 0.35))

    def ambient_level(self) -> float:
        """Opacity factor for ambient windows. Steady: the shared fade. Once/blink:
        their own envelope, still faded out together with the HUD when a break ends."""
        k = self.finale_k()
        if k is not None:
            return finale_envelope(k, self._finale_from)
        if self._ambient_style() == "steady":
            return self.intensity
        level = self._ambient_level
        return level if self._target > 0 else level * self.intensity

    def _update_ambient(self, now: float) -> None:
        if self._target <= 0 or self._finale_t0 is not None:
            return  # freeze envelope while fading out so blinking never pulses upward
        cfg = self._config()
        level, phase = ambient_envelope(
            self._ambient_style(), now - self._ambient_t0,
            max(0.05, cfg.fade_ms / 1000.0), cfg.blink_count,
        )
        self._ambient_level, self._ambient_phase = level, phase
        if phase == DONE and not self._ambient_dropped:
            self._drop_ambient()

    def _drop_ambient(self) -> None:
        """Once/blink done: remove the full-screen windows, keep the small HUD."""
        keep = []
        for w in self._windows:
            if isinstance(w, AmbientWindow):
                w.hide()
                w.deleteLater()
            else:
                keep.append(w)
        self._windows = keep
        self._ambient_dropped = True
        log.info("Ambient effect finished — full-screen overlay removed")
        self.released.emit()

    # --- interactive HUD -----------------------------------------------------
    def bar_visible(self) -> bool:
        return bool(self._spec[1])

    def request_action(self, name: str) -> None:
        if self._target <= 0 or self._finale_t0 is not None:   # ignore clicks while the HUD is already fading out
            return
        sig = self.end_requested if name == "end" else self.postpone_requested
        QTimer.singleShot(0, sig.emit)

    def _hud(self) -> Optional[CountdownWindow]:
        return next((w for w in self._windows if isinstance(w, CountdownWindow)), None)

    def _fullscreen_wait(self) -> float:
        """Hover time needed to open the HUD; logs why a fullscreen app was assumed."""
        reason = win32.foreground_fullscreen_reason()
        if reason != self._last_fs_reason:
            log.info("HUD hover: %s", f"fullscreen ({reason}) — slow open" if reason else "normal window — quick open")
            self._last_fs_reason = reason
        return HOVER_OPEN_FULLSCREEN_S if reason else HOVER_OPEN_S

    def _update_hud(self, now: float, dt: float) -> bool:
        """Hover detection + open/close animation. Returns True while the HUD needs
        per-frame repaints (animating, or the fullscreen "charging" line is filling)."""
        hud = self._hud()
        if hud is None:
            return False
        if self._target <= 0 or self._finale_t0 is not None:
            hud.charge = None
            return False
        if (self.remaining() >= 3600) != hud._long_countdown:
            hud.fit()
        cfg = self._config()
        hovering = self._hover_since is not None
        poll_s = (HOVER_POLL_ACTIVE_MS if hovering or hud.expanded else HOVER_POLL_MS) / 1000.0
        if now - self._last_hover_poll >= poll_s:
            self._last_hover_poll = now
            if not cfg.countdown_clickable:
                self._hover_since = None
                hud.charge = None
                hud.set_expanded(False)
            else:
                cp = win32.cursor_pos_phys()
                wr = win32.window_rect_phys(hud._hwnd) if hud._hwnd else None
                if cp is not None and wr is not None and wr[2] > wr[0] and wr[3] > wr[1]:
                    # Compute in physical pixels mapped back to the window's logical rect:
                    # stays accurate on mixed-DPI monitors with negative coordinates.
                    pos = QPointF(
                        (cp[0] - wr[0]) * hud.width() / (wr[2] - wr[0]),
                        (cp[1] - wr[1]) * hud.height() / (wr[3] - wr[1]),
                    )
                else:
                    origin = hud.mapToGlobal(QPoint(0, 0))
                    pos = QPointF(QCursor.pos() - origin)
                if not hud.expanded:
                    if hud.compact_rect().contains(pos):
                        if self._hover_since is None:
                            self._hover_since = now
                            self._hover_need = self._fullscreen_wait()
                        waited = now - self._hover_since
                        slow = self._hover_need > HOVER_OPEN_S
                        hud.charge = min(1.0, waited / self._hover_need) if slow else None
                        if waited >= self._hover_need:
                            hud.charge = None
                            hud.set_expanded(True)
                            self._away_since = None
                    else:
                        self._hover_since = None
                        hud.charge = None
                else:
                    pad = HOVER_PAD
                    inside = hud.pill_rect().adjusted(-pad, -pad, pad, pad).contains(pos)
                    if inside:
                        self._away_since = None
                    else:
                        if self._away_since is None:
                            self._away_since = now
                        if now - self._away_since >= HOVER_CLOSE_S:
                            hud.set_expanded(False)
                            self._hover_since = None
        animating = hud.step_animation(dt, self._animate)
        return animating or hud.charge is not None

    # --- public --------------------------------------------------------------
    def show(self, ambient: Optional[str], top_bar: bool, countdown: bool) -> None:
        spec = (ambient, top_bar, countdown)
        if self._windows and (spec != self._spec or self._ambient_dropped):
            self._destroy_windows()
            self._linear = self.intensity = 0.0
        self._spec = spec
        self._finale_t0 = None
        self._target = 1.0
        self._want_visible = True
        self._ambient_t0 = time.monotonic()
        self._ambient_level, self._ambient_phase, self._ambient_dropped = 0.0, ANIM, False
        self.art_seed = random.randrange(1 << 30)
        self.start_corner = random.choice(HUD_CORNERS)
        self.rand_dir_flip = random.choice((False, True))
        self._hover_since = self._away_since = None
        self._animate = win32.animations_enabled()
        if not self._windows:
            self._hud_screen = hud_screen(self._config())   # fixed for this break
            self._create_windows()
        self._start_animation()

    def hide(self, finale: bool = False) -> None:
        """finale=True: the break ran to its end — play the short "well done" ending
        (FINALE_S) instead of the plain fade-out."""
        hud = self._hud()
        if hud is not None:
            hud.set_interactive(False)   # no clicks while fading out; the look stays as is
        if (finale and self._windows and self._target > 0 and self._finale_t0 is None
                and self._spec[0] and self._animate and self._linear >= 1.0):
            self._finale_from = self.ambient_level()
            self._finale_t0 = time.monotonic()
            if self._ambient_dropped:          # once-style Warm Dim: bring the layer back
                self._ambient_dropped = False
                self._windows = self._make_ambient_windows() + self._windows
            log.info("Break finale")
            self._start_animation()
            return
        self._finale_t0 = None
        self._target = 0.0
        if self._windows:
            self._start_animation()

    def hide_immediately(self) -> None:
        self._timer.stop()
        self._rebuild_timer.stop()
        self._finale_t0 = None
        self._want_visible = False
        self._linear = self._target = self.intensity = 0.0
        self._destroy_windows()

    def refresh(self) -> None:
        """Re-apply native flags / re-measure after a settings change, and repaint."""
        for w in self._windows:
            if isinstance(w, CountdownWindow):
                w.fit()
            else:
                w.refit()      # e.g. a new glow depth changes the strip size
            w.update()

    # ---------------------------------------------------------------- private
    def _create_windows(self) -> None:
        ambient, top_bar, countdown = self._spec
        cfg = self._config()
        self.fullscreen_monitor = win32.fullscreen_monitor_rect()
        hud = self._hud_screen if self._hud_screen is not None else hud_screen(cfg)
        created: list[_OverlayBase] = []
        if ambient and not self._ambient_dropped:
            created += self._make_ambient_windows(show=False)
        # Created last → sit above the ambient layer in the topmost band.
        if top_bar and hud is not None:
            created.append(TopBarWindow(self, hud))
        if countdown and hud is not None:
            created.append(CountdownWindow(self, hud))
        for w in created:
            w.show_overlay()
        self._windows = created
        if created:
            self._top_timer.start()
            self._layout_timer.start()

    def _make_ambient_windows(self, show: bool = True) -> list[_OverlayBase]:
        ambient = self._spec[0]
        if not ambient:
            return []
        parts = EDGE_PARTS if ambient == "edge_glow" else ("full",)
        made: list[_OverlayBase] = [AmbientWindow(self, s, ambient, part)
                                    for s in effect_screens(self._config()) for part in parts]
        if show:
            for w in made:
                w.show_overlay()
        return made

    def _keep_on_top(self) -> None:
        for w in self._windows:
            w.keep_on_top()

    def _check_layout(self) -> None:
        """Taskbar hidden by a fullscreen app (or back again) → move the countdown."""
        mon = win32.fullscreen_monitor_rect()
        if mon != self.fullscreen_monitor:
            self.fullscreen_monitor = mon
            for w in self._windows:
                if isinstance(w, CountdownWindow):
                    w.refit()

    def _destroy_windows(self) -> None:
        self._top_timer.stop()
        self._layout_timer.stop()
        for w in self._windows:
            w.hide()
            w.deleteLater()
        self._windows.clear()

    def _on_screens_changed(self, reason: str = "changed") -> None:
        if self._finale_t0 is not None:      # no point rebuilding a 2-second ending
            self._finale_t0 = None
            self._target = 0.0
        if self._windows or self._want_visible:
            log.info("Screen layout changed (%s) — overlay rebuild scheduled [%s]", reason, describe_screens())
            self._destroy_windows()
            self._hud_screen = None          # the chosen screen may be gone
            self._rebuild_timer.start()

    def _finish_rebuild(self) -> None:
        if not self._want_visible or self._target <= 0:
            self._want_visible = False
            self._timer.stop()
            self.released.emit()
            return
        if not self._windows:
            self._create_windows()
            log.info("Overlays rebuilt (%d windows)", len(self._windows))
            if self._windows and not self._timer.isActive():
                self._start_animation()

    def _start_animation(self) -> None:
        if not self._timer.isActive():
            self._last_step = time.monotonic()
            self._timer.setInterval(self.FRAME_MS)
            self._timer.start()

    def _step(self) -> None:
        now = time.monotonic()
        dt = now - self._last_step
        self._last_step = now
        self.t += dt
        fade_s = max(0.05, self._config().fade_ms / 1000.0)

        if self._linear < self._target:
            self._linear = min(self._target, self._linear + dt / fade_s)
        elif self._linear > self._target:
            self._linear = max(self._target, self._linear - dt / fade_s)
        self.intensity = _smoothstep(self._linear)
        self._update_ambient(now)
        hud_busy = self._update_hud(now, dt)

        if self._finale_t0 is not None:
            if now - self._finale_t0 >= FINALE_S:     # finale over: everything is already invisible
                self._finale_t0 = None
                self._linear = self._target = self.intensity = 0.0
                self._timer.stop()
                self._rebuild_timer.stop()
                self._want_visible = False
                self._destroy_windows()
                self.released.emit()
                return
            for w in self._windows:
                w.update()
                w.last_paint = now
            self._timer.setInterval(max(self.FRAME_MS, 1000 // AMBIENT_ANIM_FPS))
            return

        if self._linear != self._target:           # fading: repaint everything at ~60 FPS
            for w in self._windows:
                w.update()
                w.last_paint = now
            self._timer.setInterval(self.FRAME_MS)
            return

        if self._target == 0.0:                    # fade-out finished
            self._timer.stop()
            self._rebuild_timer.stop()
            self._want_visible = False
            self._destroy_windows()
            self.released.emit()
            return

        self._steady(now, hud_busy)

    def _steady(self, now: float, hud_busy: bool = False) -> None:
        """Faded in: repaint each window only as often as its content changes."""
        fps = [w.steady_fps for w in self._windows if w.steady_fps]
        for w in self._windows:
            if w.steady_fps:
                if now - w.last_paint >= 0.9 / w.steady_fps:
                    w.update()
                    w.last_paint = now
            elif w.dynamic:
                key = w.refresh_key()
                if key != w.last_key:
                    w.last_key = key
                    w.update()
        if hud_busy:
            hud = self._hud()
            if hud is not None:
                hud.update()
            self._timer.setInterval(self.FRAME_MS)
        elif fps:
            self._timer.setInterval(max(16, int(1000 / max(fps))))
        elif any(w.dynamic for w in self._windows):
            hud = self._hud()
            active = self._hover_since is not None or (hud is not None and hud.expanded)
            self._timer.setInterval(HOVER_POLL_ACTIVE_MS if active else HOVER_POLL_MS)
        else:
            self._timer.stop()   # static layer (e.g. Warm Dim only): nothing left to animate
