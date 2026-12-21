"""Smooth, dithered edge-glow images (no external libraries).

Why this exists: a soft glow at 20–30% opacity has only ~50–75 distinct 8-bit alpha
levels over 100–400 px, so a plain gradient shows visible steps ("banding"), and the
old 3-stop linear gradient added visible creases where its slope changed. Here

  * the falloff is a smooth curve without kinks (glow_profile), and
  * every pixel is quantized with a 4×4 ordered (Bayer) dither, which turns the steps
    into an invisible fine texture.

The image is rendered once per size/color/opacity at full strength and cached; the
caller only changes the paint opacity for fades and breathing, which keeps the dither.

Coordinates are PHYSICAL pixels (the overlay windows are snapped to physical pixels).
Strip layout matches overlays.strip_geometry(): top/bottom span the full screen width
and contain the corner squares; left/right fill the space between them.
"""
from __future__ import annotations

import math
from typing import Callable, Optional

# 4×4 Bayer matrix → thresholds in [0, 1)
_BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
_THRESH = tuple(tuple((v + 0.5) / 16.0 for v in row) for row in _BAYER)


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def glow_profile(t: float) -> float:
    """Brightness at relative depth t (0 = screen edge, 1 = inner end of the glow).
    Smooth everywhere (no creases) and reaches exactly 0 at t = 1."""
    if t >= 1.0:
        return 0.0
    if t <= 0.0:
        return 1.0
    return (1.0 - _smoothstep(t)) ** 1.6


def arm_mask(dist: float, arm: Optional[float]) -> float:
    """Pre-break 'brackets': 1 at the screen corner, 0 at `arm` px along the edge."""
    if arm is None:
        return 1.0
    return 1.0 - _smoothstep(dist / max(1.0, arm))


def _lut(rgb: tuple[int, int, int]) -> list[bytes]:
    """Premultiplied ARGB32 pixel (little-endian B, G, R, A) for every alpha 0..255."""
    r, g, b = rgb
    return [bytes(((b * a + 127) // 255, (g * a + 127) // 255, (r * a + 127) // 255, a))
            for a in range(256)]


def _q(v: float, x: int, y: int) -> int:
    """Dithered 8-bit level of v in [0, 1]."""
    q = int(v * 255.0 + _THRESH[y & 3][x & 3])
    return 255 if q > 255 else (0 if q < 0 else q)


def _pattern_row(lut: list[bytes], v: float, x0: int, n: int, y: int) -> bytes:
    """n pixels of constant value v starting at column x0: the dither repeats every 4."""
    if n <= 0:
        return b""
    chunk = b"".join(lut[_q(v, x0 + k, y)] for k in range(4))
    reps, rest = divmod(n, 4)
    return chunk * reps + chunk[: 4 * rest]


def render_strip(part: str, w: int, h: int, screen_w: int, screen_h: int,
                 depth: float, rgb: tuple[int, int, int], alpha: float,
                 arm: Optional[float] = None) -> bytes:
    """Pixels (premultiplied ARGB32, w×h, stride 4·w) of one edge strip.

    alpha — peak opacity at the screen edge (0..1); depth — glow depth in px;
    arm — None for the full break glow, or the bracket arm length for the warning.
    """
    lut = _lut(rgb)
    depth = max(1.0, float(depth))
    alpha = max(0.0, min(1.0, alpha))

    def f(d: float) -> float:            # glow from one edge at distance d
        return alpha * glow_profile(d / depth)

    rows: list[bytes] = []
    if part in ("top", "bottom"):
        t = h                             # strip thickness = corner square size
        # Columns that need per-pixel work: the corners, plus the arms of the warning.
        edge_cols = max(t, int(math.ceil(arm)) if arm is not None else 0)
        edge_cols = min(edge_cols, w // 2)
        # Per-column values depend only on the distance d to the nearer side edge, so
        # they are computed once and reused for every row and for both corners.
        side_f = [f(d) if d < t else 0.0 for d in range(edge_cols)]
        main_m = [arm_mask(d, arm) for d in range(edge_cols)]
        for y in range(h):
            e = y if part == "top" else h - 1 - y         # distance to the screen edge
            fe = f(e)
            m_side = arm_mask(e, arm)                      # side glow is masked along y
            th = _THRESH[y & 3]
            vals = [1.0 - (1.0 - fe * mm) * (1.0 - sf * m_side) for mm, sf in zip(main_m, side_f)]
            left = [0] * edge_cols
            right = [0] * edge_cols
            for d, v in enumerate(vals):
                base = v * 255.0
                q = int(base + th[d & 3])
                left[d] = 255 if q > 255 else q
                xr = w - 1 - d
                q = int(base + th[xr & 3])
                right[d] = 255 if q > 255 else q
            right.reverse()
            middle_v = fe if arm is None else 0.0
            rows.append(b"".join([lut[q] for q in left])
                        + _pattern_row(lut, middle_v, edge_cols, w - 2 * edge_cols, y)
                        + b"".join([lut[q] for q in right]))
        return b"".join(rows)

    # left / right: thickness w, starting below the top strip (offset = thickness)
    t = w
    if arm is None:
        # Every row has the same values (they depend only on x) → 4 dithered variants.
        variants = []
        for y in range(4):
            px = []
            for x in range(w):
                d = x if part == "left" else w - 1 - x
                px.append(lut[_q(f(d), x, y)])
            variants.append(b"".join(px))
        return b"".join(variants[y & 3] for y in range(h))
    empty = bytes(4 * w)
    for y in range(h):
        along = min(t + y, screen_h - 1 - (t + y))       # distance to top/bottom edge
        m = arm_mask(along, arm)
        if m <= 0.0:
            rows.append(empty)
            continue
        px = []
        for x in range(w):
            d = x if part == "left" else w - 1 - x
            px.append(lut[_q(f(d) * m, x, y)])
        rows.append(b"".join(px))
    return b"".join(rows)


def gradient_stops(alpha: float, steps: int = 16) -> list[tuple[float, float]]:
    """(position, opacity) stops of the same smooth curve, for QLinearGradient
    fallbacks used while something is animating every frame."""
    return [(i / steps, alpha * glow_profile(i / steps)) for i in range(steps + 1)]


class GlowCache:
    """Keeps the last rendered image per window; re-renders only when its key changes."""

    def __init__(self, make: Callable[..., object]) -> None:
        self._make = make
        self._key: object = None
        self._img: object = None

    def get(self, key: object, *args):
        if key != self._key or self._img is None:
            self._img = self._make(*args)
            self._key = key
        return self._img

    def clear(self) -> None:
        self._key = self._img = None
