"""Application controller: wiring, lifecycle and crash-safe cleanup."""
from __future__ import annotations

import atexit
import faulthandler
import gc
import logging
import signal
import sys
import time
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from typing import Optional

from PyQt6.QtCore import QLibraryInfo, QObject, QTimer, QTranslator, QUrl
from PyQt6.QtGui import QDesktopServices, QIcon
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QSystemTrayIcon

from . import __version__, autostart, i18n, win32
from .activity import ActivityMonitor
from .config import Config, ConfigStore, active_hotkeys
from .effects import EffectController
from .hotkeys import HotkeyManager
from .i18n import tr
from .magnification import recover_stale_state
from .overlays import describe_screens
from .first_run_dialog import FirstRunDialog
from .paths import ASSETS_DIR, CONFIG_PATH, GRAYSCALE_FLAG, IS_FROZEN, LEGACY_CONFIG_PATH, LOG_PATH, ensure_dirs
from .settings_dialog import SettingsDialog
from .shake import ShakeDetector
from .theme import apply_app_theme
from .timer_engine import BreakTimer, EngineState
from .tray import TrayController
from .updater import CHECK_INTERVAL_S, UpdateChecker, UpdateInfo, launch_installer
from .watchdog import spawn_watchdog

log = logging.getLogger("app")

TEST_BREAK_SECONDS = 5.0
# Startup (imports, Qt init, first paint) touches many pages that are never used
# again. Windows keeps them in the working set until memory gets tight, so Task
# Manager shows ~40 MB. Trimming once after startup brings the idle figure down to
# the real steady-state size right away instead of after the first settings window.
STARTUP_TRIM_MS = 8000
MUTEX_NAME = "Local\\SoftglowBreak.SingleInstance.v1"


class SoftglowBreakApp(QObject):
    def __init__(self, qapp: QApplication) -> None:
        super().__init__()
        self._qapp = qapp
        self._qt_translator: Optional[QTranslator] = None
        self._store = ConfigStore(CONFIG_PATH, LEGACY_CONFIG_PATH)
        self.config: Config = self._store.load()
        self._set_language(self.config.language)
        self._shut_down = False
        self._settings: Optional[SettingsDialog] = None
        self._first_run: Optional[FirstRunDialog] = None
        self._first_run_autostart = False
        self._settings_autostart = False
        self._recording_hotkey = False
        self._started = False

        provider = lambda: self.config  # noqa: E731 — always the live config

        self.activity = ActivityMonitor(provider, self)
        self.engine = BreakTimer(provider, self.activity, self)
        self.effects = EffectController(provider, self)
        self.hotkeys = HotkeyManager(self)
        self.shake = ShakeDetector(self)
        self.updater = UpdateChecker(self)
        self.tray = TrayController(provider, self.effects.grayscale_available, self)

        # Engine → effects / UI
        self.engine.break_started.connect(lambda secs: self.effects.start_break(secs))
        self.engine.break_finished.connect(lambda done: self.effects.end_break(play_sound=done))
        self.engine.status_changed.connect(self._on_status)
        self.engine.micro_started.connect(lambda _secs: self.effects.start_micro())
        self.engine.micro_finished.connect(self.effects.end_micro)
        self.effects.warning.connect(lambda msg: self.tray.show_message(tr("app.name"), msg, True))
        self.effects.end_requested.connect(self._skip)   # same as the skip hotkey
        self.effects.postpone_requested.connect(self._postpone_from_hud)
        self.effects.released.connect(self._schedule_trim)

        # UI → engine / effects
        self.tray.break_now_requested.connect(self.engine.break_now)
        self.tray.skip_requested.connect(self._skip)
        self.tray.postpone_requested.connect(self._postpone)
        self.tray.pause_requested.connect(self.engine.pause)
        self.tray.resume_requested.connect(self.engine.resume)
        self.tray.test_requested.connect(self._test_break)
        self.tray.restore_colors_requested.connect(self._restore_colors)
        self.tray.mode_selected.connect(self._set_mode)
        self.tray.sound_toggle_requested.connect(self._toggle_sound)
        self.tray.update_requested.connect(self._install_update)
        self.tray.settings_requested.connect(self._open_settings)
        self.tray.quit_requested.connect(self._qapp.quit)

        self.updater.update_available.connect(self._on_update_available)
        self.updater.check_finished.connect(self._on_update_check_finished)
        self.updater.download_progress.connect(self._on_update_progress)
        self.updater.download_ready.connect(self._on_update_ready)
        self.updater.download_failed.connect(self._on_update_failed)
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(3600 * 1000)  # hourly re-check for daily cadence
        self._update_timer.timeout.connect(self._maybe_check_updates)

        self.hotkeys.activated.connect(self._on_hotkey)
        self.shake.shake_detected.connect(self._on_shake_postpone)

        autostart.refresh()  # keep the Run entry pointing at the current location

        self.tray.show()
        if self.config.first_run_done:
            self._start_monitoring()
        else:
            log.info("First run detected — opening welcome setup")
            QTimer.singleShot(0, self._open_first_run)

    def _start_monitoring(self) -> None:
        if self._started or self._shut_down:
            return
        self._started = True
        self._register_hotkeys()
        self.activity.start()
        self.engine.start()
        c = self.config
        log.info(
            "Ready: mode=%s effects=[%s] work=%gm break=%gm idle=%gm warn=%ds micro=%s "
            "call_keep=%s call_mute=%s hud_screen=%s effect_screens=%s exclude=%s "
            "sound=%s lang=%s gray_ok=%s screens=[%s]",
            c.visual_mode, c.rotate_effects_pool, c.work_minutes, c.break_minutes, c.idle_reset_minutes,
            c.warning_seconds, c.micro_enabled, c.call_keeps_timer, c.call_mutes_sound,
            c.hud_screen, c.effect_screens, c.exclude_from_capture,
            c.sound_enabled, c.language, self.effects.grayscale_available, describe_screens(),
        )
        QTimer.singleShot(STARTUP_TRIM_MS, self._trim_memory)
        self._update_timer.start()
        QTimer.singleShot(15_000, self._maybe_check_updates)

    # -------------------------------------------------------------- language
    def _set_language(self, code: str) -> None:
        i18n.set_language(code)
        if self._qt_translator is not None:
            self._qapp.removeTranslator(self._qt_translator)
            self._qt_translator = None
        if code != "en":  # Qt's own dialogs (color picker etc.), when the translation ships with Qt
            translator = QTranslator(self)
            path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if translator.load(f"qtbase_{code}", path):
                self._qapp.installTranslator(translator)
                self._qt_translator = translator

    # ------------------------------------------------------------- status
    def _on_status(self, st) -> None:
        self.tray.update_status(st, self.effects.test_active)
        self.effects.set_in_meeting(st.in_meeting)
        self.effects.set_since_break(st.since_break_s, st.skipped_streak)
        w = self.config.warning_seconds
        working = st.state in (EngineState.WORKING, EngineState.IDLE_MEDIA, EngineState.CALL)
        warn = working and not self.effects.test_active and w > 0 and st.remaining_s <= w
        in_break = st.state is EngineState.BREAK
        self.effects.set_warning(warn)
        self.shake.set_active((warn or in_break) and self.config.shake_to_postpone)

    # ------------------------------------------------------------- actions
    def _dismiss_test(self) -> bool:
        if self.effects.test_active and self.engine.state is not EngineState.BREAK:
            self.effects.end_break(play_sound=False)
            return True
        return False

    def _skip(self) -> None:
        if not self._dismiss_test():
            self.engine.skip()

    def _postpone(self, seconds: int, *, corner: Optional[str] = None) -> None:
        self._dismiss_test()
        mins = max(1, round(seconds / 60))
        if self.engine.state not in (EngineState.PAUSED, EngineState.QUIET):
            self.effects.show_postpone_toast(mins, corner)
        self.engine.postpone(seconds)

    def _postpone_default(self) -> None:
        self._postpone(self.config.postpone_minutes * 60)

    def _postpone_from_hud(self) -> None:
        # Dismissing a 5 s test preview must not shift the real work timer.
        if self._dismiss_test():
            return
        # Show the confirmation pill right where the user clicked the HUD button.
        corner = self.effects.current_corner()
        self._postpone(self.config.postpone_minutes * 60, corner=corner)

    def _on_shake_postpone(self) -> None:
        mins = self.config.postpone_minutes
        in_break = self.engine.state is EngineState.BREAK
        log.info("%s dismissed by mouse shake — postponing +%dm",
                 "Break" if in_break else "Warning", mins)
        self.shake.set_active(False)
        self.effects.show_postpone_toast(mins)
        if not in_break:
            self.effects.dismiss_warning_elastic()
        self._dismiss_test()
        self.engine.postpone(mins * 60)

    def _test_break(self) -> None:
        if self.engine.state is EngineState.BREAK:
            return
        self.effects.start_break(TEST_BREAK_SECONDS, test=True)

    def _restore_colors(self) -> None:
        ok = self.effects.restore_colors()
        self.tray.show_message(tr("app.name"), tr("msg.colors_restored" if ok else "msg.colors_failed"),
                               warning=not ok)

    def _set_mode(self, mode: str) -> None:
        if mode == "audio_only":
            if self.config.visual_mode != "audio_only":
                self._apply_config(replace(self.config, visual_mode="audio_only"))
                if self._settings is not None:
                    self._settings.set_visual_mode("audio_only")
            return
        if mode != self.config.visual_mode or self.config.rotate_effects_pool != mode:
            self._apply_config(replace(self.config, visual_mode=mode, rotate_effects_pool=mode))
            if self._settings is not None:
                self._settings.set_visual_mode(mode)

    def _maybe_check_updates(self) -> None:
        if self._shut_down or not self.config.check_updates:
            return
        if time.time() - self.config.last_update_check >= CHECK_INTERVAL_S:
            self.updater.check_async(manual=False)

    def _check_updates_manual(self) -> None:
        self.updater.check_async(manual=True)

    def _on_update_available(self, info: UpdateInfo) -> None:
        self.tray.set_update(info.version)
        if self._settings is not None:
            self._settings.set_update_available(info.version)

    def _on_update_check_finished(self, ok: bool, status: str) -> None:
        if ok:
            self.config = replace(self.config, last_update_check=time.time())
            self._store.save(self.config)
        if self._settings is not None and status != "available":
            self._settings.set_update_check_result(status)

    def _install_update(self) -> None:
        info = self.updater.latest
        if info is None:
            return
        if not IS_FROZEN or not info.installer_url:
            self.tray.show_message(tr("app.name"), tr("upd.source_msg", ver=info.version))
            QDesktopServices.openUrl(QUrl(info.page_url))
            return
        self.tray.set_update(info.version, 0)
        if self._settings is not None:
            self._settings.set_update_progress(0)
        self.updater.download_async(info)

    def _on_update_progress(self, pct: int) -> None:
        info = self.updater.latest
        if info is not None:
            self.tray.set_update(info.version, pct)
        if self._settings is not None:
            self._settings.set_update_progress(pct)

    def _on_update_ready(self, path: str) -> None:
        try:
            launch_installer(path)
        except OSError as exc:
            self._on_update_failed(str(exc))
            return
        self._qapp.quit()

    def _on_update_failed(self, err: str) -> None:
        info = self.updater.latest
        if info is not None:
            self.tray.set_update(info.version)
        self.tray.show_message(tr("app.name"), tr("upd.failed", err=err), warning=True)
        if self._settings is not None:
            self._settings.set_update_failed(err)

    def _toggle_sound(self) -> None:
        on = not self.config.sound_enabled
        self._apply_config(replace(self.config, sound_enabled=on))
        if self._settings is not None:
            self._settings.set_sound_enabled(on)

    def _on_hotkey(self, name: str) -> None:
        # Keep hotkeys quiet (no system notifications); only postpone shows the
        # compact click-through '+N min' confirmation pill.
        if name == "skip":
            self._skip()
        elif name == "pause":
            self.engine.pause(self.config.pause_hotkey_minutes * 60)
        elif name == "postpone":
            self._postpone_default()
        elif name == "break_now":
            self.engine.break_now()

    def _register_hotkeys(self) -> None:
        # Only enabled hotkeys are registered, so disabled combinations stay free
        # for other apps.
        errors = self.hotkeys.register_all(active_hotkeys(self.config))
        if errors:
            self.tray.show_message(tr("hk.fail_title"), "\n".join(errors), warning=True)

    def _apply_config(self, new: Config) -> None:
        old = self.config
        self.config = new
        self._store.save(new)
        language_changed = old.language != new.language
        if language_changed:
            self._set_language(new.language)
            self.tray.retranslate()
        self.engine.config_changed()
        self.effects.on_config_changed()
        self.tray.set_mode(new.visual_mode)
        self.tray.set_sound(new.sound_enabled)
        if self._started and active_hotkeys(old) != active_hotkeys(new):
            self._register_hotkeys()

    def _open_first_run(self) -> None:
        if self._first_run is not None or self._shut_down:
            return
        self._first_run_autostart = autostart.is_enabled()
        dlg = FirstRunDialog(
            self.config,
            self.effects.grayscale_available,
            True,  # autostart switch is active by default on the welcome screen
            preview_effect=lambda mode, style, color: self.effects.preview_effect(mode, style, color),
        )
        dlg.finished.connect(self._on_first_run_finished)
        self._first_run = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_first_run_finished(self, result: int) -> None:
        dlg = self._first_run
        if dlg is None:
            return
        self._first_run = None
        open_more = False
        try:
            if result == QDialog.DialogCode.Accepted:
                self._apply_config(dlg.result_config())
                wanted = dlg.autostart_requested()
                if wanted != self._first_run_autostart:
                    try:
                        autostart.set_enabled(wanted)
                    except OSError as exc:
                        self.tray.show_message(tr("app.name"), tr("msg.autostart_failed", err=str(exc)), True)
                open_more = dlg.open_more_settings()
            else:
                # Closed with X / Esc: mark done so it doesn't nag on every launch,
                # keeping defaults (and any live language change the user made).
                self._apply_config(replace(self.config, first_run_done=True, language=dlg.selected_language()))
        finally:
            dlg.hide()
            dlg.deleteLater()
            del dlg
            self._start_monitoring()
            self._schedule_trim()
        if open_more and not self._shut_down:
            self._open_settings()

    def _open_settings(self) -> None:
        """Non-modal and single-instance: breaks, the countdown button and the global
        hotkeys keep working while the window is open."""
        if self._first_run is not None:
            self._first_run.showNormal()
            self._first_run.raise_()
            self._first_run.activateWindow()
            return
        if self._settings is not None:
            self._settings.showNormal()
            self._settings.raise_()
            self._settings.activateWindow()
            return
        self._settings_autostart = autostart.is_enabled()
        dlg = SettingsDialog(
            self.config,
            self.effects.grayscale_available,
            self._settings_autostart,
            lambda sid, path, vol, kind: self.effects.preview_sound(kind, sid, path, vol),
            self._on_hotkey_recording,
            preview_effect=lambda mode, style, color: self.effects.preview_effect(mode, style, color),
            preview_warning=lambda: self.effects.preview_warning(),
            on_check_updates=self._check_updates_manual,
            on_install_update=self._install_update,
            available_update_version=(self.updater.latest.version if self.updater.latest else None),
        )
        dlg.finished.connect(self._on_settings_finished)
        self._settings = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_settings_finished(self, result: int) -> None:
        dlg = self._settings
        if dlg is None:
            return
        self._settings = None
        factory_reset = False
        try:
            if dlg.factory_reset_requested():
                factory_reset = True
            elif result == QDialog.DialogCode.Accepted:
                self._apply_config(dlg.result_config())
                wanted = dlg.autostart_requested()
                if wanted != self._settings_autostart:
                    try:
                        autostart.set_enabled(wanted)
                    except OSError as exc:
                        self.tray.show_message(tr("app.name"), tr("msg.autostart_failed", err=str(exc)), True)
        finally:
            if self._recording_hotkey:
                self._recording_hotkey = False
                self._register_hotkeys()
            # The dialog has no parent, so nothing else would ever free it: delete the
            # C++ object explicitly, drop the last Python reference and collect the
            # reference cycles created by its signal lambdas.
            dlg.hide()
            dlg.deleteLater()
            del dlg
            self._schedule_trim()
        if factory_reset and not self._shut_down:
            self._dismiss_test()
            self._apply_config(Config(first_run_done=False).validated())
            self._open_first_run()

    def _on_hotkey_recording(self, active: bool) -> None:
        """A shortcut field gained/lost focus. Global hotkeys swallow their key
        combination system-wide, so they are released only while a field records."""
        if active == self._recording_hotkey:
            return
        self._recording_hotkey = active
        if active:
            self.hotkeys.unregister_all()
        else:
            self._register_hotkeys()

    def _schedule_trim(self) -> None:
        # Let deleteLater() run first, then collect cycles and return the freed pages.
        QTimer.singleShot(1500, self._trim_memory)

    def _trim_memory(self) -> None:
        if self._shut_down:
            return
        gc.collect()
        win32.trim_working_set()

    # ------------------------------------------------------------ lifecycle
    def shutdown(self) -> None:
        """Idempotent; safe to call from atexit, aboutToQuit, finally, excepthook."""
        if self._shut_down:
            return
        self._shut_down = True
        for step in (self.engine.stop, self.activity.stop, self._update_timer.stop,
                     lambda: self.shake.set_active(False),
                     self.effects.shutdown, self.hotkeys.shutdown, self.tray.hide):
            try:
                step()
            except Exception:
                log.exception("Cleanup step failed: %s", getattr(step, "__name__", step))
        log.info("Shutdown complete")


# ---------------------------------------------------------------------------
_crash_log_file = None


def _setup_logging() -> None:
    global _crash_log_file
    ensure_dirs()
    handler = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=2, encoding="utf-8")
    handlers: list[logging.Handler] = [handler]
    if sys.stderr is not None:  # None under pythonw / --windowed builds
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
    )
    try:  # dump native tracebacks on hard crashes (cap size so it cannot grow forever)
        crash_path = LOG_PATH.with_suffix(".crash.log")
        mode = "w" if crash_path.exists() and crash_path.stat().st_size > 1_048_576 else "a"
        _crash_log_file = open(crash_path, mode, encoding="utf-8")
        faulthandler.enable(_crash_log_file)
    except OSError:
        pass


def _close_crash_log() -> None:
    global _crash_log_file
    if _crash_log_file is not None:
        try:
            faulthandler.disable()
            _crash_log_file.close()
        except Exception:
            pass
        _crash_log_file = None


def run_app() -> int:
    _setup_logging()
    log.info("Starting Softglow Break %s", __version__)
    i18n.set_language(i18n.detect_language())  # until the config is loaded

    mutex = win32.acquire_single_instance(MUTEX_NAME)
    qapp = QApplication(sys.argv)
    qapp.setApplicationName("Softglow Break")
    for icon_path in (ASSETS_DIR / "app.ico", ASSETS_DIR / "logo.png"):
        if icon_path.is_file():
            icon = QIcon(str(icon_path))
            if not icon.isNull():
                qapp.setWindowIcon(icon)
                break
    qapp.setQuitOnLastWindowClosed(False)  # tray app: closing dialogs must not quit
    apply_app_theme(qapp)                  # dark Fusion for every window and dialog

    if mutex is None:
        QMessageBox.information(None, tr("app.name"), tr("app.already_running"))
        return 0
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, tr("app.name"), tr("app.no_tray"))
        return 1

    # Undo a grayscale screen left behind by a previous hard crash.
    recover_stale_state(GRAYSCALE_FLAG)
    watchdog_proc = spawn_watchdog(GRAYSCALE_FLAG)  # noqa: F841 (kept alive by OS)

    controller: Optional[SoftglowBreakApp] = None

    def cleanup() -> None:
        if controller is not None:
            controller.shutdown()
        _close_crash_log()

    atexit.register(cleanup)
    qapp.aboutToQuit.connect(cleanup)

    def excepthook(exc_type, exc, tb) -> None:
        # Overriding sys.excepthook also stops PyQt6 from calling qFatal()/abort
        # on exceptions raised inside slots.
        log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        if controller is not None:
            try:
                controller.effects.emergency_reset()
            except Exception:
                pass

    sys.excepthook = excepthook

    # Ctrl+C / Ctrl+Break in a console → clean quit. Signal handlers only set a
    # flag; the pulse timer calls qapp.quit() safely from the Qt event loop.
    quit_flag = [False]

    def _on_signal(*_args) -> None:
        quit_flag[0] = True

    def _poll_signal() -> None:
        if quit_flag[0]:
            log.info("Termination signal received — quitting")
            qapp.quit()

    for sig in (signal.SIGINT, getattr(signal, "SIGBREAK", None)):
        if sig is not None:
            signal.signal(sig, _on_signal)
    pulse = QTimer()
    pulse.start(500)
    pulse.timeout.connect(_poll_signal)

    try:
        controller = SoftglowBreakApp(qapp)
        return qapp.exec()
    finally:
        cleanup()
