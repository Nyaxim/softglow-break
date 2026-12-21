"""First-run onboarding dialog: language + essential settings only."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QCloseEvent, QKeyEvent, QMouseEvent, QPixmap
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from . import i18n
from .config import ROTATE_DEFAULT_MODES, Config, parse_csv
from .i18n import tr
from .paths import ASSETS_DIR
from .settings_dialog import ToggleSwitch, _play_button
from .theme import AURORA_GRAD_QSS, BG_GRAD_QSS, BORDER, settings_qss

_ROTATE_OPTION = "__rotate__"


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
        grayscale_available: bool,
        autostart_enabled: bool = True,
        preview_effect: Optional[Callable[[str, Optional[str], Optional[str]], None]] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base = config
        self._gray_ok = grayscale_available
        self._preview_effect = preview_effect
        self._open_more = False
        self._updating_lang = False
        self._completed = False
        self._drag_offset: Optional[QPoint] = None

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
        self._retranslate()
        self.adjustSize()

    # ------------------------------------------------------------ internals
    def _initial_effect_choice(self, config: Config) -> str:
        if config.visual_mode == "audio_only":
            return "audio_only"
        pool = [m for m in parse_csv(config.rotate_effects_pool) if m in ROTATE_DEFAULT_MODES]
        if not self._gray_ok:
            pool = [m for m in pool if m != "grayscale"]
        if len(pool) >= 2:
            return _ROTATE_OPTION
        if len(pool) == 1:
            return pool[0]
        return _ROTATE_OPTION

    def _populate_effects(self, selected: str) -> None:
        self._effect.blockSignals(True)
        self._effect.clear()
        self._effect.addItem(tr("first_run.effect_rotate"), _ROTATE_OPTION)
        self._effect.addItem(tr("mode.edge_glow"), "edge_glow")
        self._effect.addItem(tr("mode.warm_dim"), "warm_dim")
        if self._gray_ok:
            self._effect.addItem(tr("mode.grayscale"), "grayscale")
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
        mode = "edge_glow" if choice == _ROTATE_OPTION else str(choice)
        style = "aurora" if mode == "edge_glow" else None
        self._preview_effect(mode, style, self._base.overlay_color)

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

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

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
        default_pool = [m for m in ROTATE_DEFAULT_MODES if self._gray_ok or m != "grayscale"]
        if choice == _ROTATE_OPTION:
            visual_mode = "edge_glow"
            effects_pool = ",".join(default_pool)
        elif choice == "audio_only":
            visual_mode = "audio_only"
            effects_pool = self._base.rotate_effects_pool
        else:
            visual_mode = str(choice)
            effects_pool = str(choice)

        return replace(
            self._base,
            language=self.selected_language(),
            first_run_done=True,
            work_minutes=float(self._work.value()),
            break_minutes=float(self._break.value()),
            visual_mode=visual_mode,
            rotate_effects_pool=effects_pool,
            sound_enabled=self._sound.isChecked(),
            exclude_from_capture=self._capture.isChecked(),
        ).validated()
