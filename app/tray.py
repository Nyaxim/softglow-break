"""Module D.1 — tray icon, left-click flyout dashboard, right-click menu (UA/EN)."""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PyQt6.QtCore import QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QColor, QCursor, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QProgressBar,
    QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .config import ROTATE_DEFAULT_MODES, Config, active_effect_tokens
from .i18n import format_elapsed_short, mode_label, state_label, tr
from .icons import skip_icon, speaker_icon, start_icon
from .theme import (
    ACCENT, ACCENT_TEXT, AURORA_GRAD_QSS, BG_GRAD_QSS, BORDER, BORDER_WARM,
    BTN_GRAD_QSS, BTN_HOVER_GRAD_QSS, MUTED, PRIMARY_GRAD_QSS,
    PRIMARY_HOVER_GRAD_QSS, TEXT,
)
from .timer_engine import EngineState, EngineStatus

STATE_COLORS = {
    EngineState.WORKING: "#4CC38A",     # calm green: timer running normally
    EngineState.IDLE_MEDIA: "#5B9EFF",  # cool blue: fullscreen video
    EngineState.BREAK: "#2EC4B6",       # soft teal: break active
    EngineState.PAUSED: "#9AA0A6",      # neutral gray: paused
    EngineState.AWAY: "#636973",        # dim gray: away (reset)
    EngineState.QUIET: "#636973",       # dim gray: outside working hours
    EngineState.CALL: "#9B7BFF",        # soft violet: in a call
}
# (label key, seconds). None = until the app / Windows restarts (kept only in memory).
PAUSE_OPTIONS: list[tuple[str, Optional[int]]] = [
    ("pause.30m.long", 30 * 60),
    ("pause.1h.long", 60 * 60),
    ("pause.2h.long", 2 * 60 * 60),
    ("pause.restart.long", None),
]
POSTPONE_MINUTES = (5, 10, 15, 30)


def format_duration(seconds: float) -> str:
    s = max(0, int(math.ceil(seconds - 1e-6)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def render_tray_icon(state: EngineState, progress: float, size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64.0, size / 64.0)  # geometry below is designed on a 64px grid
    rect = QRectF(7, 7, 50, 50)
    color = QColor(STATE_COLORS[state])

    p.setPen(QPen(QColor(160, 160, 160, 110), 8))
    p.drawEllipse(rect)
    pen = QPen(color, 8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(rect, 90 * 16, -int(360 * 16 * max(0.0, min(1.0, progress))))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if state is EngineState.PAUSED:
        p.drawRoundedRect(QRectF(23, 21, 7, 22), 2, 2)
        p.drawRoundedRect(QRectF(34, 21, 7, 22), 2, 2)
    else:
        p.drawEllipse(QRectF(24, 24, 16, 16))
    p.end()
    return QIcon(pm)


FLYOUT_QSS = f"""
QFrame#card {{ background:{BG_GRAD_QSS}; border:1px solid {BORDER}; border-radius:12px; }}
QFrame#divider {{ background:rgba(255, 255, 255, 0.08); border:none; max-height:1px; min-height:1px; }}
QLabel {{ color:{TEXT}; }}
QLabel#title {{ font-size:13px; font-weight:600; color:#F3F5F8; }}
QLabel#countdown {{ font-size:34px; font-weight:600; color:#FFF7E8; }}
QLabel#caption {{ color:{MUTED}; font-size:11px; }}
QLabel#inline {{ color:{MUTED}; font-size:12px; }}
QPushButton {{ background:{BTN_GRAD_QSS}; color:{TEXT}; border:1px solid {BORDER};
              border-radius:7px; padding:6px 10px; }}
QPushButton:hover {{ background:{BTN_HOVER_GRAD_QSS}; border-color:{BORDER_WARM}; }}
QPushButton:pressed {{ background:#22262D; border-color:{ACCENT}; }}
QPushButton:disabled {{ color:#5F6368; }}
QPushButton#primary {{ background:{PRIMARY_GRAD_QSS}; color:{ACCENT_TEXT}; border:none; font-weight:600; }}
QPushButton#primary:hover {{ background:{PRIMARY_HOVER_GRAD_QSS}; }}
QPushButton#primary:pressed {{ background:{ACCENT}; }}
QPushButton#primary:disabled {{ background:#2B3038; color:#5F6368; }}
/* postpone chips: outline only, so they never look like the main actions */
QPushButton#chip {{ background:transparent; color:#D4D8DF; border:1px solid {BORDER};
                   border-radius:13px; padding:4px 0px; }}
QPushButton#chip:hover {{ background:rgba(255, 179, 71, 0.12); border-color:{BORDER_WARM}; color:#FFF4DE; }}
QPushButton#chip:disabled {{ color:#4A4F57; border-color:#2E333B; }}
/* dropdown buttons (pause / effect): text and arrow are child labels with their own
   margins, because the style ignores text padding on buttons that own a menu */
QPushButton#drop {{ padding:0px; min-height:30px; }}
QPushButton#drop::menu-indicator {{ image:none; width:0px; }}
QLabel#dropText {{ color:{TEXT}; background:transparent; }}
QLabel#dropArrow {{ color:{MUTED}; background:transparent; }}
/* compact update pill between title and mute button */
QPushButton#updateChip {{ background:rgba(255, 179, 71, 0.16); color:#FFD08A;
    border:1px solid rgba(255, 179, 71, 0.55); border-radius:9px;
    padding:2px 8px; font-size:11px; font-weight:600; }}
QPushButton#updateChip:hover {{ background:rgba(255, 179, 71, 0.28); color:#FFF7E8; border-color:{ACCENT}; }}
QPushButton#updateChip:disabled {{ color:{MUTED}; border-color:{BORDER}; background:transparent; }}
/* icon-only toggle (sound on / off) next to the status pill */
QPushButton#iconBtn {{ background:transparent; border:none; border-radius:6px; padding:3px; }}
QPushButton#iconBtn:hover {{ background:rgba(255, 179, 71, 0.14); }}
/* footer: low-emphasis text buttons */
QPushButton#flat {{ background:transparent; border:none; color:{MUTED}; padding:4px 0px; }}
QPushButton#flat:hover {{ color:{ACCENT}; }}
QProgressBar {{ background:#252A33; border:none; border-radius:2px; }}
QProgressBar::chunk {{ border-radius:2px; }}
QMenu {{ background:#22262E; color:{TEXT}; border:1px solid {BORDER}; padding:4px; }}
QMenu::item {{ padding:5px 18px 5px 22px; border-radius:5px; }}
QMenu::item:selected {{ background:rgba(255, 179, 71, 0.20); color:#FFF7E8; }}
QMenu::item:disabled {{ color:#5F6368; }}
"""


class TrayFlyout(QWidget):
    """Left-click dashboard. Layout, top to bottom:
        header · countdown · progress
        [Break now] [Skip]               (or [Resume] while paused)
        Postpone  (+5) (+10) (+15) (+30)  — outline chips, one line
        ─────────
        [Pause ▾] [Effect: … ▾]           — dropdowns: used less often
        Settings…                    Quit — low-emphasis footer
    """

    break_now_clicked = pyqtSignal()
    skip_clicked = pyqtSignal()
    postpone_clicked = pyqtSignal(int)      # seconds
    pause_clicked = pyqtSignal(object)      # seconds or None
    resume_clicked = pyqtSignal()
    mode_changed = pyqtSignal(str)
    sound_toggled = pyqtSignal()
    update_clicked = pyqtSignal()
    settings_clicked = pyqtSignal()
    quit_clicked = pyqtSignal()

    def __init__(self, grayscale_available: bool) -> None:
        # Qt.Popup: closes on any outside click. Focus here is fine — the user
        # explicitly clicked the tray icon (overlays are the no-focus part).
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(FLYOUT_QSS)
        self.setFixedWidth(340)
        self._hidden_at = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(objectName="card")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 10)
        lay.setSpacing(0)   # explicit addSpacing() below keeps the rhythm even

        # --- status
        header = QHBoxLayout()
        header.addWidget(QLabel(tr("app.name"), objectName="title"))
        header.addStretch(1)
        self._update_btn = QPushButton(objectName="updateChip")
        self._update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_btn.setVisible(False)
        self._update_btn.clicked.connect(self.update_clicked)
        header.addWidget(self._update_btn)
        header.addSpacing(6)
        self._sound_btn = QPushButton(objectName="iconBtn")
        self._sound_btn.setIconSize(QSize(18, 18))
        self._sound_btn.setFixedSize(28, 26)
        self._sound_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sound_btn.clicked.connect(self.sound_toggled)
        header.addWidget(self._sound_btn)
        header.addSpacing(6)
        self._pill = QLabel()
        header.addWidget(self._pill)
        lay.addLayout(header)
        lay.addSpacing(4)

        self._countdown = QLabel("--:--", objectName="countdown")
        self._caption = QLabel("", objectName="caption")
        self._caption.setWordWrap(True)
        self._since = QLabel("", objectName="caption")
        self._since.setVisible(False)
        lay.addWidget(self._countdown)
        lay.addWidget(self._caption)
        lay.addWidget(self._since)
        lay.addSpacing(8)

        self._progress = QProgressBar()
        self._progress.setRange(0, 1000)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(4)
        lay.addWidget(self._progress)
        lay.addSpacing(14)

        # --- main actions
        main_row = QHBoxLayout()
        main_row.setSpacing(8)
        self._break_now = QPushButton(tr("flyout.break_now"), objectName="primary")
        self._break_now.setToolTip(tr("flyout.break_now_tip"))
        self._break_now.setIcon(start_icon(ACCENT_TEXT))
        self._break_now.setIconSize(QSize(13, 13))
        self._break_now.setLayoutDirection(Qt.LayoutDirection.RightToLeft)   # icon after the text
        self._break_now.clicked.connect(self.break_now_clicked)
        self._resume = QPushButton(tr("flyout.resume"), objectName="primary")
        self._resume.clicked.connect(self.resume_clicked)
        self._skip = QPushButton(tr("flyout.skip_next"))
        # Same icon as the skip button on the on-screen countdown.
        self._skip.setIcon(skip_icon())
        self._skip.setIconSize(QSize(14, 14))
        self._skip.setLayoutDirection(Qt.LayoutDirection.RightToLeft)        # icon after the text
        self._skip.clicked.connect(self.skip_clicked)
        main_row.addWidget(self._break_now, 1)
        main_row.addWidget(self._resume, 1)
        main_row.addWidget(self._skip, 1)
        lay.addLayout(main_row)
        lay.addSpacing(10)

        # --- postpone: label + chips on one line (chips share the row width, so the
        # row lines up with the buttons above and below)
        postpone_row = QHBoxLayout()
        postpone_row.setSpacing(6)
        self._postpone_label = QLabel(tr("flyout.postpone_inline"), objectName="inline")
        postpone_row.addWidget(self._postpone_label)
        postpone_row.addSpacing(4)
        self._postpone_buttons: list[QPushButton] = []
        for minutes in POSTPONE_MINUTES:
            btn = QPushButton(tr("flyout.postpone_btn", m=minutes), objectName="chip")
            btn.clicked.connect(lambda _=False, m=minutes: self.postpone_clicked.emit(m * 60))
            postpone_row.addWidget(btn, 1)
            self._postpone_buttons.append(btn)
        lay.addLayout(postpone_row)

        divider = QFrame(objectName="divider")
        lay.addSpacing(12)
        lay.addWidget(divider)
        lay.addSpacing(12)

        # --- pause + effect dropdowns
        drop_row = QHBoxLayout()
        drop_row.setSpacing(8)
        self._pause_btn, self._pause_text = self._drop_button(tr("flyout.pause_btn"))
        pause_menu = QMenu(self._pause_btn)
        pause_menu.setStyleSheet(FLYOUT_QSS)
        for label_key, seconds in PAUSE_OPTIONS:
            act = pause_menu.addAction(tr(label_key))
            act.triggered.connect(lambda _=False, s=seconds: self.pause_clicked.emit(s))
        self._pause_btn.setMenu(pause_menu)

        self._mode_btn, self._mode_text = self._drop_button("")
        mode_menu = QMenu(self._mode_btn)
        mode_menu.setStyleSheet(FLYOUT_QSS)
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_actions: dict[str, QAction] = {}
        for m in (*ROTATE_DEFAULT_MODES, "audio_only"):
            act = mode_menu.addAction(mode_label(m))
            act.setCheckable(True)
            act.setEnabled(m != "grayscale" or grayscale_available)
            act.triggered.connect(lambda _=False, mode=m: self._on_mode_picked(mode))
            self._mode_group.addAction(act)
            self._mode_actions[m] = act
        self._mode_btn.setMenu(mode_menu)
        drop_row.addWidget(self._pause_btn, 2)
        drop_row.addWidget(self._mode_btn, 3)
        lay.addLayout(drop_row)
        lay.addSpacing(8)

        # --- footer (text buttons without side padding, so they line up with the edges)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        settings = QPushButton(tr("flyout.settings"), objectName="flat")
        settings.clicked.connect(self.settings_clicked)
        quit_btn = QPushButton(tr("flyout.quit"), objectName="flat")
        quit_btn.clicked.connect(self.quit_clicked)
        footer.addWidget(settings)
        footer.addStretch(1)
        footer.addWidget(quit_btn)
        lay.addLayout(footer)

    def _on_mode_picked(self, mode: str) -> None:
        self.set_mode(mode)
        self.mode_changed.emit(mode)

    @staticmethod
    def _drop_button(text: str) -> tuple[QPushButton, QLabel]:
        """Button that opens a menu: left-aligned text with a margin, arrow on the right."""
        btn = QPushButton(objectName="drop")
        lay = QHBoxLayout(btn)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(6)
        label = QLabel(text, objectName="dropText")
        arrow = QLabel("▾", objectName="dropArrow")
        for w in (label, arrow):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(label, 1)
        lay.addWidget(arrow)
        return btn, label

    def set_sound(self, on: bool) -> None:
        self._sound_btn.setIcon(speaker_icon(on, "#E8EAED" if on else "#9AA0A6"))
        self._sound_btn.setToolTip(tr("flyout.sound_on" if on else "flyout.sound_off"))

    def set_update(self, version: Optional[str], downloading_pct: Optional[int] = None) -> None:
        if not version:
            self._update_btn.setVisible(False)
            return
        if downloading_pct is not None:
            self._update_btn.setText(f"{downloading_pct}%")
            self._update_btn.setEnabled(False)
        else:
            self._update_btn.setText(tr("upd.btn_short", ver=version))
            self._update_btn.setEnabled(True)
        self._update_btn.setToolTip(tr("upd.tip", ver=version))
        self._update_btn.setVisible(True)

    def set_mode(self, mode: str, rotation_count: int = 1) -> None:
        if mode != "audio_only" and rotation_count >= 2:
            for act in self._mode_actions.values():
                act.setChecked(False)
            self._mode_text.setText(tr("flyout.effect_btn", mode=tr("flyout.effect_rotation", n=rotation_count)))
        elif mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)
            self._mode_text.setText(tr("flyout.effect_btn", mode=mode_label(mode)))

    def set_status(self, st: EngineStatus, show_since: bool = True) -> None:
        color = STATE_COLORS[st.state]
        self._pill.setText(state_label(st.state.name))
        if st.state is EngineState.WORKING:
            self._pill.setStyleSheet(
                f"background:{color}; color:#0D1F16; border-radius:9px; padding:2px 10px; font-weight:600;"
            )
            self._progress.setStyleSheet(f"QProgressBar::chunk {{ background:{AURORA_GRAD_QSS}; border-radius:2px; }}")
        else:
            self._pill.setStyleSheet(
                f"background:{color}; color:#111; border-radius:9px; padding:2px 10px; font-weight:600;"
            )
            self._progress.setStyleSheet(f"QProgressBar::chunk {{ background:{color}; border-radius:2px; }}")
        self._progress.setValue(int(st.progress * 1000))

        paused = st.state is EngineState.PAUSED
        in_break = st.state is EngineState.BREAK
        quiet = st.state is EngineState.QUIET
        if quiet:
            self._countdown.setText("--:--")
            self._caption.setText(tr("cap.quiet"))
        elif paused:
            if st.pause_remaining_s is None:
                self._countdown.setText(tr("cap.paused_big"))
                self._caption.setText(tr("cap.paused_forever"))
            else:
                self._countdown.setText(format_duration(st.pause_remaining_s))
                self._caption.setText(tr("cap.paused_timed"))
        elif in_break:
            self._countdown.setText(format_duration(st.remaining_s))
            self._caption.setText(tr("cap.break"))
        else:
            self._countdown.setText(format_duration(st.remaining_s))
            caption = {
                EngineState.AWAY: tr("cap.away"),
                EngineState.IDLE_MEDIA: tr("cap.idle_media"),
                EngineState.CALL: tr("cap.call"),
            }.get(st.state, tr("cap.until_break"))
            if st.micro:
                caption = tr("cap.micro")
            elif st.postponed:
                caption += tr("cap.postponed")
            self._caption.setText(caption)

        self._break_now.setVisible(not paused)
        self._break_now.setEnabled(not in_break)
        self._resume.setVisible(paused)
        self._skip.setEnabled(not (paused or quiet))
        self._skip.setText(tr("flyout.skip_break" if in_break else "flyout.skip_next"))
        self._skip.setToolTip(tr("flyout.skip_break_tip" if in_break else "flyout.skip_next_tip"))
        for btn in self._postpone_buttons:
            btn.setEnabled(not (paused or quiet))
        self._postpone_label.setEnabled(not (paused or quiet))
        self._postpone_label.setToolTip(
            tr("flyout.postpone_break_tip" if in_break else "flyout.postpone_next_tip"))

        if show_since and not quiet and st.since_break_s >= 60:
            elapsed = format_elapsed_short(st.since_break_s)
            if st.skipped_streak > 0:
                self._since.setText(tr("cap.since_break_skipped", t=elapsed, n=st.skipped_streak))
                self._since.setStyleSheet("color:#FFB347; font-size:11px;")
            else:
                self._since.setText(tr("cap.since_break", t=elapsed))
                self._since.setStyleSheet("color:#9AA0A6; font-size:11px;")
            self._since.setVisible(True)
        else:
            self._since.setVisible(False)

    def toggle_near(self, anchor: QRect) -> None:
        if self.isVisible():
            self.hide()
            return
        if time.monotonic() - self._hidden_at < 0.3:
            return  # this click just closed the popup (outside-click) — don't reopen
        self.adjustSize()
        w, h = self.width(), self.height()
        valid = anchor.isValid() and not anchor.isNull()
        ref = anchor if valid else QRect(QCursor.pos(), QSize(1, 1))
        screen = QGuiApplication.screenAt(ref.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = ref.center().x() - w // 2
        y = ref.top() - h - 8 if ref.center().y() > avail.center().y() else ref.bottom() + 8
        x = max(avail.left() + 8, min(x, avail.right() - w - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - h - 8))
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hidden_at = time.monotonic()
        super().hideEvent(event)


class TrayController(QObject):
    break_now_requested = pyqtSignal()
    skip_requested = pyqtSignal()
    postpone_requested = pyqtSignal(int)
    pause_requested = pyqtSignal(object)  # seconds or None
    resume_requested = pyqtSignal()
    test_requested = pyqtSignal()
    restore_colors_requested = pyqtSignal()
    mode_selected = pyqtSignal(str)
    sound_toggle_requested = pyqtSignal()
    update_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, config_provider: Callable[[], Config], grayscale_available: bool,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config_provider
        self._grayscale_available = grayscale_available
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(render_tray_icon(EngineState.WORKING, 0.0))
        self._tray.setToolTip(tr("app.name"))
        self._icon_key: tuple | None = None
        self._last_status: EngineStatus | None = None
        self._last_test_active = False
        self._update_version: Optional[str] = None
        self._update_pct: Optional[int] = None
        self._flyout: TrayFlyout
        self._menu: QMenu
        self._build()
        self._tray.activated.connect(self._on_activated)

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        self._build_flyout()
        self._build_menu()
        self.set_mode(self._config().visual_mode)
        self.set_sound(self._config().sound_enabled)
        self._flyout.set_update(self._update_version, self._update_pct)

    def _build_flyout(self) -> None:
        fly = TrayFlyout(self._grayscale_available)
        fly.break_now_clicked.connect(self._emit_and_hide(fly, self.break_now_requested))
        fly.skip_clicked.connect(self.skip_requested)
        fly.postpone_clicked.connect(self._emit_and_hide(fly, self.postpone_requested))
        fly.pause_clicked.connect(self._emit_and_hide(fly, self.pause_requested))
        fly.resume_clicked.connect(self._emit_and_hide(fly, self.resume_requested))
        fly.mode_changed.connect(self._emit_and_hide(fly, self.mode_selected))
        fly.sound_toggled.connect(self.sound_toggle_requested)   # flyout stays open
        fly.update_clicked.connect(self._emit_and_hide(fly, self.update_requested))
        fly.settings_clicked.connect(self._emit_and_hide(fly, self.settings_requested))
        fly.quit_clicked.connect(self.quit_requested)
        self._flyout = fly

    def _build_menu(self) -> None:
        menu = QMenu()
        self._status_action = menu.addAction(tr("menu.starting"))
        self._status_action.setEnabled(False)
        menu.addSeparator()
        self._break_now_action = menu.addAction(start_icon(), tr("menu.break_now"))
        self._break_now_action.triggered.connect(self.break_now_requested)
        self._skip_action = menu.addAction(skip_icon(), tr("menu.skip_next"))
        self._skip_action.triggered.connect(self.skip_requested)
        self._postpone_menu = menu.addMenu(tr("menu.postpone"))
        for minutes in POSTPONE_MINUTES:
            act = self._postpone_menu.addAction(tr("menu.postpone_item", m=minutes))
            act.triggered.connect(lambda _=False, m=minutes: self.postpone_requested.emit(m * 60))
        self._pause_menu = menu.addMenu(tr("menu.pause"))
        for label_key, seconds in PAUSE_OPTIONS:
            act = self._pause_menu.addAction(tr(label_key))
            act.triggered.connect(lambda _=False, s=seconds: self.pause_requested.emit(s))
        self._resume_action = menu.addAction(tr("menu.resume"))
        self._resume_action.triggered.connect(self.resume_requested)

        menu.addSeparator()
        mode_menu = menu.addMenu(tr("menu.visual_mode"))
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_actions: dict[str, QAction] = {}
        for m in (*ROTATE_DEFAULT_MODES, "audio_only"):
            act = mode_menu.addAction(mode_label(m))
            act.setCheckable(True)
            act.setEnabled(m != "grayscale" or self._grayscale_available)
            act.triggered.connect(lambda _=False, mode=m: self.mode_selected.emit(mode))
            self._mode_group.addAction(act)
            self._mode_actions[m] = act
        self._test_action = menu.addAction(tr("menu.test"))
        self._test_action.setToolTip(tr("menu.test_tip"))
        self._test_action.triggered.connect(self.test_requested)
        # Always available: the escape hatch if the screen ever stays gray.
        menu.addAction(tr("menu.restore_colors")).triggered.connect(self.restore_colors_requested)

        menu.addSeparator()
        menu.addAction(tr("menu.settings")).triggered.connect(self.settings_requested)
        menu.addAction(tr("menu.quit")).triggered.connect(self.quit_requested)
        self._menu = menu
        self._tray.setContextMenu(menu)

    def retranslate(self) -> None:
        """Rebuild the flyout and menu in the current language."""
        old_flyout = self._flyout
        old_menu = self._menu
        old_group = self._mode_group
        old_flyout.hide()
        self._build()
        old_flyout.deleteLater()
        old_menu.deleteLater()
        old_group.deleteLater()
        self._icon_key = None
        if self._last_status is not None:
            self.update_status(self._last_status, self._last_test_active)

    @staticmethod
    def _emit_and_hide(flyout: TrayFlyout, signal):
        def handler(*args):
            flyout.hide()
            signal.emit(*args)
        return handler

    # ----------------------------------------------------------------- public
    def show(self) -> None:
        self._tray.show()

    def hide(self) -> None:
        self._flyout.hide()
        self._tray.hide()

    def set_sound(self, on: bool) -> None:
        self._flyout.set_sound(on)

    def set_update(self, version: Optional[str], downloading_pct: Optional[int] = None) -> None:
        self._update_version = version
        self._update_pct = downloading_pct
        self._flyout.set_update(version, downloading_pct)

    def set_mode(self, mode: str) -> None:
        cfg = self._config()
        tokens = active_effect_tokens(cfg, self._grayscale_available)
        count = 0 if mode == "audio_only" else len(tokens)
        self._flyout.set_mode(mode, count)
        if count >= 2:
            for act in self._mode_actions.values():
                act.setChecked(False)
        elif mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)

    def update_status(self, st: EngineStatus, test_active: bool) -> None:
        key = (st.state, round(st.progress * 48))
        if key != self._icon_key:
            self._tray.setIcon(render_tray_icon(st.state, st.progress))
            self._icon_key = key

        paused = st.state is EngineState.PAUSED
        in_break = st.state is EngineState.BREAK
        quiet = st.state is EngineState.QUIET
        if quiet:
            text = tr("tray.quiet")
        elif paused:
            detail = tr("tray.until_restart") if st.pause_remaining_s is None else format_duration(st.pause_remaining_s)
            text = tr("tray.paused", detail=detail)
        elif in_break:
            text = tr("tray.break", t=format_duration(st.remaining_s))
        else:
            text = tr("tray.working", state=state_label(st.state.name), t=format_duration(st.remaining_s))
        self._tray.setToolTip(f"{tr('app.name')}\n{text}")
        self._status_action.setText(text)
        self._break_now_action.setEnabled(not in_break)
        self._skip_action.setEnabled(not (paused or quiet))
        self._skip_action.setText(tr("menu.skip_break" if in_break else "menu.skip_next"))
        self._postpone_menu.setEnabled(not (paused or quiet))
        self._resume_action.setVisible(paused)
        self._test_action.setEnabled(not in_break and not test_active)
        self._last_status = st
        self._last_test_active = test_active
        if self._flyout.isVisible():
            self._flyout.set_status(st, show_since=self._config().show_since_break)

    def show_message(self, title: str, text: str, warning: bool = False) -> None:
        icon = (QSystemTrayIcon.MessageIcon.Warning if warning
                else QSystemTrayIcon.MessageIcon.Information)
        self._tray.showMessage(title, text, icon, 6000)

    def _on_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self._last_status is not None:
                self._flyout.set_status(self._last_status, show_since=self._config().show_since_break)
            self._flyout.toggle_near(self._tray.geometry())
