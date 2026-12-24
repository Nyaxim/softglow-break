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

CONFIG_VERSION = 1

VISUAL_MODES = ("edge_glow", "warm_dim", "audio_only")
ROTATION_PERIODS = ("break", "session", "day", "week")
BUILTIN_SOUND_IDS = ("chime", "soft_bell", "marimba", "kalimba", "glass")
SOUND_IDS = BUILTIN_SOUND_IDS + ("custom",)
HUD_CORNERS = ("bottom_right", "bottom_left", "top_right", "top_left")
# How the ambient effect is shown during a break.
AMBIENT_STYLES = ("steady", "blink_stay", "once")
# All Edge Glow styles, grouped by character. The group order is the order shown
# in Settings; every ticked style still has the same chance in the flat pool.
EDGE_STYLE_GROUPS = (
    ("calm", ("steady", "blink_stay", "once", "vignette")),
    ("timer", ("perimeter", "warmup", "hourglass", "sunset")),
    ("motion", ("runner", "wave", "pendulum", "corners", "spinner", "eye_path")),
    ("rhythm", ("heartbeat", "breathing")),
    ("atmosphere", ("aurora", "sparkles", "speed_lines", "ripple")),
    ("art", ("frost", "roots")),
)
EDGE_STYLES = tuple(s for _group, styles in EDGE_STYLE_GROUPS for s in styles)
ROTATE_EDGE_STYLES = EDGE_STYLES
# Break effect modes that can be part of the rotation pool. The progress bar is a
# separate always-available HUD layer, not a mode.
ROTATE_DEFAULT_MODES = ("edge_glow", "warm_dim")
ROTATE_DEFAULT_COLORS = (
    "#2EC4B6",  # teal
    "#4C9AFF",  # blue
    "#9B7BFF",  # violet
    "#FFB347",  # amber
    "#FF8C42",  # orange
    "#E5616B",  # coral
    "#5FD068",  # green
)
WARNING_PRESETS = (0, 15, 30, 60, 120)        # seconds; 0 = off
MICRO_STYLES = ("blink", "steady")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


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
    break_minutes: float = 2.0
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

    # Visuals
    visual_mode: str = "edge_glow"
    overlay_color: str = "#FFB347"
    overlay_opacity: float = 0.25
    # Depth of the edge glow in % of the shorter screen side. Deeper glow = more
    # pixels = a little more memory while shown.
    edge_depth: int = 10
    bar_opacity: float = 0.85
    top_bar_height: int = 5
    dim_color: str = "#1A0F00"
    dim_opacity: float = 0.30
    fade_ms: int = 1200
    # steady     = whole break, no attention cue
    # blink_stay = N slow blinks to catch the eye, then stays lit until the break ends
    # once       = shown for a few seconds, then disappears
    # (Edge Glow also offers the animated styles listed in EDGE_STYLE_GROUPS.)
    edge_style: str = "blink_stay"
    dim_style: str = "once"           # blinking a full-screen dim is much more intrusive
    blink_count: int = 3

    # On-screen break HUD (shown for every visual mode)
    show_top_bar: bool = True          # remaining-time bar, follows the active HUD corner edge
    show_countdown: bool = True        # small number + skip hotkey in a corner
    hud_corner: str = "bottom_right"
    hud_corners_pool: str = ",".join(HUD_CORNERS)  # 1 checked = fixed, 2+ = alternate each break
    hud_in_audio_only: bool = False    # Audio Only keeps the screen untouched unless enabled
    # Multi-monitor: where the bar + countdown go ("primary", "cursor" = the screen
    # with the mouse when the break starts, or a QScreen name), and whether the
    # glow / dim / warning cover all screens or only that one.
    hud_screen: str = "primary"
    effect_screens: str = "all"        # "all" | "hud"
    # Hovering the countdown reveals "End break" / "+N min" buttons. Over fullscreen
    # apps the cursor has to rest on it a little longer (no accidental clicks in games).
    countdown_clickable: bool = True

    # Unified selection pools (1 checked = always that item, 2+ checked = alternate each break)
    rotate_effects_pool: str = ",".join(ROTATE_DEFAULT_MODES)
    rotate_edge_styles_pool: str = ",".join(ROTATE_EDGE_STYLES)
    rotate_colors_pool: str = ",".join(ROTATE_DEFAULT_COLORS)
    rotate_colors_custom: str = ""     # extra user-added #RRGGBB colors
    rotate_sounds_pool: str = ",".join(BUILTIN_SOUND_IDS)      # start sounds pool
    rotate_sounds_end_pool: str = ",".join(BUILTIN_SOUND_IDS)  # end sounds pool
    rotation_period: str = "break"     # "break" | "session" | "day" | "week"
    show_since_break: bool = True      # show continuous time without a completed break

    # Audio
    sound_enabled: bool = True
    # Separate sounds for the start and the end of a break. Each is a built-in id,
    # "file:<name>" (a WAV from the sounds folder) or "custom" (+ its own file path).
    sound_id: str = "chime"               # start (name kept for config compatibility)
    custom_sound_path: str = ""           # start
    sound_end_id: str = "chime"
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
        rot_modes = [m for m in parse_csv(self.rotate_effects_pool) if m in ROTATE_DEFAULT_MODES]
        if not rot_modes:
            rot_modes = [self.visual_mode] if self.visual_mode in ROTATE_DEFAULT_MODES else ["edge_glow"]
        rot_styles = [s for s in parse_csv(self.rotate_edge_styles_pool) if s in EDGE_STYLES]
        if not rot_styles:
            rot_styles = [self.edge_style if self.edge_style in EDGE_STYLES else d.edge_style]
        default_colors = {c.upper() for c in ROTATE_DEFAULT_COLORS}
        custom_colors = [
            c.upper() for c in parse_csv(self.rotate_colors_custom)
            if _HEX_COLOR.match(c) and c.upper() not in default_colors
        ]
        rot_colors = [c.upper() for c in parse_csv(self.rotate_colors_pool) if _HEX_COLOR.match(c)]
        if not rot_colors:
            fallback_color = self.overlay_color if _HEX_COLOR.match(self.overlay_color) else d.overlay_color
            rot_colors = [fallback_color.upper()]
        rot_sounds = [s for s in parse_csv(self.rotate_sounds_pool) if _valid_sound(s)]
        if not rot_sounds:
            rot_sounds = list(BUILTIN_SOUND_IDS)
        rot_sounds_end = [s for s in parse_csv(self.rotate_sounds_end_pool) if _valid_sound(s)]
        if not rot_sounds_end:
            rot_sounds_end = list(BUILTIN_SOUND_IDS)
        corners_pool = [c for c in parse_csv(self.hud_corners_pool) if c in HUD_CORNERS]
        if not corners_pool:
            corners_pool = [self.hud_corner if self.hud_corner in HUD_CORNERS else d.hud_corner]
        return replace(
            self,
            config_version=CONFIG_VERSION,
            language=self.language if self.language in LANGUAGES else d.language,
            work_minutes=_clamp(self.work_minutes, 1, 480),
            break_minutes=_clamp(self.break_minutes, 0.25, 120),
            idle_reset_minutes=_clamp(self.idle_reset_minutes, 1, 240),
            visual_mode=self.visual_mode if self.visual_mode in VISUAL_MODES else d.visual_mode,
            overlay_color=self.overlay_color if _HEX_COLOR.match(self.overlay_color) else d.overlay_color,
            overlay_opacity=_clamp(self.overlay_opacity, 0.05, 0.8),
            edge_depth=int(_clamp(self.edge_depth, 4, 20)),
            bar_opacity=_clamp(self.bar_opacity, 0.1, 1.0),
            top_bar_height=int(_clamp(self.top_bar_height, 2, 12)),
            dim_color=self.dim_color if _HEX_COLOR.match(self.dim_color) else d.dim_color,
            dim_opacity=_clamp(self.dim_opacity, 0.05, 0.8),
            fade_ms=int(_clamp(self.fade_ms, 200, 5000)),
            edge_style=self.edge_style if self.edge_style in EDGE_STYLES else d.edge_style,
            dim_style=self.dim_style if self.dim_style in AMBIENT_STYLES else d.dim_style,
            hud_corners_pool=join_csv(corners_pool),
            rotate_effects_pool=join_csv(rot_modes),
            rotate_edge_styles_pool=join_csv(rot_styles),
            rotate_colors_custom=join_csv(custom_colors),
            rotate_colors_pool=join_csv(rot_colors),
            rotate_sounds_pool=join_csv(rot_sounds),
            rotate_sounds_end_pool=join_csv(rot_sounds_end),
            rotation_period=self.rotation_period if self.rotation_period in ROTATION_PERIODS else d.rotation_period,
            blink_count=int(_clamp(self.blink_count, 2, 5)),
            hud_corner=self.hud_corner if self.hud_corner in HUD_CORNERS else d.hud_corner,
            # "file:<name>" = a bundled WAV; if that file is gone the player falls back.
            sound_id=self.sound_id if _valid_sound(self.sound_id) else d.sound_id,
            sound_end_id=self.sound_end_id if _valid_sound(self.sound_end_id) else d.sound_end_id,
            sound_volume=int(_clamp(self.sound_volume, 0, 100)),
            hotkey_skip=skip,
            hotkey_pause=pause,
            hotkey_postpone=later,
            hotkey_break_now=now,
            effect_screens=self.effect_screens if self.effect_screens in ("all", "hud") else d.effect_screens,
            hud_screen=self.hud_screen or d.hud_screen,
            warning_seconds=int(_clamp(self.warning_seconds, 0, 300)),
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


def active_modes(cfg: Config) -> list[str]:
    """Visual modes enabled in the unified effect pool (empty if audio_only)."""
    if cfg.visual_mode == "audio_only":
        return []
    modes = [m for m in parse_csv(cfg.rotate_effects_pool) if m in ROTATE_DEFAULT_MODES]
    return modes or [cfg.visual_mode if cfg.visual_mode in ROTATE_DEFAULT_MODES else "edge_glow"]


def active_effect_tokens(cfg: Config) -> list[str]:
    """Flat equal-weight pool of break effects: 'edge_glow:<style>' and 'warm_dim'."""
    modes = active_modes(cfg)
    if not modes:
        return []
    out: list[str] = []
    if "edge_glow" in modes:
        styles = [s for s in parse_csv(cfg.rotate_edge_styles_pool) if s in EDGE_STYLES]
        if not styles:
            fallback = cfg.edge_style if cfg.edge_style in EDGE_STYLES else "blink_stay"
            styles = [fallback]
        out.extend(f"edge_glow:{s}" for s in styles)
    if "warm_dim" in modes:
        out.append("warm_dim")
    return out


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
    """Which on-screen layers a break shows for a visual mode.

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
    raise TypeError(target)


def _migrate(raw: dict) -> None:
    """Upgrade older config dicts in place, one `if version < N:` step per format
    change. Only values that were still at the old defaults should be changed —
    deliberate user choices are kept.

    0.9.x is the first public release, so the current format is version 1 and there
    are no steps yet. Unknown keys are ignored and invalid values are fixed by
    Config.validated(), so a plain field addition/removal needs no step.
    """
    version = raw.get("config_version", 1)
    if not isinstance(version, int):
        version = 1
    # Future steps go here, e.g.:
    # if version < 2:
    #     ...
    if version < CONFIG_VERSION:
        log.info("Config migrated v%s → v%s", version, CONFIG_VERSION)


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

        _migrate(raw)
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
