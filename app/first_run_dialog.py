"""First-run onboarding dialog: language + essential settings only."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
from PyQt6.QtGui import QCloseEvent, QCursor, QGuiApplication, QKeyEvent, QMouseEvent, QPixmap
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from . import i18n, win32
from .config import DEFAULT_EFFECT, EFFECT_GROUPS, EFFECTS, Config, base_color
from .i18n import effect_label, tr
from .paths import ASSETS_DIR
from .settings_dialog import ToggleSwitch, _play_button
from .theme import AURORA_GRAD_QSS, BG_GRAD_QSS, BORDER, settings_qss

_ROTATE_OPTION = "__rotate__"


class _NoWheelFilter(QObject):
    """Ignore mouse-wheel changes on closed combo boxes and spin boxes."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return super().eventFilter(obj, event)


def _make_card() -> tuple[QFrame, QLabel, QVBoxLayout]:
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 14)
    layout.setSpacing(10)
    title = QLabel(objectName="cardTitle")
    layout.addWidget(title)
    return frame, title, layout


def _toggle_row(parent_layout: QVBoxLayout, label_text: str, checked: bool) -> tuple[QLabel, ToggleSwitch]:
    row = QHBoxLayout()
    row.setSpacing(12)
    lbl = QLabel(label_text)
    lbl.setWordWrap(True)
    sw = ToggleSwitch()
    sw.setChecked(checked)
    row.addWidget(lbl, 1)
    row.addWidget(sw, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    parent_layout.addLayout(row)
    return lbl, sw


class FirstRunDialog(QDialog):
    """Compact welcome setup shown once on a fresh install.

    Languages are populated directly from `i18n.LANGUAGES` / `i18n.LANGUAGE_NAMES`,
    so any language added later appears here automatically. Changing the language
    updates every label live without closing the dialog.
    """

    def __init__(
        self,
        config: Config,
        autostart_enabled: bool = True,
        preview_effect: Optional[Callable[[str, Optional[str]], None]] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base = config
        self._preview_effect = preview_effect
        self._open_more = False
        self._updating_lang = False
        self._completed = False
        self._screen_hooked = False

        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(
            settings_qss()
            + f"\nQFrame#firstRunShell {{ background:{BG_GRAD_QSS}; border:1px solid {BORDER}; border-radius:12px; }}\n"
            + f"QFrame#auroraBar {{ background:{AURORA_GRAD_QSS}; border:none; border-radius:1px; max-height:2px; min-height:2px; }}\n"
        )
        self.setMinimumWidth(480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        shell = QFrame(objectName="firstRunShell")
        outer.addWidget(shell)

        root = QVBoxLayout(shell)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        # Top header (logo + title + subtitle)
        hdr = QHBoxLayout()
        hdr.setSpacing(14)
        logo_path = ASSETS_DIR / "logo.png"
        if logo_path.is_file():
            pm = QPixmap(str(logo_path))
            if not pm.isNull():
                logo_lbl = QLabel()
                logo_lbl.setPixmap(pm.scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
                logo_lbl.setFixedSize(46, 46)
                hdr.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignTop)
        hdr_text = QVBoxLayout()
        hdr_text.setSpacing(4)
        self._title_lbl = QLabel(objectName="pageTitle")
        self._sub_lbl = QLabel(objectName="hint")
        self._sub_lbl.setWordWrap(True)
        hdr_text.addWidget(self._title_lbl)
        hdr_text.addWidget(self._sub_lbl)
        hdr.addLayout(hdr_text, 1)
        root.addLayout(hdr)
        root.addWidget(QFrame(objectName="auroraBar"))

        # Language card (universal anchor label so anyone can find it immediately)
        lang_card = QFrame(objectName="card")
        lang_row = QHBoxLayout(lang_card)
        lang_row.setContentsMargins(16, 10, 16, 10)
        lang_row.setSpacing(12)
        lang_lbl = QLabel("Language / Мова")
        lang_lbl.setStyleSheet("font-weight:600;")
        self._lang = QComboBox()
        for code in i18n.LANGUAGES:
            self._lang.addItem(i18n.LANGUAGE_NAMES.get(code, code), code)
        idx = self._lang.findData(config.language)
        self._lang.setCurrentIndex(max(0, idx))
        self._lang.setMinimumWidth(160)
        self._lang.currentIndexChanged.connect(self._on_language_changed)
        lang_row.addWidget(lang_lbl, 1)
        lang_row.addWidget(self._lang, 0)
        root.addWidget(lang_card)

        # Schedule card
        sched_card, self._sched_title, sched_lay = _make_card()
        sched_row = QHBoxLayout()
        sched_row.setSpacing(14)

        work_col = QVBoxLayout()
        work_col.setSpacing(4)
        self._work_lbl = QLabel()
        self._work = QDoubleSpinBox()
        self._work.setRange(1, 240)
        self._work.setSingleStep(5)
        self._work.setDecimals(0)
        self._work.setValue(config.work_minutes)
        work_col.addWidget(self._work_lbl)
        work_col.addWidget(self._work)

        break_col = QVBoxLayout()
        break_col.setSpacing(4)
        self._break_lbl = QLabel()
        self._break = QDoubleSpinBox()
        self._break.setRange(0.5, 60)
        self._break.setSingleStep(0.5)
        self._break.setDecimals(1)
        self._break.setValue(config.break_minutes)
        break_col.addWidget(self._break_lbl)
        break_col.addWidget(self._break)

        sched_row.addLayout(work_col, 1)
        sched_row.addLayout(break_col, 1)
        sched_lay.addLayout(sched_row)
        root.addWidget(sched_card)

        # Style & sound card
        style_card, self._style_title, style_lay = _make_card()
        self._effect_lbl = QLabel()
        style_lay.addWidget(self._effect_lbl)
        eff_row = QHBoxLayout()
        eff_row.setSpacing(8)
        self._effect = QComboBox()
        self._populate_effects(self._initial_effect_choice(config))
        self._effect.currentIndexChanged.connect(self._on_effect_changed)
        self._preview_btn = _play_button("", enabled=self._preview_effect is not None)
        self._preview_btn.clicked.connect(self._on_preview)
        eff_row.addWidget(self._effect, 1)
        eff_row.addWidget(self._preview_btn, 0)
        style_lay.addLayout(eff_row)
        style_lay.addSpacing(4)
        self._sound_lbl, self._sound = _toggle_row(style_lay, "", config.sound_enabled)
        root.addWidget(style_card)

        # System card
        sys_card, self._sys_title, sys_lay = _make_card()
        self._autostart_lbl, self._autostart = _toggle_row(sys_lay, "", autostart_enabled)
        self._capture_lbl, self._capture = _toggle_row(sys_lay, "", config.exclude_from_capture)
        root.addWidget(sys_card)

        # Hotkey tip
        self._hk_hint = QLabel(objectName="hint")
        self._hk_hint.setWordWrap(True)
        root.addWidget(self._hk_hint)

        # Bottom buttons
        btns = QHBoxLayout()
        btns.setSpacing(10)
        self._more_btn = QPushButton(objectName="flat")
        self._more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_btn.clicked.connect(self._on_more)
        self._start_btn = QPushButton(objectName="primary")
        self._start_btn.setDefault(True)
        self._start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._start_btn.setMinimumWidth(120)
        self._start_btn.clicked.connect(self.accept)
        btns.addWidget(self._more_btn)
        btns.addStretch(1)
        btns.addWidget(self._start_btn)
        root.addLayout(btns)

        self._on_effect_changed()
        self._no_wheel = _NoWheelFilter(self)
        for widget in (self._lang, self._work, self._break, self._effect):
            widget.installEventFilter(self._no_wheel)
        self._retranslate()
        self.adjustSize()

    # ------------------------------------------------------------ internals
    def _initial_effect_choice(self, config: Config) -> str:
        if not config.visuals_enabled:
            return "audio_only"
        return _ROTATE_OPTION if config.effect_rotate else config.effect_fixed

    def _populate_effects(self, selected: str) -> None:
        """Rotation of all effects, any single effect (grouped), or Audio Only."""
        self._effect.blockSignals(True)
        self._effect.clear()
        self._effect.setMaxVisibleItems(24)
        self._effect.addItem(tr("first_run.effect_rotate"), _ROTATE_OPTION)
        model = self._effect.model()
        for group, ids in EFFECT_GROUPS:
            self._effect.addItem(tr(f"group.{group}"), None)
            head = model.item(self._effect.count() - 1)      # type: ignore[attr-defined]
            head.setEnabled(False)
            font = head.font()
            font.setBold(True)
            head.setFont(font)
            for eid in ids:
                self._effect.addItem(effect_label(eid), eid)
        self._effect.addItem(tr("mode.audio_only"), "audio_only")
        idx = self._effect.findData(selected)
        self._effect.setCurrentIndex(max(0, idx))
        self._effect.blockSignals(False)

    def _on_language_changed(self) -> None:
        if self._updating_lang:
            return
        code = self._lang.currentData()
        if code in i18n.LANGUAGES:
            self._updating_lang = True
            i18n.set_language(code)
            self._retranslate()
            if self.isVisible():
                self._refit_to_screen()
            self._updating_lang = False

    def _on_effect_changed(self) -> None:
        choice = self._effect.currentData()
        can_preview = self._preview_effect is not None and choice != "audio_only"
        self._preview_btn.setEnabled(can_preview)

    def _on_preview(self) -> None:
        if self._preview_effect is None:
            return
        choice = self._effect.currentData()
        if choice == "audio_only":
            return
        effect = DEFAULT_EFFECT if choice == _ROTATE_OPTION else str(choice)
        self._preview_effect(effect, base_color(self._base))

    def accept(self) -> None:  # noqa: N802
        self._completed = True
        super().accept()

    def reject(self) -> None:  # noqa: N802
        # Frameless onboarding cannot be dismissed with Escape / Alt+F4; user must
        # proceed via Start or More settings.
        if self._completed:
            super().reject()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            event.ignore()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._completed:
            event.ignore()
            return
        super().closeEvent(event)

    def _attach_screen_watcher(self) -> None:
        if self._screen_hooked:
            return
        self.winId()
        wh = self.windowHandle()
        if wh is not None:
            wh.screenChanged.connect(lambda _s: QTimer.singleShot(0, self._refit_to_screen))
            self._screen_hooked = True

    def _target_logical_size(self) -> tuple[int, int]:
        lay = self.layout()
        if lay is not None:
            lay.activate()
        hint = self.sizeHint()
        w = max(self.minimumWidth(), hint.width())
        h = lay.heightForWidth(w) if (lay is not None and lay.hasHeightForWidth()) else hint.height()
        if h <= 0:
            h = hint.height()
        return w, max(h, self.minimumHeight())

    def _refit_to_screen(self) -> None:
        """Keep the exact logical size across mixed-DPI monitors.

        On Windows under Per-Monitor DPI v2, Qt 6 can leave a frameless translucent
        window at the previous monitor's physical size during WM_DPICHANGED, which
        compounds on every drag between monitors. Applying the target physical size
        directly via SetWindowPos keeps both logical and physical sizes exact.
        """
        w, h = self._target_logical_size()
        dpr = self.devicePixelRatioF() or 1.0
        hwnd = int(self.winId())
        win32.resize_window_phys(hwnd, round(w * dpr), round(h * dpr))

    def center_on_cursor_screen(self) -> None:
        """Place the dialog centered on the screen that currently holds the cursor."""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self._attach_screen_watcher()
        wh = self.windowHandle()
        if wh is not None and wh.screen() is not screen:
            wh.setScreen(screen)
        w, h = self._target_logical_size()
        self.resize(w, h)
        avail = screen.availableGeometry()
        x = avail.x() + max(0, (avail.width() - w) // 2)
        y = avail.y() + max(0, (avail.height() - h) // 2)
        self.move(x, y)

    def showEvent(self, event) -> None:  # noqa: N802
        self._attach_screen_watcher()
        super().showEvent(event)
        QTimer.singleShot(0, self._refit_to_screen)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            wh = self.windowHandle()
            if wh is not None and wh.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def _on_more(self) -> None:
        self._open_more = True
        self.accept()

    def _retranslate(self) -> None:
        self.setWindowTitle(tr("app.name"))
        self._title_lbl.setText(tr("first_run.title"))
        self._sub_lbl.setText(tr("first_run.subtitle"))
        self._sched_title.setText(tr("first_run.card_schedule").upper())
        self._work_lbl.setText(tr("timer.work"))
        self._break_lbl.setText(tr("timer.break"))
        suffix = f" {tr('unit.min')}"
        self._work.setSuffix(suffix)
        self._break.setSuffix(suffix)
        self._style_title.setText(tr("first_run.card_style").upper())
        self._effect_lbl.setText(tr("first_run.effect_label"))
        self._populate_effects(str(self._effect.currentData() or _ROTATE_OPTION))
        self._preview_btn.setToolTip(tr("first_run.preview_tip"))
        self._sound_lbl.setText(tr("first_run.sound_label"))
        self._sys_title.setText(tr("first_run.card_system").upper())
        self._autostart_lbl.setText(tr("first_run.autostart_label"))
        self._capture_lbl.setText(tr("first_run.capture_label"))
        self._hk_hint.setText(tr("first_run.hotkey_hint", key=self._base.hotkey_skip))
        self._more_btn.setText(tr("first_run.more_settings"))
        self._start_btn.setText(tr("first_run.start"))

    # -------------------------------------------------------------- outputs
    def selected_language(self) -> str:
        code = self._lang.currentData()
        return code if code in i18n.LANGUAGES else self._base.language

    def autostart_requested(self) -> bool:
        return self._autostart.isChecked()

    def open_more_settings(self) -> bool:
        return self._open_more

    def result_config(self) -> Config:
        choice = self._effect.currentData()
        fields: dict = {}
        if choice == "audio_only":
            fields = dict(visuals_enabled=False)
        elif choice == _ROTATE_OPTION:
            fields = dict(visuals_enabled=True, effect_rotate=True, effect_skip="")
        elif choice in EFFECTS:
            fields = dict(visuals_enabled=True, effect_rotate=False, effect_fixed=str(choice))
        return replace(
            self._base,
            **fields,
            language=self.selected_language(),
            first_run_done=True,
            work_minutes=float(self._work.value()),
            break_minutes=float(self._break.value()),
            sound_enabled=self._sound.isChecked(),
            exclude_from_capture=self._capture.isChecked(),
        ).validated()
