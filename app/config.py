"""User preferences: dataclass + validated, migrated JSON persistence (no Qt imports)."""
from __future__ import annotations

import json
import logging
import math
import os
import datetime as _dt
import re
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Optional

from .i18n import LANGUAGES, detect_language
from .keys import normalize_hotkey

log = logging.getLogger(__name__)

CONFIG_VERSION = 3

ROTATION_PERIODS = ("break", "session", "day", "week")
# Synthesized sounds. The calm ones (second line) are the default rotation.
NOTIFY_SOUND_IDS = ("chime", "soft_bell", "marimba", "kalimba", "glass")
CALM_SOUND_IDS = ("singing_bowl", "warm_pad", "wind_chimes", "harp", "ocean")
BUILTIN_SOUND_IDS = CALM_SOUND_IDS + NOTIFY_SOUND_IDS
SOUND_IDS = BUILTIN_SOUND_IDS + ("custom",)
HUD_CORNERS = ("bottom_right", "bottom_left", "top_right", "top_left")
# How a non-animated ambient effect is shown during a break.
AMBIENT_STYLES = ("steady", "blink_stay", "once")
# Every break effect, grouped by character (the order shown in Settings). Each id
# is an Edge Glow style, except "warm_dim" (full-screen tint). Every ticked effect
# has the same chance in the rotation.
EFFECT_GROUPS = (
    ("calm", ("steady", "blink_stay", "once", "vignette")),
    ("timer", ("perimeter", "enso", "warmup", "hourglass", "sunset", "candle")),
    ("motion", ("runner", "wave", "pendulum", "corners", "spinner", "speed_lines", "twins", "eye_path")),
    ("rhythm", ("breathing", "tide", "heartbeat")),
    ("atmosphere", ("aurora", "prism", "sparkles", "fireflies", "lanterns", "ripple")),
    ("art", ("frost", "fire", "roots", "mist")),
    ("fullscreen", ("warm_dim",)),
)
EFFECTS = tuple(e for _group, ids in EFFECT_GROUPS for e in ids)
EDGE_STYLES = tuple(e for e in EFFECTS if e != "warm_dim")
# How noticeable each effect is. Not used yet; reserved for a future "escalation"
# feature that picks stronger effects after skipped breaks.
EFFECT_INTENSITY = {
    **{e: "soft" for e in ("steady", "once", "vignette", "prism", "breathing", "tide",
                           "eye_path", "sunset", "candle", "fireflies", "lanterns", "mist")},
    **{e: "medium" for e in ("blink_stay", "perimeter", "enso", "hourglass", "runner", "twins", "wave", "pendulum",
                             "corners", "spinner", "aurora", "sparkles", "speed_lines", "ripple",
                             "frost", "roots")},
    **{e: "strong" for e in ("warmup", "heartbeat", "fire", "warm_dim")},
}
DEFAULT_EFFECT = "aurora"
DEFAULT_COLORS = (
    "#2EC4B6",  # teal
    "#4C9AFF",  # blue
    "#9B7BFF",  # violet
    "#FFB347",  # amber
    "#FF8C42",  # orange
    "#E5616B",  # coral
    "#5FD068",  # green
)
MAX_EDGE_DEPTH = 30                           # % of the shorter screen side
WARNING_PRESETS = (0, 15, 30, 60, 120)        # seconds; 0 = off
MICRO_STYLES = ("blink", "steady")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


_SPEED_OPT = {"key": "speed", "type": "float", "default": 1.0, "min": 0.5, "max": 2.0, "step": 0.1, "label": "eopt.speed"}
_DIR_CW_OPT = {"key": "direction", "type": "choice", "default": "random", "choices": ("random", "cw", "ccw"), "label": "eopt.direction"}
_DIR_VERT_OPT = {"key": "direction", "type": "choice", "default": "random", "choices": ("random", "down", "up"), "label": "eopt.direction"}
_START_CORNER_OPT = {
    "key": "start_corner",
    "type": "choice",
    "default": "random",
    "choices": ("random", "top_left", "top_right", "bottom_right", "bottom_left"),
    "label": "eopt.start_corner",
    "prefix": "eopt.corner",
}
_USE_ACCENT_OPT = {"key": "use_accent", "type": "bool", "default": False, "label": "eopt.use_accent"}
_EYE_DWELL_OPT = {"key": "dwell_s", "type": "float", "default": 1.4, "min": 0.5, "max": 4.0, "step": 0.1, "label": "eopt.dwell_s"}

# Declarative per-effect customization schema (single source of truth for validation,
# rendering and the compact EffectOptionsDialog popup).
EFFECT_OPTIONS_SCHEMA: dict[str, tuple[dict[str, Any], ...]] = {
    "perimeter": (_DIR_CW_OPT, _START_CORNER_OPT),
    "enso": (_DIR_CW_OPT, _START_CORNER_OPT),
    "runner": (_SPEED_OPT, _DIR_CW_OPT, _START_CORNER_OPT),
    "twins": (_SPEED_OPT,),
    "candle": (_SPEED_OPT,),
    "spinner": (_SPEED_OPT, _DIR_CW_OPT),
    "wave": (_SPEED_OPT, _DIR_VERT_OPT),
    "pendulum": (_SPEED_OPT,),
    "corners": (_SPEED_OPT,),
    "eye_path": (_SPEED_OPT, _DIR_CW_OPT, _START_CORNER_OPT, _EYE_DWELL_OPT),
    "breathing": (_SPEED_OPT,),
    "tide": (_SPEED_OPT,),
    "heartbeat": (_SPEED_OPT,),
    "aurora": (_SPEED_OPT,),
    "prism": (_SPEED_OPT,),
    "sparkles": (_SPEED_OPT,),
    "fireflies": (_SPEED_OPT,),
    "lanterns": (_SPEED_OPT,),
    "speed_lines": (_SPEED_OPT,),
    "ripple": (_SPEED_OPT,),
    "fire": (_SPEED_OPT, _USE_ACCENT_OPT),
    "mist": (_SPEED_OPT,),
}


def validate_effect_options(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate `effect_options` against EFFECT_OPTIONS_SCHEMA, dropping defaults."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for eid, opts in raw.items():
        schema = EFFECT_OPTIONS_SCHEMA.get(eid)
        if not schema or not isinstance(opts, dict):
            continue
        cleaned: dict[str, Any] = {}
        for spec in schema:
            k = spec["key"]
            if k not in opts:
                continue
            val = opts[k]
            default = spec["default"]
            if spec["type"] == "float":
                try:
                    num = round(_clamp(float(val), spec["min"], spec["max"]), 2)
                except (TypeError, ValueError):
                    continue
                if abs(num - float(default)) > 1e-6:
                    cleaned[k] = num
            elif spec["type"] == "choice":
                if val in spec["choices"] and val != default:
                    cleaned[k] = val
            elif spec["type"] == "bool":
                b = bool(val)
                if b != bool(default):
                    cleaned[k] = b
        if cleaned:
            out[eid] = cleaned
    return out


def effect_option(cfg: "Config", effect_id: str, key: str, default: Any = None) -> Any:
    """Return the configured option for `effect_id`, falling back to its schema default."""
    opts = cfg.effect_options.get(effect_id)
    if isinstance(opts, dict) and key in opts:
        return opts[key]
    for spec in EFFECT_OPTIONS_SCHEMA.get(effect_id, ()):
        if spec["key"] == key:
            return spec["default"]
    return default


def parse_csv(text: str) -> list[str]:
    """Split a comma-separated config string into non-empty unique tokens (preserving order)."""
    seen: set[str] = set()
    out: list[str] = []
    for part in (text or "").split(","):
        item = part.strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def join_csv(items: list[str] | tuple[str, ...]) -> str:
    return ",".join(dict.fromkeys(s.strip() for s in items if s.strip()))


@dataclass
class Config:
    config_version: int = CONFIG_VERSION
    language: str = field(default_factory=detect_language)   # "uk" | "en"
    first_run_done: bool = False

    # Timer
    work_minutes: float = 60.0
    break_minutes: float = 5.0
    # 10 min: a glance at the phone or a short chat must not reset the cycle.
    idle_reset_minutes: float = 10.0
    # Quiet corners before a break (seconds, 0 = off). They stay on for the whole
    # warning time and grow into the break effect when the break starts.
    warning_seconds: int = 30
    # The warning has its own, subtler look; at break start it grows into the break glow.
    warning_opacity: float = 0.18
    warning_depth: int = 10                # % of the shorter screen side
    shake_to_postpone: bool = True         # shake mouse left-right during warning to postpone
    # Postpone used by the HUD button and the postpone hotkey.
    postpone_minutes: int = 10
    # Working hours: outside them (or on days off) the app stays silent.
    quiet_hours_enabled: bool = False
    work_start: str = "09:00"
    work_end: str = "18:00"
    work_days: str = "12345"            # ISO weekdays, 1 = Monday … 7 = Sunday
    # Keep counting while input is idle but a fullscreen video is playing.
    media_keeps_timer: bool = True
    # Strict check: additionally require the "keep display on" request that video
    # players set. Turn off if the timer resets during fullscreen video anyway.
    media_require_wake_lock: bool = True
    # Calls: any app using the microphone or camera keeps the timer counting (talking
    # without touching the PC is screen time). Chimes are muted only while a meeting
    # app (Teams, Zoom, Webex, a browser…) uses it — Discord & co. are not muted.
    call_keeps_timer: bool = True
    call_mutes_sound: bool = True
    # Short breaks (off by default): every N minutes of work, a quiet corner glow for
    # a few seconds in its own color, steady or blinking. No sound, no countdown.
    micro_enabled: bool = False
    micro_every_minutes: int = 20
    micro_seconds: int = 20
    micro_style: str = "blink"            # "blink" | "steady"
    micro_color: str = "#B48CFF"

    # Visuals. Every choice below works the same way: `*_rotate` on = alternate
    # between all items except the ones in `*_skip`, off = always `*_fixed`.
    # Storing what is switched OFF means a newly added effect, color or sound joins
    # the rotation automatically, and a removed one simply disappears — no config
    # migration needed. The skip list is kept while rotation is off.
    visuals_enabled: bool = True          # off = Audio Only
    effect_rotate: bool = True
    effect_fixed: str = DEFAULT_EFFECT
    effect_skip: str = ""
    effect_options: dict[str, dict[str, Any]] = field(default_factory=dict)
    color_rotate: bool = True
    color_fixed: str = "#FFB347"
    color_skip: str = ""
    colors_custom: str = ""               # extra user-added #RRGGBB colors
    corner_rotate: bool = True            # where the break control panel appears
    corner_fixed: str = "bottom_right"
    corner_skip: str = ""
    rotation_period: str = "break"        # "break" | "session" | "day" | "week"

    overlay_opacity: float = 0.35
    # Depth of the edge glow in % of the shorter screen side. Deeper glow = more
    # pixels = more memory and repaint work while shown.
    edge_depth: int = 15
    bar_opacity: float = 0.85
    top_bar_height: int = 5
    dim_color: str = "#1A0F00"
    dim_opacity: float = 0.30
    fade_ms: int = 1200
    blink_count: int = 3

    # Break panel (time left + "+N min" / "Skip" buttons) and progress bar
    show_top_bar: bool = True          # remaining-time bar, follows the panel's corner edge
    show_countdown: bool = True        # the break panel in a screen corner
    hud_in_audio_only: bool = False    # Audio Only keeps the screen untouched unless enabled
    # Multi-monitor: where the bar + panel go ("primary", "cursor" = the screen with
    # the mouse when the break starts, or a QScreen name), and whether the effect
    # covers all screens or only that one.
    hud_screen: str = "cursor"
    effect_screens: str = "all"        # "all" | "hud"
    # Hovering the panel reveals "+N min" / "Skip". Over fullscreen apps the cursor
    # has to rest on it a little longer (no accidental clicks in games).
    countdown_clickable: bool = True
    show_since_break: bool = True      # show continuous time without a completed break

    # Audio. Each sound is a built-in id, "file:<name>" (a WAV from the sounds
    # folder) or "custom" (+ its own file path).
    sound_enabled: bool = True
    sound_rotate: bool = True
    sound_start_fixed: str = "singing_bowl"
    sound_end_fixed: str = "singing_bowl"
    sound_start_skip: str = "custom"      # "custom" needs a file, so it is off by default
    sound_end_skip: str = "custom"
    custom_sound_path: str = ""           # start
    custom_sound_end_path: str = ""
    sound_volume: int = 60                # 0–100; 100 = the loudest clean level

    # Privacy & updates
    exclude_from_capture: bool = True
    check_updates: bool = True             # check GitHub Releases once a day
    last_update_check: float = 0.0         # Unix timestamp of last check

    # Hotkeys (layout-independent, stored in Latin; unified Ctrl+Shift+ family)
    hotkey_skip: str = "Ctrl+Shift+Q"       # skip break (enabled by default)
    hotkey_break_now: str = "Ctrl+Shift+S"  # start break now (optional)
    hotkey_postpone: str = "Ctrl+Shift+L"   # postpone / later (optional)
    hotkey_pause: str = "Ctrl+Shift+P"      # pause reminders (optional)
    # A disabled hotkey is not registered at all, so other apps keep that combination.
    hotkey_skip_enabled: bool = True
    hotkey_pause_enabled: bool = False
    hotkey_postpone_enabled: bool = False
    hotkey_break_now_enabled: bool = False
    pause_hotkey_minutes: int = 60

    def validated(self) -> "Config":
        d = Config()
        vals = {
            "skip": normalize_hotkey(self.hotkey_skip) or d.hotkey_skip,
            "pause": normalize_hotkey(self.hotkey_pause) or d.hotkey_pause,
            "postpone": normalize_hotkey(self.hotkey_postpone) or d.hotkey_postpone,
            "break_now": normalize_hotkey(self.hotkey_break_now) or d.hotkey_break_now,
        }
        # Only resolve collisions among enabled hotkeys so disabled ones keep their
        # stored combination untouched (matches SettingsDialog.accept).
        fallbacks = {
            "skip": (d.hotkey_skip, "Ctrl+Shift+Q", "Ctrl+Shift+X"),
            "pause": (d.hotkey_pause, "Ctrl+Shift+P", "Ctrl+Shift+O"),
            "postpone": (d.hotkey_postpone, "Ctrl+Shift+L", "Ctrl+Shift+D"),
            "break_now": (d.hotkey_break_now, "Ctrl+Shift+S", "Ctrl+Shift+B"),
        }
        enabled_flags = (
            ("skip", self.hotkey_skip_enabled),
            ("pause", self.hotkey_pause_enabled),
            ("postpone", self.hotkey_postpone_enabled),
            ("break_now", self.hotkey_break_now_enabled),
        )
        used: set[str] = set()
        for name, on in enabled_flags:
            if not on:
                continue
            h = vals[name]
            if h in used:
                h = next((cand for cand in fallbacks[name] if cand not in used), h)
                vals[name] = h
            used.add(h)
        skip, pause, later, now = vals["skip"], vals["pause"], vals["postpone"], vals["break_now"]
        days = "".join(sorted(set(c for c in self.work_days if c in "1234567")))
        default_colors = {c.upper() for c in DEFAULT_COLORS}
        custom_colors = [
            c.upper() for c in parse_csv(self.colors_custom)
            if _HEX_COLOR.match(c) and c.upper() not in default_colors
        ]
        effect_fixed = self.effect_fixed if self.effect_fixed in EFFECTS else d.effect_fixed
        color_fixed = self.color_fixed.upper() if _HEX_COLOR.match(self.color_fixed) else d.color_fixed
        corner_fixed = self.corner_fixed if self.corner_fixed in HUD_CORNERS else d.corner_fixed
        start_fixed = self.sound_start_fixed if _valid_sound(self.sound_start_fixed) else d.sound_start_fixed
        end_fixed = self.sound_end_fixed if _valid_sound(self.sound_end_fixed) else d.sound_end_fixed
        # Unknown ids (e.g. an effect removed in a later version) are dropped silently.
        effect_skip = [e for e in parse_csv(self.effect_skip) if e in EFFECTS]
        color_skip = [c.upper() for c in parse_csv(self.color_skip) if _HEX_COLOR.match(c)]
        corner_skip = [c for c in parse_csv(self.corner_skip) if c in HUD_CORNERS]
        start_skip = [x for x in parse_csv(self.sound_start_skip) if _valid_sound(x)]
        end_skip = [x for x in parse_csv(self.sound_end_skip) if _valid_sound(x)]
        work_minutes = _clamp(self.work_minutes, 1, 480)
        return replace(
            self,
            config_version=CONFIG_VERSION,
            language=self.language if self.language in LANGUAGES else d.language,
            work_minutes=work_minutes,
            break_minutes=_clamp(self.break_minutes, 0.25, 120),
            idle_reset_minutes=_clamp(self.idle_reset_minutes, 1, 240),
            effect_fixed=effect_fixed,
            effect_skip=join_csv(effect_skip),
            effect_options=validate_effect_options(self.effect_options),
            color_fixed=color_fixed,
            color_skip=join_csv(color_skip),
            colors_custom=join_csv(custom_colors),
            corner_fixed=corner_fixed,
            corner_skip=join_csv(corner_skip),
            sound_start_fixed=start_fixed,
            sound_end_fixed=end_fixed,
            sound_start_skip=join_csv(start_skip),
            sound_end_skip=join_csv(end_skip),
            overlay_opacity=_clamp(self.overlay_opacity, 0.05, 0.8),
            edge_depth=int(_clamp(self.edge_depth, 4, MAX_EDGE_DEPTH)),
            bar_opacity=_clamp(self.bar_opacity, 0.1, 1.0),
            top_bar_height=int(_clamp(self.top_bar_height, 2, 12)),
            dim_color=self.dim_color if _HEX_COLOR.match(self.dim_color) else d.dim_color,
            dim_opacity=_clamp(self.dim_opacity, 0.05, 0.8),
            fade_ms=int(_clamp(self.fade_ms, 200, 5000)),
            rotation_period=self.rotation_period if self.rotation_period in ROTATION_PERIODS else d.rotation_period,
            blink_count=int(_clamp(self.blink_count, 2, 5)),
            sound_volume=int(_clamp(self.sound_volume, 0, 100)),
            hotkey_skip=skip,
            hotkey_pause=pause,
            hotkey_postpone=later,
            hotkey_break_now=now,
            effect_screens=self.effect_screens if self.effect_screens in ("all", "hud") else d.effect_screens,
            hud_screen=self.hud_screen or d.hud_screen,
            # The warning can never be longer than half of the work interval.
            warning_seconds=int(_clamp(self.warning_seconds, 0, min(300, work_minutes * 30))),
            warning_opacity=_clamp(self.warning_opacity, 0.05, 0.6),
            warning_depth=int(_clamp(self.warning_depth, 2, 20)),
            postpone_minutes=int(_clamp(self.postpone_minutes, 1, 120)),
            work_start=self.work_start if _HHMM.match(self.work_start) else d.work_start,
            work_end=self.work_end if _HHMM.match(self.work_end) else d.work_end,
            work_days=days,
            micro_every_minutes=int(_clamp(self.micro_every_minutes, 5, 120)),
            micro_seconds=int(_clamp(self.micro_seconds, 5, 120)),
            micro_style=self.micro_style if self.micro_style in MICRO_STYLES else d.micro_style,
            micro_color=self.micro_color if _HEX_COLOR.match(self.micro_color) else d.micro_color,
            pause_hotkey_minutes=int(_clamp(self.pause_hotkey_minutes, 1, 720)),
        )


def _valid_sound(sound_id: str) -> bool:
    return sound_id in SOUND_IDS or sound_id.startswith("file:")


def effect_mode(effect_id: str) -> str:
    """Overlay mode that draws an effect: "warm_dim" or "edge_glow"."""
    return "warm_dim" if effect_id == "warm_dim" else "edge_glow"


def all_colors(cfg: Config) -> list[str]:
    """Built-in accent colors + the user's own, upper-case, without duplicates."""
    return list(dict.fromkeys([c.upper() for c in DEFAULT_COLORS] + parse_csv(cfg.colors_custom)))


def effect_choices(cfg: Config) -> list[str]:
    """Effects the next break may use (empty in Audio Only)."""
    if not cfg.visuals_enabled:
        return []
    if not cfg.effect_rotate:
        return [cfg.effect_fixed]
    skip = set(parse_csv(cfg.effect_skip))
    return [e for e in EFFECTS if e not in skip] or [cfg.effect_fixed]


def color_choices(cfg: Config) -> list[str]:
    if not cfg.color_rotate:
        return [cfg.color_fixed]
    skip = set(parse_csv(cfg.color_skip))
    return [c for c in all_colors(cfg) if c not in skip] or [cfg.color_fixed]


def corner_choices(cfg: Config) -> list[str]:
    if not cfg.corner_rotate:
        return [cfg.corner_fixed]
    skip = set(parse_csv(cfg.corner_skip))
    return [c for c in HUD_CORNERS if c not in skip] or [cfg.corner_fixed]


def sound_list(cfg: Config, kind: str, available: Optional[list[str]] = None) -> list[str]:
    """Sounds for the start / end of a break (rotation or the fixed one).
    `available` = every sound that exists now (built-ins, bundled files, "custom")."""
    fixed = cfg.sound_start_fixed if kind == "start" else cfg.sound_end_fixed
    if not cfg.sound_rotate:
        return [fixed]
    skip = set(parse_csv(cfg.sound_start_skip if kind == "start" else cfg.sound_end_skip))
    return [s for s in (available or list(SOUND_IDS)) if s not in skip] or [fixed]


def base_color(cfg: Config) -> str:
    """Accent color outside a break (warning brackets, previews): the fixed color,
    or the first one of the rotation pool."""
    return color_choices(cfg)[0]


def base_corner(cfg: Config) -> str:
    return corner_choices(cfg)[0]


def active_hotkeys(cfg: Config) -> dict[str, str]:
    """name → combination, only for the hotkeys the user enabled."""
    out = {}
    if cfg.hotkey_skip_enabled:
        out["skip"] = cfg.hotkey_skip
    if cfg.hotkey_pause_enabled:
        out["pause"] = cfg.hotkey_pause
    if cfg.hotkey_postpone_enabled:
        out["postpone"] = cfg.hotkey_postpone
    if cfg.hotkey_break_now_enabled:
        out["break_now"] = cfg.hotkey_break_now
    return out


def hud_layers(mode: str, cfg: Config) -> tuple[Optional[str], bool, bool]:
    """Which on-screen layers a break shows for an overlay mode
    ("edge_glow" / "warm_dim", or "audio_only" when visuals are off).

    Returns (ambient, top_bar, countdown).
      * ambient   — "edge_glow" / "warm_dim" or None
      * top_bar   — the time-remaining bar (an independent HUD layer for every mode)
      * countdown — small number + skip hotkey in a corner
      * Audio Only draws nothing unless `hud_in_audio_only` is set, so games are unaffected.
    """
    hud_ok = mode != "audio_only" or cfg.hud_in_audio_only
    ambient = mode if mode in ("edge_glow", "warm_dim") else None
    bar = cfg.show_top_bar and hud_ok
    counter = cfg.show_countdown and hud_ok
    return ambient, bar, counter


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def within_working_hours(cfg: Config, now: _dt.datetime) -> bool:
    """True if reminders should run at `now`. Always True when the option is off.
    Overnight ranges (e.g. 22:00–06:00) belong to the day they start on."""
    if not cfg.quiet_hours_enabled:
        return True
    start, end = _minutes(cfg.work_start), _minutes(cfg.work_end)
    t = now.hour * 60 + now.minute
    day = now.isoweekday()
    if start == end:                       # 24 h on working days
        return str(day) in cfg.work_days
    if start < end:
        return str(day) in cfg.work_days and start <= t < end
    if t >= start:                         # evening part of an overnight shift
        return str(day) in cfg.work_days
    if t < end:                            # morning part: belongs to the previous day
        prev = 7 if day == 1 else day - 1
        return str(prev) in cfg.work_days
    return False


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _coerce(value: Any, target: type) -> Any:
    if target is bool:  # bool before int: bool is an int subclass
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if target is int:
        return int(float(value))
    if target is float:
        f = float(value)
        if not math.isfinite(f):
            raise ValueError(f"non-finite float: {value!r}")
        return f
    if target is str:
        return str(value)
    if target is dict:
        if not isinstance(value, dict):
            raise ValueError(f"expected dict, got {type(value).__name__}")
        return dict(value)
    raise TypeError(target)


def _skip_from_pool(raw: dict, pool_key: str, skip_key: str, universe: list[str]) -> None:
    if pool_key in raw:
        picked = set(parse_csv(str(raw.pop(pool_key))))
        raw[skip_key] = join_csv([x for x in universe if x not in picked])


def _migrate(raw: dict) -> bool:
    """Upgrade an older config dict in place, one `if version == N:` step per format
    change. Returns False when there is no upgrade path: the caller then starts over
    with factory defaults (the old file is kept as config.json.old).

    Only changes of the format need a step (a field renamed or its meaning changed).
    Adding or removing an effect, color or sound does not: skip lists simply ignore
    ids they do not know. Versions before 2 are not migrated.
    """
    version = raw.get("config_version")
    if version == 2:
        # 2 → 3: "ticked" pools became "switched off" skip lists.
        _skip_from_pool(raw, "effect_pool", "effect_skip", list(EFFECTS))
        _skip_from_pool(raw, "corner_pool", "corner_skip", list(HUD_CORNERS))
        colors = [c.upper() for c in DEFAULT_COLORS] + [c.upper() for c in parse_csv(str(raw.get("colors_custom", "")))]
        _skip_from_pool(raw, "color_pool", "color_skip", colors)
        _skip_from_pool(raw, "sound_start_pool", "sound_start_skip", list(SOUND_IDS))
        _skip_from_pool(raw, "sound_end_pool", "sound_end_skip", list(SOUND_IDS))
        raw["config_version"] = version = 3
    return version == CONFIG_VERSION


class ConfigStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Config:
        source = self.path
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("root is not an object")
        except FileNotFoundError:
            cfg = Config().validated()
            self.save(cfg)
            return cfg
        except (OSError, ValueError) as exc:
            log.warning("config.json unreadable (%s); using defaults", exc)
            try:
                self.path.replace(self.path.with_suffix(".json.bad"))
            except OSError:
                pass
            return Config().validated()

        if not _migrate(raw):
            log.warning("config.json is from an older version (%s); starting with factory defaults",
                        raw.get("config_version"))
            try:
                self.path.replace(self.path.with_suffix(".json.old"))
            except OSError:
                pass
            language = raw.get("language")
            cfg = Config(language=language if language in LANGUAGES else detect_language()).validated()
            self.save(cfg)
            return cfg
        defaults = Config()
        values: dict[str, Any] = {}
        for f in fields(Config):
            if f.name in raw:
                try:
                    values[f.name] = _coerce(raw[f.name], type(getattr(defaults, f.name)))
                except (TypeError, ValueError):
                    log.warning("Ignoring invalid config value %s=%r", f.name, raw[f.name])
        cfg = Config(**values).validated()
        if asdict(cfg) != raw:
            self.save(cfg)  # persist migrations / normalized hotkeys / missing defaults
        return cfg

    def save(self, cfg: Config) -> None:
        """Atomic write: temp file + os.replace, so a crash never truncates config."""
        tmp = self.path.with_suffix(".json.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("Could not save config to %s: %s", self.path, exc)
