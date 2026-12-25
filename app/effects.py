"""Module C coordinator — maps a break (real or test) onto visuals + audio."""
from __future__ import annotations

import datetime as _dt
import hashlib
import logging
import random
import time
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .audio import ChimePlayer, sound_choices
from .config import (
    EDGE_STYLES, EFFECTS, Config, base_color, base_corner, color_choices, corner_choices,
    effect_choices, effect_mode, effect_option, hud_layers, sound_list,
)
from .overlays import OverlayManager, PostponeToast, WarningOverlay
from .paths import CACHE_DIR

log = logging.getLogger(__name__)


def _pick_other(pool: list[str] | tuple[str, ...], prev: Optional[str]) -> str:
    if len(pool) <= 1:
        return pool[0]
    choices = [item for item in pool if item != prev]
    return random.choice(choices or pool)


def _seeded_order(pool: list[str] | tuple[str, ...], slot: str, block: int) -> list[str]:
    """Deterministic shuffle of `pool` for one block of len(pool) periods."""
    digest = hashlib.sha1(f"{slot}:{block}:{','.join(pool)}".encode("utf-8")).digest()
    order = list(pool)
    random.Random(int.from_bytes(digest[:8], "little")).shuffle(order)
    return order


def _pick_seeded(pool: list[str] | tuple[str, ...], slot: str, index: int) -> str:
    """Deterministic pick for the `index`-th day/week (consistent across restarts).

    Every item is used once per block of len(pool) periods, in a shuffled order, and
    two consecutive periods never get the same item — also across block borders.
    """
    n = len(pool)
    if n <= 1:
        return pool[0]
    if n == 2:
        # Plain alternation; the slot only decides which item starts.
        start = hashlib.sha1(slot.encode("utf-8")).digest()[0] % 2
        return pool[(index + start) % 2]
    block, pos = divmod(index, n)
    order = _seeded_order(pool, slot, block)
    # Block starts must differ from the previous block's end. Swapping the first two
    # items only touches positions 0 and 1, never the last one (n >= 3), so the
    # previous block's last item is stable and this check is never recursive.
    if order[0] == _seeded_order(pool, slot, block - 1)[-1]:
        order[0], order[1] = order[1], order[0]
    return order[pos]


def _period_index(period: str, today: Optional[_dt.date] = None) -> int:
    """Running number of the current day or ISO week (Monday-based)."""
    d = today or _dt.date.today()
    if period == "week":
        return (d.toordinal() - d.weekday()) // 7
    return d.toordinal()


class EffectController(QObject):
    warning = pyqtSignal(str)  # user-facing, non-fatal problems
    end_requested = pyqtSignal()       # "Skip" clicked on the on-screen break panel
    postpone_requested = pyqtSignal()  # "+N min" clicked on the on-screen break panel
    released = pyqtSignal()       # big overlay windows destroyed: memory can be trimmed

    def __init__(self, config_provider: Callable[[], Config], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._live_config = config_provider
        # Previews from an open Settings dialog show its unsaved values: while one
        # runs, every overlay reads this draft instead of the saved config.
        self._preview_cfg: Optional[Config] = None
        self._config = self._current_config
        # What the current break shows (None = not chosen / outside a break).
        self._active_effect: Optional[str] = None
        self._active_color: Optional[str] = None
        self._active_corner: Optional[str] = None
        self._active_start_sound: Optional[str] = None
        self._active_end_sound: Optional[str] = None
        # Previous real picks (rotation never repeats the last one back-to-back).
        self._last: dict[str, Optional[str]] = {}
        self._session_picks: dict[str, str] = {}
        self._since_break_s = 0.0
        self._skipped_streak = 0
        self._overlays = OverlayManager(
            self._config,
            self._progress,
            self._remaining,
            self,
            corner_provider=self._effective_corner,
            color_provider=self._effective_color,
            style_provider=self._effective_style,
            since_break_provider=lambda: (self._since_break_s, self._skipped_streak),
        )
        self._overlays.end_requested.connect(self.end_requested)
        self._overlays.released.connect(self.released)
        self._overlays.postpone_requested.connect(self.postpone_requested)
        self._warning = WarningOverlay(self._config, self)
        self._micro = WarningOverlay(self._config, self)    # short breaks: own color
        self._toast = PostponeToast(self._config, self)
        self._in_meeting = False
        self._chime = ChimePlayer(CACHE_DIR, self)
        self._chime.error.connect(self.warning)
        self._active = False
        self._test = False
        self._test_silent = False
        self._layout_sig: tuple | None = None
        self._rotation_sig: tuple | None = None
        self._start = 0.0
        self._ended_at: Optional[float] = None   # freezes bar/panel while fading out
        self._duration = 1.0
        self._test_timer = QTimer(self)
        self._test_timer.setSingleShot(True)
        # A test / preview that runs to its end shows the finale, like a real break.
        self._test_timer.timeout.connect(
            lambda: self.end_break(play_sound=not self._test_silent, finale=True))
        self._overlays.released.connect(self._on_overlays_released)
        self._warning_preview_timer = QTimer(self)
        self._warning_preview_timer.setSingleShot(True)
        self._warning_preview_timer.timeout.connect(self._end_warning_preview)
        self._pending_rotation: Optional[dict] = None
        self._prepare_sounds(config_provider())

    # ----------------------------------------------------------------- public
    def _current_config(self) -> Config:
        return self._preview_cfg if self._preview_cfg is not None else self._live_config()

    def _set_preview_config(self, cfg: Optional[Config]) -> None:
        if cfg is self._preview_cfg:
            return
        self._preview_cfg = cfg
        self._overlays.refresh()
        self._warning.refresh()

    def _on_overlays_released(self) -> None:
        # The preview faded out completely: go back to the saved settings.
        if not self._active and not self._warning_preview_timer.isActive():
            self._set_preview_config(None)

    @property
    def test_active(self) -> bool:
        return self._active and self._test

    def _warning_color_for(self, pick: dict, cfg: Config) -> str:
        """Match the pre-break corner brackets to the real visual tone of the next effect."""
        eff = pick.get("effect")
        if eff == "vignette":
            return "#5A606B"
        if eff == "candle":
            return "#FFAA3B"
        if eff == "fire" and not bool(effect_option(cfg, "fire", "use_accent", False)):
            return "#FF7A28"
        return pick["color"]

    def set_warning(self, on: bool) -> None:
        """Pre-break corners. Pre-picks the upcoming break rotation so the warning
        brackets share the exact accent color of the break that follows."""
        if on and not self._active and self._live_config().visuals_enabled:
            if self._warning_preview_timer.isActive():
                self._warning_preview_timer.stop()
                self._set_preview_config(None)
            cfg = self._config()
            if self._pending_rotation is None:
                self._pending_rotation = self._compute_rotation(cfg)
            self._warning.set_color(self._warning_color_for(self._pending_rotation, cfg))
            self._warning.show()
        elif not self._warning_preview_timer.isActive():
            self._pending_rotation = None
            self._warning.hide()

    def preview_warning(self, duration_s: float = 4.0, *, cfg: Optional[Config] = None) -> None:
        """Show a short silent preview of the pre-break warning brackets.
        `cfg` = unsaved values from the Settings dialog (None = saved settings)."""
        if self._active and not self._test:
            return
        if self._pending_rotation is not None:
            return   # a real warning is on screen right now
        self._set_preview_config(cfg)
        cfg = self._config()
        color = base_color(cfg)
        self._warning.set_color(color)
        self._warning.show()
        self._warning_preview_timer.start(int(max(1.0, duration_s) * 1000))
        log.info("Warning preview: color=%s (%.0fs)", color, duration_s)

    def dismiss_warning_elastic(self) -> None:
        """Elastic rubber-band retract for mouse-shake postpone."""
        self._warning_preview_timer.stop()
        self._pending_rotation = None
        self._warning.retract_with_overshoot()

    def show_postpone_toast(self, minutes: int, corner: Optional[str] = None) -> None:
        """Brief '+N min' confirmation pill (clicked panel corner, else bottom-right)."""
        color = self._warning.color() if self._warning.visible else self._effective_color()
        self._toast.show_minutes(minutes, color, corner or "bottom_right")

    def current_corner(self) -> str:
        """Corner currently holding the break panel."""
        return self._effective_corner()

    def _end_warning_preview(self) -> None:
        if self._pending_rotation is None:
            self._warning.hide()
        if not self._active:
            self._set_preview_config(None)

    def set_in_meeting(self, in_meeting: bool) -> None:
        self._in_meeting = in_meeting

    def set_since_break(self, since_break_s: float, skipped_streak: int) -> None:
        self._since_break_s = max(0.0, since_break_s)
        self._skipped_streak = max(0, skipped_streak)

    def start_micro(self) -> None:
        """Short break: quiet corners in their own color (steady or slow pulse).
        Shown whenever visual effects are on; no sound, no panel."""
        cfg = self._config()
        if self._active or not cfg.visuals_enabled:
            return
        self._micro.set_color(cfg.micro_color)
        self._micro.show(blink=cfg.micro_style == "blink")

    def end_micro(self) -> None:
        self._micro.hide()

    def start_break(self, duration_s: float, *, test: bool = False) -> None:
        """Real break, or a test from the tray (test=True: a random effect from the
        current choices, without touching the rotation history)."""
        self._micro.hide_immediately()
        self._warning_preview_timer.stop()
        self._set_preview_config(None)   # breaks and tray tests use the saved settings
        self._prepare_break_rotation(test=test)
        mode = self._effective_mode()
        if mode == "edge_glow":
            self._warning.grow_into_break()   # no-op if no warning is on screen
        else:
            self._warning.hide()
        if test:
            self._test_timer.start(int(duration_s * 1000))
        else:
            self._test_timer.stop()   # a real break supersedes a test
        self._test = test
        self._test_silent = False
        self._start = time.monotonic()
        self._ended_at = None
        self._duration = max(1.0, duration_s)
        self._play("start")
        if self._active:
            self._stop_visuals()
        self._active = True
        if test:
            log.info("Test break started (%.0fs, effect=%s)", duration_s, self._active_effect)
        self._start_visuals()

    def end_break(self, *, play_sound: bool = True, finale: Optional[bool] = None) -> None:
        """finale: show the short "well done" ending (default: when the break ran to
        its end, i.e. together with the end sound)."""
        self._test_timer.stop()
        if not self._active:
            return
        was_test = self._test
        self._ended_at = time.monotonic()
        self._active = False
        self._test = False
        self._test_silent = False
        self._stop_visuals(finale=play_sound if finale is None else finale)
        if was_test:
            log.info("Test break ended")
        if play_sound:
            self._play("end")

    def preview_sound(self, kind: str, sound_id: str, custom_path: str, volume_pct: int) -> None:
        self._chime.play(kind, sound_id, custom_path, volume_pct)

    def preview_effect(
        self,
        effect: str,
        color: Optional[str] = None,
        duration_s: float = 5.0,
        *,
        cfg: Optional[Config] = None,
    ) -> None:
        """Show a short visual-only preview of one effect (and its finale).
        `cfg` = unsaved values from the Settings dialog (None = saved settings)."""
        if self._active and not self._test:
            return
        if effect not in EFFECTS:
            return
        self._set_preview_config(cfg)
        self._micro.hide_immediately()
        self._warning_preview_timer.stop()
        self._pending_rotation = None
        self._warning.hide_immediately()
        if self._active:
            self._stop_visuals()
        cfg = self._config()
        self._active_effect = effect
        self._active_color = color or base_color(cfg)
        self._active_corner = base_corner(cfg)
        self._active_start_sound = self._active_end_sound = None
        self._test = True
        self._test_silent = True   # visual preview from Settings must never play a chime
        self._active = True
        self._start = time.monotonic()
        self._ended_at = None
        self._duration = max(1.0, duration_s)
        self._test_timer.start(int(self._duration * 1000))
        log.info("Effect preview: %s color=%s (%.0fs)", effect, self._active_color, self._duration)
        self._start_visuals(force_mode=effect_mode(effect))

    def on_config_changed(self) -> None:
        self._set_preview_config(None)   # saved settings win over a running preview
        cfg = self._config()
        rotation_sig = self._rotation_signature(cfg)
        if rotation_sig != self._rotation_sig:
            self._session_picks.clear()
            self._rotation_sig = rotation_sig
        # A running break keeps the effect, color and corner it started with; only
        # a change of the on-screen layout rebuilds its windows.
        if self._active and self._layout_signature(cfg) != self._layout_sig:
            self._stop_visuals()
            self._start_visuals()
        self._overlays.refresh()
        if not cfg.visuals_enabled or cfg.warning_seconds <= 0:
            self._warning_preview_timer.stop()
            self._pending_rotation = None
            self._warning.hide()
        else:
            if self._pending_rotation is not None:
                self._pending_rotation = self._compute_rotation(cfg)
                self._warning.set_color(self._warning_color_for(self._pending_rotation, cfg))
            self._warning.refresh()
        if not cfg.visuals_enabled or not cfg.micro_enabled:
            self._micro.hide()
        else:
            self._micro.refresh()
            if self._micro.visible:
                self._micro.set_color(cfg.micro_color)
        if cfg.sound_enabled:
            self._prepare_sounds(cfg)

    def emergency_reset(self) -> None:
        """Called from the exception hook: get the screen back to normal NOW."""
        self._test_timer.stop()
        self._warning_preview_timer.stop()
        self._pending_rotation = None
        self._active = False
        self._overlays.hide_immediately()
        self._warning.hide_immediately()
        self._micro.hide_immediately()
        self._toast.hide_immediately()
        self._preview_cfg = None

    def shutdown(self) -> None:
        self.emergency_reset()

    # ---------------------------------------------------------------- private
    @staticmethod
    def _layout_signature(cfg: Config) -> tuple:
        """Settings that change which overlay windows a running break needs."""
        return (cfg.visuals_enabled, cfg.show_top_bar, cfg.show_countdown, cfg.hud_in_audio_only,
                cfg.hud_screen, cfg.effect_screens, cfg.hotkey_skip_enabled)

    @staticmethod
    def _rotation_signature(cfg: Config) -> tuple:
        return (cfg.visuals_enabled, cfg.effect_rotate, cfg.effect_fixed, cfg.effect_skip,
                cfg.color_rotate, cfg.color_fixed, cfg.color_skip, cfg.colors_custom,
                cfg.corner_rotate, cfg.corner_fixed, cfg.corner_skip,
                cfg.sound_rotate, cfg.sound_start_fixed, cfg.sound_end_fixed,
                cfg.sound_start_skip, cfg.sound_end_skip, cfg.rotation_period)

    def _effective_mode(self) -> str:
        if self._active_effect is None:
            return "audio_only"
        return effect_mode(self._active_effect)

    def _effective_color(self) -> str:
        return self._active_color or base_color(self._config())

    def _effective_style(self) -> Optional[str]:
        """Edge Glow animation, or Warm Dim's own style; None = not chosen."""
        if self._active_effect in EDGE_STYLES:
            return self._active_effect
        if self._active_effect == "warm_dim":
            return self._config().dim_style
        return None

    def _effective_corner(self) -> str:
        return self._active_corner or base_corner(self._config())

    def _sound_pool(self, cfg: Config, kind: str) -> list[str]:
        """Usable sounds of the current choice ("custom" only with a file)."""
        available = [sid for sid, _label in sound_choices()]
        custom_path = cfg.custom_sound_path if kind == "start" else cfg.custom_sound_end_path
        pool = [sid for sid in sound_list(cfg, kind, available)
                if sid in available and (sid != "custom" or custom_path)]
        return pool or ["singing_bowl"]

    def _pick_for_period(self, period: str, slot: str, pool: list[str], *, test: bool = False) -> str:
        if len(pool) <= 1:
            return pool[0]
        if test:
            return random.choice(pool)
        last = self._last.get(slot)
        if period == "session":
            cached = self._session_picks.get(slot)
            if cached in pool:
                return cached
            picked = _pick_other(pool, last)
            self._session_picks[slot] = picked
            return picked
        if period in ("day", "week"):
            return _pick_seeded(pool, f"{period}:{slot}", _period_index(period))
        return _pick_other(pool, last)

    def _compute_rotation(self, cfg: Config, *, test: bool = False) -> dict:
        """Choose the break's effect, color, corner and sounds without updating the
        history (so a warning can roll once and the break reuses that roll)."""
        period = cfg.rotation_period
        effects = effect_choices(cfg)
        pick: dict = {
            "effect": self._pick_for_period(period, "effect", effects, test=test) if effects else None,
            "color": self._pick_for_period(period, "color", color_choices(cfg), test=test),
            "corner": self._pick_for_period(period, "corner", corner_choices(cfg), test=test),
            "start_sound": None,
            "end_sound": None,
        }
        if cfg.sound_enabled:
            pick["start_sound"] = self._pick_for_period(period, "sound_start", self._sound_pool(cfg, "start"),
                                                        test=test)
            pick["end_sound"] = self._pick_for_period(period, "sound_end", self._sound_pool(cfg, "end"),
                                                      test=test)
        return pick

    def _prepare_break_rotation(self, *, test: bool) -> None:
        cfg = self._config()
        pending = self._pending_rotation
        self._pending_rotation = None
        if test:
            pick = self._compute_rotation(cfg, test=True)
        else:
            pick = pending if pending is not None else self._compute_rotation(cfg)
            self._last.update({"effect": pick["effect"], "color": pick["color"], "corner": pick["corner"],
                               "sound_start": pick["start_sound"], "sound_end": pick["end_sound"]})
        self._active_effect = pick["effect"]
        self._active_color = pick["color"]
        self._active_corner = pick["corner"]
        self._active_start_sound = pick["start_sound"]
        self._active_end_sound = pick["end_sound"]
        self._rotation_sig = self._rotation_signature(cfg)

    def _clock(self) -> float:
        return self._ended_at if self._ended_at is not None else time.monotonic()

    def _progress(self) -> float:
        return max(0.0, min(1.0, (self._clock() - self._start) / self._duration))

    def _remaining(self) -> float:
        return max(0.0, self._duration - (self._clock() - self._start))

    def _start_visuals(self, force_mode: Optional[str] = None) -> None:
        cfg = self._config()
        mode = force_mode or (self._effective_mode() if cfg.visuals_enabled else "audio_only")
        self._layout_sig = self._layout_signature(cfg)
        ambient, top_bar, countdown = hud_layers(mode, cfg)
        corner = self._effective_corner()
        log.info(
            "Visuals: effect=%s mode=%s color=%s corner=%s period=%s ambient=%s "
            "bar=%s panel=%s hud_screen=%s effect_screens=%s exclude=%s",
            self._active_effect, mode, self._effective_color(), corner, cfg.rotation_period,
            ambient, top_bar, countdown, cfg.hud_screen, cfg.effect_screens, cfg.exclude_from_capture,
        )
        if ambient or top_bar or countdown:
            self._overlays.show(ambient, top_bar, countdown)
        # Audio Only without the panel: nothing is drawn

    def _stop_visuals(self, finale: bool = False) -> None:
        self._overlays.hide(finale=finale)

    def _prepare_sounds(self, cfg: Config) -> None:
        self._chime.prepare((self._sound_pool(cfg, "start")[0], cfg.custom_sound_path),
                            (self._sound_pool(cfg, "end")[0], cfg.custom_sound_end_path), cfg.sound_volume)

    def _play(self, kind: str) -> None:
        cfg = self._config()
        if not cfg.sound_enabled:
            log.debug("Sound %s skipped (muted)", kind)
            return
        if self._in_meeting and cfg.call_mutes_sound:
            log.info("In a meeting — %s chime muted", kind)
            return
        if kind == "start":
            sid = self._active_start_sound or self._sound_pool(cfg, "start")[0]
            path = cfg.custom_sound_path
        else:
            sid = self._active_end_sound or self._sound_pool(cfg, "end")[0]
            path = cfg.custom_sound_end_path
        log.debug("Playing %s sound: %s (vol=%d%%)", kind, sid, cfg.sound_volume)
        self._chime.play(kind, sid, path, cfg.sound_volume)
