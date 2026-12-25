"""Module D.3 — settings window (persisted to config.json by the app controller).

Every choice (effect, color, panel corner, sounds) works the same way: a
"rotate" switch; off = one item from a dropdown, on = the ticked items alternate.
Same dark palette as the tray flyout (see theme.py); sidebar navigation; options
that do not apply to the current choices are hidden instead of listed.
"""
from __future__ import annotations

import re
from dataclasses import replace
from types import SimpleNamespace
from typing import Callable, Optional

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QRectF, QRegularExpression, QSize, Qt, QTime, QTimer, QUrl
from PyQt6.QtGui import (
    QColor, QDesktopServices, QGuiApplication, QIcon, QLinearGradient, QPainter, QPixmap,
    QRegularExpressionValidator,
)
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget,
    QTimeEdit, QVBoxLayout, QWidget,
)

from . import __version__
from .audio import MAX_VOLUME, sound_choices
from .config import (
    CALM_SOUND_IDS, DEFAULT_COLORS, EFFECT_GROUPS, EFFECT_OPTIONS_SCHEMA,
    HUD_CORNERS, MAX_EDGE_DEPTH, ROTATION_PERIODS, WARNING_PRESETS, Config, all_colors,
    join_csv, parse_csv, validate_effect_options,
)
from .i18n import LANGUAGE_NAMES, LANGUAGES, corner_label, effect_label, tr
from .icons import start_icon
from .keys import (
    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MODIFIER_VKS, VK_BACKSPACE, VK_DELETE, VK_ESCAPE,
    VK_NAMES, HotkeyError, format_hotkey, normalize_hotkey, parse_hotkey, validate,
)
from .paths import LOG_PATH, USER_SOUNDS_DIR
from .theme import ACCENT, ACCENT_HOVER, settings_qss
from .updater import REPO

WORK_PRESETS = (20, 25, 30, 45, 50, 60, 75, 90, 120)
BREAK_PRESETS = (1, 2, 3, 5, 10, 15, 20)
IDLE_PRESETS = (5, 10, 15, 20, 30)

# (sound_id, custom_path, volume_pct, kind) → plays a preview
PreviewFn = Callable[[str, str, int, str], None]
# (effect_id, color_or_None, unsaved_config_or_None) → short visual preview
EffectPreviewFn = Callable[[str, Optional[str], Optional[Config]], None]
# Called with True while a shortcut field has keyboard focus (recording), so the app can
# release its global hotkeys only for that moment, and with False afterwards.
RecordingFn = Callable[[bool], None]

# Quick picks shown in the color dialog's "custom colors" row.
PRESET_COLORS = (
    "#2EC4B6", "#4C9AFF", "#9B7BFF", "#E5616B", "#FFB347", "#FF8C42", "#5FD068", "#E8EAED",
    "#1A0F00", "#2A1A05", "#0D1B2A", "#1B1B1B", "#3D2B1F", "#14213D", "#2D0A1F", "#000000",
)


# --------------------------------------------------------------------------- #
# Small widgets
# --------------------------------------------------------------------------- #
class MinutesCombo(QComboBox):
    """Editable dropdown: pick a preset or type any number of minutes."""

    def __init__(self, presets: tuple[int, ...], lo: float, hi: float) -> None:
        super().__init__()
        self._lo, self._hi = lo, hi
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.addItems([str(p) for p in presets])
        self.lineEdit().setValidator(
            QRegularExpressionValidator(QRegularExpression(r"^\d{0,3}([.,]\d{0,2})?$"))
        )
        self.setMinimumWidth(110)

    def set_minutes(self, value: float) -> None:
        text = str(int(value)) if float(value).is_integer() else f"{value:g}"
        self.setCurrentText(text)

    def minutes(self) -> Optional[float]:
        text = self.currentText().strip().replace(",", ".")
        try:
            v = float(text)
        except ValueError:
            return None
        return v if self._lo <= v <= self._hi else None

    def range_text(self) -> str:
        return f"{self._lo:g}–{self._hi:g} {tr('unit.min')}"


class HotkeyEdit(QLineEdit):
    """Records a shortcut by physical key (virtual-key code), not by the
    character of the active layout — so it always shows Latin, e.g. Ctrl+Shift+Q,
    even when Ukrainian is the current input language.
    Backspace/Delete clears; Esc cancels the current recording."""

    def __init__(self, on_recording: Optional[RecordingFn] = None) -> None:
        super().__init__()
        self._on_recording = on_recording
        self.setReadOnly(True)
        self.setPlaceholderText(tr("hk.placeholder"))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self._value = ""

    def set_value(self, text: str) -> None:
        self._value = normalize_hotkey(text) or ""
        self.setText(self._value)

    def value(self) -> str:
        return self._value

    def event(self, e) -> bool:  # capture Tab too, instead of focus navigation
        if e.type() == QEvent.Type.KeyPress:
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        vk = e.nativeVirtualKey()
        mods = self._mods(e.modifiers())
        if vk in MODIFIER_VKS or vk == 0:
            prefix = format_hotkey(mods, 0).rsplit("+", 1)[0] if mods else ""
            self.setText(f"{prefix}+…" if prefix else "")
            return
        if mods == 0 and vk in (VK_BACKSPACE, VK_DELETE):
            self._value = ""
            self.setText("")
            return
        if mods == 0 and vk == VK_ESCAPE:
            self.setText(self._value)
            self.clearFocus()
            return
        if vk not in VK_NAMES:
            self.setText(self._value)
            self.setToolTip(tr("hk.tip_keys"))
            return
        try:
            validate(mods, vk)
        except HotkeyError as exc:
            self.setText(self._value)
            self.setToolTip(str(exc))
            return
        self._value = format_hotkey(mods, vk)
        self.setText(self._value)
        self.setToolTip("")

    def keyReleaseEvent(self, e) -> None:  # noqa: N802
        if not e.modifiers():
            self.setText(self._value)

    def focusInEvent(self, e) -> None:  # noqa: N802
        if self._on_recording is not None:
            self._on_recording(True)
        super().focusInEvent(e)

    def focusOutEvent(self, e) -> None:  # noqa: N802
        self.setText(self._value)
        if self._on_recording is not None:
            self._on_recording(False)
        super().focusOutEvent(e)

    @staticmethod
    def _mods(qmods) -> int:
        m = 0
        if qmods & Qt.KeyboardModifier.ControlModifier:
            m |= MOD_CONTROL
        if qmods & Qt.KeyboardModifier.AltModifier:
            m |= MOD_ALT
        if qmods & Qt.KeyboardModifier.ShiftModifier:
            m |= MOD_SHIFT
        if qmods & Qt.KeyboardModifier.MetaModifier:
            m |= MOD_WIN
        return m


class ColorButton(QPushButton):
    def __init__(self, color: str, title: str) -> None:
        super().__init__()
        self._color = QColor(color)
        self._title = title
        self.setFixedWidth(120)
        self.clicked.connect(self._pick)
        self._refresh()

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self._refresh()

    def color_name(self) -> str:
        return self._color.name()

    def _pick(self) -> None:
        for i, c in enumerate(PRESET_COLORS):
            QColorDialog.setCustomColor(i, QColor(c))
        dlg = QColorDialog(self._color, self.window())
        dlg.setWindowTitle(self._title)
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selectedColor().isValid():
                self._color = dlg.selectedColor()
                self._refresh()
        finally:
            dlg.deleteLater()

    def _refresh(self) -> None:
        name = self._color.name()
        fg = "#000" if self._color.lightnessF() > 0.55 else "#FFF"
        self.setText(name.upper())
        self.setStyleSheet(
            f"QPushButton {{ background:{name}; color:{fg}; border:1px solid #3A3F47;"
            f" border-radius:6px; padding:5px; }}"
        )


class PercentSlider(QWidget):
    """Slider with a 'NN%' label."""

    def __init__(self, lo: int, hi: int) -> None:
        super().__init__()
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(lo, hi)
        self._slider.setMinimumHeight(24)      # the round handle must not be clipped
        self._label = QLabel()
        self._label.setMinimumWidth(40)
        self._slider.valueChanged.connect(self._show)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._slider, 1)
        lay.addWidget(self._label)

    def _show(self, v: int) -> None:
        self._label.setText(f"{v}%")
        self._label.setStyleSheet("color:#FFB347;" if v > 100 else "")

    def set_fraction(self, f: float) -> None:
        self.set_int(int(round(f * 100)))

    def fraction(self) -> float:
        return self._slider.value() / 100.0

    def set_int(self, v: int) -> None:
        self._slider.setValue(v)
        self._show(self._slider.value())

    def int_value(self) -> int:
        return self._slider.value()


class ToggleSwitch(QAbstractButton):
    """Smartphone-style sliding pill toggle switch."""

    def __init__(self, parent: QWidget | None = None, *, small: bool = False) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(*((38, 20) if small else (44, 24)))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self._hovered = False
        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._step)
        self.toggled.connect(self._start_anim)

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self.isVisible():
            self._pos = 1.0 if checked else 0.0
            self.update()

    def _start_anim(self, _checked: bool) -> None:
        if not self._anim.isActive():
            self._anim.start()

    def _step(self) -> None:
        target = 1.0 if self.isChecked() else 0.0
        step = 0.14
        if abs(self._pos - target) <= step:
            self._pos = target
            self._anim.stop()
        else:
            self._pos += step if target > self._pos else -step
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        if not self.isEnabled():
            track = QColor("#2B3038")
            thumb = QColor("#6E747C")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track)
        elif self._pos >= 0.5:
            grad = QLinearGradient(0.0, 0.0, w, h * 0.35)
            if self._hovered:
                grad.setColorAt(0.0, QColor("#FFE0AA"))
                grad.setColorAt(0.55, QColor(ACCENT_HOVER))
                grad.setColorAt(1.0, QColor("#F59E7C"))
            else:
                grad.setColorAt(0.0, QColor("#FFD08A"))
                grad.setColorAt(0.55, QColor(ACCENT))
                grad.setColorAt(1.0, QColor("#EE8D68"))
            thumb = QColor("#1E1406")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
        else:
            track = QColor("#4A505E" if self._hovered else "#353A44")
            thumb = QColor("#ECEEF1")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), h / 2.0, h / 2.0)
        d = h - 6.0
        x = 3.0 + self._pos * (w - d - 6.0)
        p.setBrush(thumb)
        p.drawEllipse(QRectF(x, 3.0, d, d))
        p.end()


def _hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("hint")
    lbl.setWordWrap(True)
    return lbl


def _play_button(tooltip: str, enabled: bool = True) -> QPushButton:
    btn = QPushButton(objectName="playBtn")
    btn.setIcon(start_icon("#E8EAED"))
    btn.setIconSize(QSize(11, 11))
    btn.setFixedSize(28, 26)
    btn.setToolTip(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setEnabled(enabled)
    return btn


def _style_edit_button(btn: QPushButton, customized: bool) -> None:
    """Flat, borderless edit icon: subtle grey by default, warm amber when customized."""
    if customized:
        btn.setStyleSheet(
            f"QPushButton#editBtn {{ background:transparent; border:none; color:{ACCENT}; "
            f"font-size:12px; font-weight:700; padding:0px; border-radius:4px; }}"
            f"QPushButton#editBtn:hover {{ background:rgba(255, 179, 71, 0.16); color:{ACCENT_HOVER}; }}"
        )
        btn.setToolTip(tr("eopt.tip_custom"))
    else:
        btn.setStyleSheet(
            "QPushButton#editBtn { background:transparent; border:none; color:#7E8591; "
            "font-size:11px; padding:0px; border-radius:4px; }"
            "QPushButton#editBtn:hover { background:rgba(255, 255, 255, 0.06); color:#E8EAED; }"
        )
        btn.setToolTip(tr("eopt.tip"))


def _edit_button(customized: bool = False) -> QPushButton:
    btn = QPushButton("✎", objectName="editBtn")
    btn.setFixedSize(20, 22)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    _style_edit_button(btn, customized)
    return btn


class EffectOptionsDialog(QDialog):
    """Compact popup built dynamically from EFFECT_OPTIONS_SCHEMA."""

    def __init__(
        self,
        effect_id: str,
        current_opts: dict,
        on_preview: Optional[Callable[[str, dict], None]] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._effect_id = effect_id
        self._schema = EFFECT_OPTIONS_SCHEMA.get(effect_id, ())
        self._on_preview = on_preview
        self._controls: dict[str, tuple[dict, QWidget]] = {}
        self.setWindowTitle(tr("eopt.title", name=effect_label(effect_id)))
        self.setMinimumWidth(340)
        self.setStyleSheet(settings_qss())

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        card = QFrame(objectName="card")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)
        for spec in self._schema:
            key = spec["key"]
            val = current_opts.get(key, spec["default"])
            if spec["type"] == "float":
                w = QDoubleSpinBox()
                w.setRange(spec["min"], spec["max"])
                w.setSingleStep(spec["step"])
                w.setDecimals(1)
                if key == "speed":
                    w.setSuffix("×")
                w.setValue(float(val))
            elif spec["type"] == "choice":
                w = QComboBox()
                prefix = spec.get("prefix", "eopt.dir")
                for ch in spec["choices"]:
                    w.addItem(tr(f"{prefix}.{ch}"), ch)
                idx = w.findData(val)
                w.setCurrentIndex(max(0, idx))
            elif spec["type"] == "bool":
                w = ToggleSwitch(small=True)
                w.setChecked(bool(val))
            else:
                continue
            self._controls[key] = (spec, w)
            form.addRow(QLabel(tr(spec["label"])), w)
        root.addWidget(card)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        reset_btn = QPushButton(tr("eopt.reset"), objectName="flat")
        reset_btn.clicked.connect(self._reset_defaults)
        btns.addWidget(reset_btn)
        if self._on_preview is not None:
            prev_btn = QPushButton(tr("eopt.preview"))
            prev_btn.clicked.connect(lambda: self._on_preview(self._effect_id, self.result_options()))
            btns.addWidget(prev_btn)
        btns.addStretch(1)
        cancel_btn = QPushButton(tr("settings.btn.cancel"))
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton(tr("eopt.ok"), objectName="primary")
        ok_btn.setDefault(True)
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        root.addLayout(btns)

    def _reset_defaults(self) -> None:
        for _key, (spec, w) in self._controls.items():
            d = spec["default"]
            if spec["type"] == "float" and isinstance(w, QDoubleSpinBox):
                w.setValue(float(d))
            elif spec["type"] == "choice" and isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(d)))
            elif spec["type"] == "bool" and isinstance(w, ToggleSwitch):
                w.setChecked(bool(d))

    def result_options(self) -> dict:
        raw: dict = {}
        for key, (spec, w) in self._controls.items():
            if spec["type"] == "float" and isinstance(w, QDoubleSpinBox):
                raw[key] = round(float(w.value()), 2)
            elif spec["type"] == "choice" and isinstance(w, QComboBox):
                raw[key] = w.currentData()
            elif spec["type"] == "bool" and isinstance(w, ToggleSwitch):
                raw[key] = w.isChecked()
        return validate_effect_options({self._effect_id: raw}).get(self._effect_id, {})


def _badge() -> QLabel:
    lbl = QLabel("")
    lbl.setStyleSheet(f"color:{ACCENT}; font-size:12px; font-weight:600;")
    lbl.setWordWrap(True)
    return lbl


def _dspin(lo: float, hi: float, step: float, decimals: int, suffix: str) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    s.setSuffix(suffix)
    return s


def _spin(lo: int, hi: int, step: int, suffix: str) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    return s


def _combo(items: list[tuple[str, str]]) -> QComboBox:
    c = QComboBox()
    for label, data in items:
        c.addItem(label, data)
    return c


# --------------------------------------------------------------------------- #
# Layout helpers
# --------------------------------------------------------------------------- #
class _Card(QFrame):
    """Titled block of settings. Rows are added to a QFormLayout so whole rows
    (label + field) can be shown or hidden together."""

    def __init__(self, title: str) -> None:
        super().__init__(objectName="card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 14)
        outer.setSpacing(10)
        if title:
            outer.addWidget(QLabel(title.upper(), objectName="cardTitle"))
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(10)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        outer.addLayout(self.form)

    def row(self, label: str | None, widget: QWidget) -> QWidget:
        if label is None:
            self.form.addRow(widget)
        else:
            self.form.addRow(label, widget)
        return widget

    def show_row(self, widget: QWidget, visible: bool) -> None:
        self.form.setRowVisible(widget, visible)


def _page(title: str, cards: list[QWidget]) -> QScrollArea:
    body = QWidget()
    lay = QVBoxLayout(body)
    lay.setContentsMargins(4, 0, 12, 4)
    lay.setSpacing(14)
    lay.addWidget(QLabel(title, objectName="pageTitle"))
    for c in cards:
        lay.addWidget(c)
    lay.addStretch(1)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(body)
    return area


def _toggle_row(title: str, subtitle: str, toggle: ToggleSwitch) -> QWidget:
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 2, 0, 2)
    lay.setSpacing(12)
    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(2)
    lbl = QLabel(title)
    lbl.setStyleSheet("font-size:14px; font-weight:600;")
    lbl.setCursor(Qt.CursorShape.PointingHandCursor)
    lbl.mousePressEvent = lambda _e, t=toggle: t.click() if t.isEnabled() else None  # type: ignore[method-assign]
    text_col.addWidget(lbl)
    if subtitle:
        text_col.addWidget(_hint(subtitle))
    lay.addLayout(text_col, 1)
    lay.addWidget(toggle)
    return row


def _switch_row(label_text: str, toggle: ToggleSwitch) -> QWidget:
    """Inline feature toggle row: clicking either the label or the pill flips it."""
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 1, 0, 1)
    lay.setSpacing(10)
    lbl = QLabel(label_text)
    lbl.setWordWrap(True)
    lbl.setCursor(Qt.CursorShape.PointingHandCursor)
    lbl.mousePressEvent = lambda _e, t=toggle: t.click() if t.isEnabled() else None  # type: ignore[method-assign]
    lay.addWidget(lbl, 1)
    lay.addWidget(toggle)
    return row


class _Collapsible(QWidget):
    """One foldable group of the effects list:  ▸ Title  2/4 … [whole group]."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self._title = title
        self._expanded = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        self._btn = QPushButton(objectName="groupHead")
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.clicked.connect(lambda: self.set_expanded(not self._expanded))
        self._count = QLabel(objectName="hint")
        self.toggle_all = QPushButton(tr("rot.group_toggle"), objectName="flat")
        self.toggle_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_all.setToolTip(tr("rot.group_toggle_tip"))
        head.addWidget(self._btn)
        head.addWidget(self._count)
        head.addStretch(1)
        head.addWidget(self.toggle_all)
        self.body = QWidget()
        self.grid = QGridLayout(self.body)
        self.grid.setContentsMargins(20, 0, 0, 6)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(5)
        lay.addLayout(head)
        lay.addWidget(self.body)
        self.set_expanded(False)

    def set_expanded(self, on: bool) -> None:
        self._expanded = on
        self.body.setVisible(on)
        self._btn.setText(("▾  " if on else "▸  ") + self._title)

    def set_count(self, n: int, total: int) -> None:
        self._count.setText(f"{n}/{total}")
        self._count.setStyleSheet("" if n else "color:#6B7280;")


class _WheelToScroll(QObject):
    """Mouse wheel over a combo box, spin box or slider scrolls the page instead of
    changing the value (values change only by clicking or typing)."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel:
            w = obj.parentWidget()
            while w is not None and not isinstance(w, QScrollArea):
                w = w.parentWidget()
            if w is not None:
                QCoreApplication.sendEvent(w.verticalScrollBar(), event)
            return True
        return False


# --------------------------------------------------------------------------- #
# Dialog
# --------------------------------------------------------------------------- #
class SettingsDialog(QDialog):
    """4 unified pages: Breaks, Appearance, Sound, General.
    Every list works the same way: 1 checked = fixed, 2+ checked = alternates."""

    def __init__(
        self,
        cfg: Config,
        autostart_enabled: bool,
        preview: PreviewFn,
        on_recording: Optional[RecordingFn] = None,
        parent: QWidget | None = None,
        *,
        preview_effect: Optional[EffectPreviewFn] = None,
        preview_warning: Optional[Callable[[Optional[Config]], None]] = None,
        on_check_updates: Optional[Callable[[], None]] = None,
        on_install_update: Optional[Callable[[], None]] = None,
        available_update_version: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle(tr("settings.title"))
        self.resize(960, 700)
        self.setMinimumSize(900, 520)
        self._result = cfg
        self._preview = preview
        self._preview_effect_fn = preview_effect
        self._preview_warning_fn = preview_warning
        self._on_check_updates = on_check_updates
        self._on_install_update = on_install_update
        unit = " " + tr("unit.min")

        # ============================ Breaks (0) ============================
        self.work = MinutesCombo(WORK_PRESETS, 1, 480)
        self.brk = MinutesCombo(BREAK_PRESETS, 0.25, 120)
        self.idle = MinutesCombo(IDLE_PRESETS, 1, 240)
        self.postpone_minutes = _spin(1, 120, 5, unit)
        self.warning = _combo([(self._warning_label(v), str(v)) for v in WARNING_PRESETS])
        self.warning.currentIndexChanged.connect(self._update_visibility)
        schedule = _Card(tr("card.schedule"))
        schedule.row(tr("timer.work"), self.work)
        schedule.row(tr("timer.break"), self.brk)
        schedule.row(tr("timer.postpone"), self.postpone_minutes)
        schedule.row(None, _hint(tr("timer.hint")))

        self.media_keep = ToggleSwitch(small=True)
        self.media_strict = ToggleSwitch(small=True)
        self.media_keep.toggled.connect(self._update_visibility)
        away = _Card(tr("card.away"))
        away.row(tr("timer.idle"), self.idle)
        away.row(None, _hint(tr("timer.idle_hint")))
        away.row(None, _switch_row(tr("timer.media_keep"), self.media_keep))
        away.row(None, _hint(tr("timer.media_keep_hint")))
        self._media_strict_row = away.row(None, _switch_row(tr("timer.media_strict"), self.media_strict))
        self._strict_hint = away.row(None, _hint(tr("timer.media_strict_hint")))
        self._away = away

        self.call_keep = ToggleSwitch(small=True)
        self.call_mute = ToggleSwitch(small=True)
        calls = _Card(tr("card.calls"))
        calls.row(None, _switch_row(tr("call.keep"), self.call_keep))
        calls.row(None, _switch_row(tr("call.mute"), self.call_mute))
        calls.row(None, _hint(tr("call.hint")))

        self.micro_on = ToggleSwitch(small=True)
        self.micro_on.toggled.connect(self._update_visibility)
        self.micro_every = _spin(5, 120, 5, unit)
        self.micro_secs = _spin(5, 120, 5, " " + tr("unit.sec"))
        self.micro_style = _combo([(tr("micro.style.blink"), "blink"), (tr("micro.style.steady"), "steady")])
        self.micro_color = ColorButton(cfg.micro_color, tr("micro.color"))
        micro = _Card(tr("card.micro"))
        micro.row(None, _switch_row(tr("micro.enable"), self.micro_on))
        micro.row(tr("micro.every"), self.micro_every)
        micro.row(tr("micro.secs"), self.micro_secs)
        micro.row(tr("vis.style"), self.micro_style)
        micro.row(tr("micro.color"), self.micro_color)
        self._micro_hint = micro.row(None, _hint(tr("micro.hint")))
        self._micro = micro

        self.quiet = ToggleSwitch(small=True)
        self.quiet.toggled.connect(self._update_visibility)
        self.work_start = self._time_edit()
        self.work_end = self._time_edit()
        self._hours_row = QWidget()
        hr = QHBoxLayout(self._hours_row)
        hr.setContentsMargins(0, 0, 0, 0)
        hr.addWidget(self.work_start)
        hr.addWidget(QLabel("–"))
        hr.addWidget(self.work_end)
        hr.addStretch(1)
        self._day_boxes: list[QCheckBox] = []
        self._days_row = QWidget()
        dr = QHBoxLayout(self._days_row)
        dr.setContentsMargins(0, 0, 0, 0)
        dr.setSpacing(10)
        for d in range(1, 8):
            cb = QCheckBox(tr(f"day.{d}"))
            self._day_boxes.append(cb)
            dr.addWidget(cb)
        dr.addStretch(1)
        hours = _Card(tr("card.hours"))
        hours.row(None, _switch_row(tr("hours.enable"), self.quiet))
        hours.row(tr("hours.time"), self._hours_row)
        hours.row(tr("hours.days"), self._days_row)
        self._hours_hint = hours.row(None, _hint(tr("hours.hint")))
        self._hours = hours

        # ============================ Effects (1) ===========================
        # Master switch: off = Audio Only.
        self.visuals_toggle = ToggleSwitch()
        self.visuals_toggle.toggled.connect(self._update_visibility)
        visuals_card = _Card("")
        visuals_card.row(None, _toggle_row(tr("vis.visuals_title"), tr("vis.visuals_hint"), self.visuals_toggle))

        # Break effect: one fixed effect (dropdown) or a rotation (foldable groups).
        self.effect_rotate = ToggleSwitch(small=True)
        self.effect_rotate.toggled.connect(self._update_visibility)
        self.effect_fixed = self._effect_combo()
        self.effect_fixed.currentIndexChanged.connect(self._update_visibility)
        self._effect_options: dict[str, dict] = {}
        self._effect_edit_btns: dict[str, QPushButton] = {}
        fixed_play = _play_button(tr("rot.preview_effect"), enabled=self._preview_effect_fn is not None)
        fixed_play.clicked.connect(lambda: self._preview_effect(self.effect_fixed.currentData()))
        self._fixed_edit_btn = _edit_button(False)
        self._fixed_edit_btn.clicked.connect(lambda: self._open_effect_options(self.effect_fixed.currentData()))
        effect_fixed_row = QWidget()
        efl = QHBoxLayout(effect_fixed_row)
        efl.setContentsMargins(0, 0, 0, 0)
        efl.setSpacing(6)
        efl.addWidget(self.effect_fixed, 1)
        efl.addWidget(self._fixed_edit_btn)
        efl.addWidget(fixed_play)

        self._effect_boxes: dict[str, QCheckBox] = {}
        self._effect_sections: list[tuple[_Collapsible, list[str]]] = []
        effects_list = QWidget()
        elv = QVBoxLayout(effects_list)
        elv.setContentsMargins(0, 0, 0, 0)
        elv.setSpacing(2)
        for group, ids in EFFECT_GROUPS:
            sec = _Collapsible(tr(f"group.{group}"))
            boxes = []
            for idx, eid in enumerate(ids):
                cb = QCheckBox(effect_label(eid))
                cb.toggled.connect(self._update_visibility)
                self._effect_boxes[eid] = cb
                boxes.append(cb)
                cell = QWidget()
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setSpacing(4)
                cl.addWidget(cb, 1)
                if eid in EFFECT_OPTIONS_SCHEMA:
                    eb = _edit_button(False)
                    eb.clicked.connect(lambda _=False, e=eid: self._open_effect_options(e))
                    self._effect_edit_btns[eid] = eb
                    cl.addWidget(eb)
                if self._preview_effect_fn is not None:
                    play = _play_button(tr("rot.preview_effect"))
                    play.clicked.connect(lambda _=False, e=eid: self._preview_effect(e))
                    cl.addWidget(play)
                sec.grid.addWidget(cell, idx // 2, idx % 2)
            if len(ids) > 1:
                sec.toggle_all.clicked.connect(lambda _=False, bx=boxes: self._toggle_group(bx))
            else:
                sec.toggle_all.hide()
            self._effect_sections.append((sec, list(ids)))
            elv.addWidget(sec)
        effect_tools = QWidget()
        etl = QHBoxLayout(effect_tools)
        etl.setContentsMargins(0, 2, 0, 2)
        etl.setSpacing(6)
        for icon_txt, key, fn in (
            ("✓  ", "rot.btn_all", lambda: self._check_all(self._effect_boxes, True)),
            ("○  ", "rot.btn_none", lambda: self._check_all(self._effect_boxes, False)),
        ):
            b = QPushButton(icon_txt + tr(key))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            etl.addWidget(b)
        etl.addStretch(1)
        for icon_txt, key, fn in (
            ("▾ ", "rot.expand_all", lambda: self._expand_sections(True)),
            ("▴ ", "rot.collapse_all", lambda: self._expand_sections(False)),
        ):
            b = QPushButton(icon_txt + tr(key), objectName="flat")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            etl.addWidget(b)
        etl.addStretch(1)
        self._effects_badge = _badge()
        self.fade = _spin(200, 5000, 100, " ms")
        effect_card = _Card(tr("card.effect"))
        effect_card.row(None, _switch_row(tr("eff.rotate"), self.effect_rotate))
        self._effect_fixed_row = effect_card.row(tr("eff.fixed"), effect_fixed_row)
        self._effect_tools_row = effect_card.row(None, effect_tools)
        self._effect_list_row = effect_card.row(None, effects_list)
        self._effect_badge_row = effect_card.row(None, self._effects_badge)
        effect_card.row(tr("vis.fade"), self.fade)
        self._effect_card = effect_card

        # Edge Glow look (shared by every edge effect)
        self.blink_count = _spin(2, 5, 1, "")
        self.overlay_opacity = PercentSlider(5, 80)
        self.edge_depth = PercentSlider(4, MAX_EDGE_DEPTH)
        edge_card = _Card(tr("card.edge_look"))
        edge_card.row(tr("vis.blink_count"), self.blink_count)
        edge_card.row(tr("vis.edge_opacity"), self.overlay_opacity)
        edge_card.row(tr("vis.edge_depth"), self.edge_depth)
        self._edge_card = edge_card

        # Warm Dim
        self.dim_color = ColorButton(cfg.dim_color, tr("vis.dim_dlg"))
        self.dim_opacity = PercentSlider(5, 80)
        dim_card = _Card(tr("mode.warm_dim"))
        dim_card.row(tr("vis.dim_color"), self.dim_color)
        dim_card.row(tr("vis.dim_opacity"), self.dim_opacity)
        self._dim_card = dim_card

        # Accent color (glow, panel, bar, warning): one color or a rotation.
        self.color_rotate = ToggleSwitch(small=True)
        self.color_rotate.toggled.connect(self._update_visibility)
        self.color_fixed = QComboBox()
        self._colors_custom: list[str] = []
        self._color_boxes: dict[str, QCheckBox] = {}
        self._colors_container = QWidget()
        self._colors_grid = QGridLayout(self._colors_container)
        self._colors_grid.setContentsMargins(0, 0, 0, 0)
        self._colors_grid.setHorizontalSpacing(12)
        self._colors_grid.setVerticalSpacing(6)
        self._colors_badge = _badge()
        add_color_btn = QPushButton(tr("rot.colors_add"))
        add_color_btn.clicked.connect(self._add_color)
        add_color_row = QWidget()
        acr = QHBoxLayout(add_color_row)
        acr.setContentsMargins(0, 0, 0, 0)
        acr.addWidget(add_color_btn)
        acr.addStretch(1)
        colors_card = _Card(tr("card.colors"))
        colors_card.row(None, _switch_row(tr("color.rotate"), self.color_rotate))
        self._color_fixed_row = colors_card.row(tr("color.fixed"), self.color_fixed)
        self._color_grid_row = colors_card.row(None, self._colors_container)
        self._color_badge_row = colors_card.row(None, self._colors_badge)
        colors_card.row(None, add_color_row)
        self._colors_card = colors_card

        # How often every rotation switches (effects, colors, panel corners, sounds)
        self.rotation_period = _combo([(tr(f"rot.period.{p}"), p) for p in ROTATION_PERIODS])
        rotation_card = _Card(tr("card.rotation"))
        self._rotation_status = _badge()
        rotation_card.row(tr("rot.period"), self.rotation_period)
        rotation_card.row(None, self._rotation_status)
        rotation_card.row(None, _hint(tr("rot.period_hint")))
        self._rotation_card = rotation_card

        # ========================= Break panel (2) ==========================
        self.hud_audio = ToggleSwitch(small=True)
        self.hud_audio.toggled.connect(self._update_visibility)
        self.show_counter = ToggleSwitch(small=True)
        self.show_counter.toggled.connect(self._update_visibility)
        self.corner_rotate = ToggleSwitch(small=True)
        self.corner_rotate.toggled.connect(self._update_visibility)
        self.corner_fixed = _combo([(corner_label(c), c) for c in HUD_CORNERS])
        self._corner_boxes: dict[str, QCheckBox] = {}
        corners_widget = QWidget()
        cg = QGridLayout(corners_widget)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setHorizontalSpacing(18)
        cg.setVerticalSpacing(6)
        cells = {"top_left": (0, 0), "top_right": (0, 1), "bottom_left": (1, 0), "bottom_right": (1, 1)}
        for corner in HUD_CORNERS:                      # dict order = pool order
            cb = QCheckBox(corner_label(corner))
            cb.toggled.connect(self._update_visibility)
            self._corner_boxes[corner] = cb
            cg.addWidget(cb, *cells[corner])
        self._corners_badge = _badge()
        self.show_since_break = ToggleSwitch(small=True)
        self.countdown_clickable = ToggleSwitch(small=True)
        counter = _Card(tr("card.countdown"))
        self._hud_audio_row = counter.row(None, _switch_row(tr("vis.hud_audio"), self.hud_audio))
        counter.row(None, _switch_row(tr("vis.show_counter"), self.show_counter))
        counter.row(None, _hint(tr("vis.panel_hint")))
        self._corner_rotate_row = counter.row(None, _switch_row(tr("corner.rotate"), self.corner_rotate))
        self._corner_fixed_row = counter.row(tr("vis.corner"), self.corner_fixed)
        self._corners_widget = counter.row(tr("vis.corner"), corners_widget)
        self._corners_badge_row = counter.row(None, self._corners_badge)
        self._since_break_row = counter.row(None, _switch_row(tr("vis.show_since_break"), self.show_since_break))
        self._clickable_row = counter.row(None, _switch_row(tr("vis.countdown_clickable"), self.countdown_clickable))
        self._clickable_hint = counter.row(None, _hint(tr("vis.countdown_clickable_hint")))
        self._counter = counter

        # Progress bar (follows the panel's corner edge)
        self.show_bar = ToggleSwitch(small=True)
        self.show_bar.toggled.connect(self._update_visibility)
        self.bar_height = _spin(2, 12, 1, " px")
        self.bar_opacity = PercentSlider(10, 100)
        bar = _Card(tr("card.bar"))
        bar.row(None, _switch_row(tr("vis.show_bar"), self.show_bar))
        bar.row(tr("vis.bar_height"), self.bar_height)
        bar.row(tr("vis.bar_opacity"), self.bar_opacity)
        bar.row(None, _hint(tr("vis.bar_follows_corner")))
        self._bar = bar

        # Heads-up before a break: time and look in one place
        self.warning_opacity = PercentSlider(5, 60)
        self.warning_depth = PercentSlider(2, 20)
        self._warn_preview_btn = _play_button(tr("warn.preview"), enabled=self._preview_warning_fn is not None)
        self._warn_preview_btn.clicked.connect(self._preview_warning)
        warn_prev_row = QWidget()
        wpr = QHBoxLayout(warn_prev_row)
        wpr.setContentsMargins(0, 0, 0, 0)
        wpr.setSpacing(8)
        wpr.addWidget(self._warn_preview_btn)
        wpr.addWidget(QLabel(tr("warn.preview")))
        wpr.addStretch(1)
        self.shake_postpone = ToggleSwitch(small=True)
        warn = _Card(tr("card.warning"))
        warn.row(tr("warn.time"), self.warning)
        self._warn_rows = [
            warn.row(tr("warn.opacity"), self.warning_opacity),
            warn.row(tr("warn.depth"), self.warning_depth),
            warn.row(None, warn_prev_row),
            warn.row(None, _switch_row(tr("warn.shake"), self.shake_postpone)),
            warn.row(None, _hint(tr("warn.shake_hint"))),
            warn.row(None, _hint(tr("warn.hint"))),
        ]
        self._warn = warn

        # Multi-monitor
        self.hud_screen = _combo(self._screen_choices())
        self.effect_screens = _combo([(tr("scr.effect_all"), "all"), (tr("scr.effect_hud"), "hud")])
        screens_card = _Card(tr("card.screens"))
        screens_card.row(tr("scr.hud"), self.hud_screen)
        screens_card.row(tr("scr.effect"), self.effect_screens)
        screens_card.row(None, _hint(tr("scr.hint")))
        self._screens_card = screens_card

        # ============================ Sound (3) =============================
        self.sound_toggle = ToggleSwitch()
        self.sound_toggle.toggled.connect(self._update_visibility)
        self.sound_rotate = ToggleSwitch(small=True)
        self.sound_rotate.toggled.connect(self._update_visibility)
        sound_master_card = _Card("")
        sound_master_card.row(None, _toggle_row(tr("snd.enable"), tr("snd.master_hint"), self.sound_toggle))
        self._sound_rotate_row = sound_master_card.row(None, _switch_row(tr("snd.rotate"), self.sound_rotate))

        self._snd_start = self._build_sound_card(tr("card.sounds_start"), "start")
        self._snd_end = self._build_sound_card(tr("card.sounds_end"), "end")
        self.custom_start_path = self._snd_start.custom_edit
        self.custom_end_path = self._snd_end.custom_edit
        self._sounds_start_card = self._snd_start.card
        self._sounds_end_card = self._snd_end.card

        self.volume = PercentSlider(0, MAX_VOLUME)
        open_folder = QPushButton(tr("snd.open_folder"))
        open_folder.clicked.connect(self._open_sounds_folder)
        folder_row = QWidget()
        fr = QHBoxLayout(folder_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.addWidget(open_folder)
        fr.addStretch(1)
        vol_card = _Card(tr("snd.volume"))
        vol_card.row(tr("snd.volume"), self.volume)
        vol_card.row(None, _hint(tr("snd.volume_hint")))
        vol_card.row(tr("snd.my_sounds"), folder_row)
        vol_card.row(None, _hint(tr("snd.folder_hint")))
        self._vol_card = vol_card

        # =========================== General (3) ============================
        self.language = _combo([(LANGUAGE_NAMES[c], c) for c in LANGUAGES])
        self.autostart = ToggleSwitch(small=True)
        self.autostart.setChecked(autostart_enabled)
        general = _Card(tr("card.general"))
        general.row(tr("sys.language"), self.language)
        general.row(None, _switch_row(tr("sys.autostart"), self.autostart))
        general.row(tr("sys.version"), QLabel(__version__, objectName="hint"))
        repo_url = f"https://github.com/{REPO}"
        github_link = QLabel(f'<a href="{repo_url}" style="color: {ACCENT}; text-decoration: none;">github.com/{REPO}</a>')
        github_link.setOpenExternalLinks(True)
        github_link.setCursor(Qt.CursorShape.PointingHandCursor)
        github_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        general.row(tr("sys.github"), github_link)

        self.hk_skip = HotkeyEdit(on_recording)
        self.hk_pause = HotkeyEdit(on_recording)
        self.hk_postpone = HotkeyEdit(on_recording)
        self.hk_break_now = HotkeyEdit(on_recording)
        self.hk_break_now_on = ToggleSwitch(small=True)
        self.hk_skip_on = ToggleSwitch(small=True)
        self.hk_postpone_on = ToggleSwitch(small=True)
        self.hk_pause_on = ToggleSwitch(small=True)
        self.pause_minutes = _spin(1, 720, 5, unit)
        hk = _Card(tr("card.hotkeys"))
        for label_key, check, edit in (("hk.skip", self.hk_skip_on, self.hk_skip),
                                       ("hk.postpone", self.hk_postpone_on, self.hk_postpone),
                                       ("hk.break_now", self.hk_break_now_on, self.hk_break_now),
                                       ("hk.pause", self.hk_pause_on, self.hk_pause)):
            edit.setFixedWidth(170)
            check.toggled.connect(edit.setEnabled)
            check.toggled.connect(self._update_visibility)
            hk.row(None, self._hotkey_row(tr(label_key), check, edit))
        hk.row(tr("hk.pause_len"), self.pause_minutes)
        hk.row(None, _hint(tr("hk.hint")))
        self._hk = hk

        self.exclude_capture = ToggleSwitch(small=True)
        privacy = _Card(tr("card.privacy"))
        privacy.row(None, _switch_row(tr("sys.capture"), self.exclude_capture))
        privacy.row(None, _hint(tr("sys.capture_hint")))
        open_logs_btn = QPushButton(tr("sys.open_logs"))
        open_logs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_logs_btn.clicked.connect(self._open_logs_folder)
        logs_row = QWidget()
        ll = QHBoxLayout(logs_row)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(open_logs_btn, 0)
        ll.addStretch(1)
        privacy.row(tr("sys.logs"), logs_row)

        self.check_updates = ToggleSwitch(small=True)
        self._upd_check_btn = QPushButton(tr("upd.check_now"))
        self._upd_check_btn.setEnabled(self._on_check_updates is not None)
        self._upd_check_btn.clicked.connect(self._trigger_update_check)
        self._upd_install_btn = QPushButton("", objectName="primary")
        self._upd_install_btn.setVisible(False)
        self._upd_install_btn.clicked.connect(lambda: self._on_install_update() if self._on_install_update else None)
        self._upd_status = _hint("")
        upd_row = QWidget()
        ul = QHBoxLayout(upd_row)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(8)
        ul.addWidget(self._upd_check_btn)
        ul.addWidget(self._upd_install_btn)
        ul.addWidget(self._upd_status, 1)
        updates = _Card(tr("card.updates"))
        updates.row(None, _switch_row(tr("upd.auto"), self.check_updates))
        updates.row(None, upd_row)
        if available_update_version:
            self.set_update_available(available_update_version)

        # ============================ Assemble ==============================
        pages = [
            (tr("nav.breaks"), [schedule, micro, away, calls, hours]),                  # 0
            (tr("nav.panel"), [counter, bar, warn, screens_card]),                      # 1
            (tr("nav.effects"), [visuals_card, effect_card, edge_card, dim_card,
                                 colors_card]),                                         # 2
            (tr("nav.sound"), [sound_master_card, self._sounds_start_card,
                               self._sounds_end_card, vol_card]),                       # 3
            (tr("nav.general"), [general, rotation_card, updates, hk, privacy]),        # 4
        ]
        self._nav = QListWidget(objectName="nav")
        self._nav.setFixedWidth(170)
        self._nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        stack = QStackedWidget()
        for name, cards in pages:
            self._nav.addItem(QListWidgetItem(name))
            stack.addWidget(_page(name, cards))
        self._nav.currentRowChanged.connect(stack.setCurrentIndex)
        self._nav.setCurrentRow(0)

        self._factory_reset = False
        defaults = QPushButton(tr("settings.btn.defaults"), objectName="flat")
        defaults.clicked.connect(self._on_factory_reset)
        cancel = QPushButton(tr("settings.btn.cancel"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(tr("settings.btn.save"), objectName="primary")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addWidget(defaults)
        bottom.addStretch(1)
        bottom.addWidget(cancel)
        bottom.addWidget(save)

        body = QHBoxLayout()
        body.setSpacing(18)
        body.addWidget(self._nav)
        body.addWidget(stack, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(14)
        root.addLayout(body, 1)
        root.addLayout(bottom)

        self.setStyleSheet(settings_qss())
        self._wheel_guard = _WheelToScroll(self)
        for w in self.findChildren((QComboBox, QAbstractSpinBox, QSlider)):
            w.installEventFilter(self._wheel_guard)
            w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for combo in self.findChildren(QComboBox):
            # Long item texts (screen names, effect names) must not widen the page.
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
        self._loading = False
        self._load(cfg)

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _warning_label(seconds: int) -> str:
        if seconds == 0:
            return tr("warn.off")
        if seconds < 60:
            return f"{seconds} {tr('unit.sec')}"
        return f"{seconds // 60} {tr('unit.min')}"

    @staticmethod
    def _hotkey_row(label_text: str, toggle: ToggleSwitch, edit: QWidget) -> QWidget:
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lbl = QLabel(label_text)
        lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        lbl.mousePressEvent = lambda _e, t=toggle: t.click() if t.isEnabled() else None  # type: ignore[method-assign]
        lay.addWidget(toggle)
        lay.addWidget(lbl, 1)
        lay.addWidget(edit)
        return row

    @staticmethod
    def _time_edit() -> QTimeEdit:
        t = QTimeEdit()
        t.setDisplayFormat("HH:mm")
        t.setButtonSymbols(QTimeEdit.ButtonSymbols.NoButtons)
        t.setFixedWidth(80)
        return t

    @staticmethod
    def _toggle_group(boxes: list[QCheckBox]) -> None:
        """All ticked → clear the group, otherwise tick all of it."""
        target = not all(cb.isChecked() for cb in boxes)
        for cb in boxes:
            cb.setChecked(target)

    @staticmethod
    def _check_all(boxes: dict[str, QCheckBox], on: bool) -> None:
        for cb in boxes.values():
            if cb.isEnabled():
                cb.setChecked(on)

    def _expand_sections(self, on: bool) -> None:
        for sec, _ids in self._effect_sections:
            sec.set_expanded(on)

    @staticmethod
    def _effect_combo() -> QComboBox:
        """All effects in one dropdown, with the group names as non-selectable headers."""
        combo = QComboBox()
        combo.setMaxVisibleItems(24)
        model = combo.model()
        for group, ids in EFFECT_GROUPS:
            combo.addItem(tr(f"group.{group}"), None)
            head = model.item(combo.count() - 1)          # type: ignore[attr-defined]
            head.setEnabled(False)
            font = head.font()
            font.setBold(True)
            head.setFont(font)
            for eid in ids:
                combo.addItem(effect_label(eid), eid)
        return combo

    def _picked(self, boxes: dict[str, QCheckBox]) -> list[str]:
        return [k for k, cb in boxes.items() if cb.isChecked()]

    @staticmethod
    def _unpicked(boxes: dict[str, QCheckBox]) -> list[str]:
        """Config stores what is switched OFF (new items join the rotation by themselves)."""
        return [k for k, cb in boxes.items() if not cb.isChecked()]

    def _effect_choices(self) -> list[str]:
        """Effects the current dialog state would use."""
        if self.effect_rotate.isChecked():
            return self._picked(self._effect_boxes)
        fixed = self.effect_fixed.currentData()
        return [fixed] if fixed else []

    def _color_choices(self) -> list[str]:
        if self.color_rotate.isChecked():
            return self._picked(self._color_boxes)
        fixed = self.color_fixed.currentData()
        return [fixed] if fixed else []

    def _build_sound_card(self, title: str, kind: str) -> SimpleNamespace:
        fixed = QComboBox()
        for sid, label in sound_choices():
            fixed.addItem(label, sid)
        fixed.currentIndexChanged.connect(self._update_visibility)
        play = _play_button(tr("snd.preview"))
        play.clicked.connect(lambda _=False: self._preview_sound(fixed.currentData(), kind))
        fixed_row = QWidget()
        frl = QHBoxLayout(fixed_row)
        frl.setContentsMargins(0, 0, 0, 0)
        frl.setSpacing(8)
        frl.addWidget(fixed, 1)
        frl.addWidget(play)

        boxes: dict[str, QCheckBox] = {}
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(5)
        for idx, (sid, label) in enumerate(sound_choices()):
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(6)
            cb = QCheckBox(label)
            cb.toggled.connect(self._update_visibility)
            p = _play_button(tr("snd.preview"))
            p.clicked.connect(lambda _=False, s=sid, k=kind: self._preview_sound(s, k))
            cl.addWidget(cb, 1)
            cl.addWidget(p)
            boxes[sid] = cb
            grid.addWidget(cell, idx // 2, idx % 2)

        btns = QWidget()
        bl = QHBoxLayout(btns)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        calm_btn = QPushButton(tr("snd.btn_calm"))
        calm_btn.clicked.connect(lambda: [cb.setChecked(sid in CALM_SOUND_IDS) for sid, cb in boxes.items()])
        all_btn = QPushButton(tr("rot.btn_all"))
        all_btn.clicked.connect(lambda: [cb.setChecked(sid != "custom") for sid, cb in boxes.items()])
        none_btn = QPushButton(tr("rot.btn_none"))
        none_btn.clicked.connect(lambda: [cb.setChecked(False) for cb in boxes.values()])
        for b in (calm_btn, all_btn, none_btn):
            bl.addWidget(b)
        bl.addStretch(1)

        badge = _badge()
        custom_edit, custom_row = self._custom_picker()
        card = _Card(title)
        ns = SimpleNamespace(card=card, fixed=fixed, boxes=boxes, badge=badge, custom_edit=custom_edit)
        ns.fixed_row = card.row(tr("snd.fixed"), fixed_row)
        ns.btns = card.row(None, btns)
        ns.grid = card.row(None, grid_widget)
        ns.badge_row = card.row(None, badge)
        ns.custom_row = card.row(tr("snd.custom_file"), custom_row)
        ns.custom_hint = card.row(None, _hint(tr("snd.hint")))
        return ns

    def _sound_picks(self, ns: SimpleNamespace) -> list[str]:
        if self.sound_rotate.isChecked():
            return self._picked(ns.boxes)
        return [ns.fixed.currentData()]

    @staticmethod
    def _pool_status_text(labels: list[str]) -> str:
        if not labels:
            return ""
        if len(labels) == 1:
            return tr("pool.fixed", name=labels[0])
        return tr("pool.alternating", n=len(labels))

    def _update_visibility(self, *_args) -> None:
        self._refresh_effect_edit_buttons()
        if self._loading:
            return
        audio = not self.visuals_toggle.isChecked()
        effects = self._effect_choices()
        edge = (not audio) and any(e != "warm_dim" for e in effects)
        dim = (not audio) and "warm_dim" in effects
        hud_shown = (not audio) or self.hud_audio.isChecked()
        bar_on = self.show_bar.isChecked() and hud_shown
        counter_on = self.show_counter.isChecked() and hud_shown
        warn_on = (self.warning.currentData() or "0") != "0"

        # --- effects page
        rot_e = self.effect_rotate.isChecked()
        self._effect_card.setVisible(not audio)
        for w in (self._effect_tools_row, self._effect_list_row, self._effect_badge_row):
            self._effect_card.show_row(w, rot_e)
        self._effect_card.show_row(self._effect_fixed_row, not rot_e)
        for sec, ids in self._effect_sections:
            sec.set_count(sum(self._effect_boxes[e].isChecked() for e in ids), len(ids))
        picked_effects = self._picked(self._effect_boxes)
        if len(picked_effects) == 1:
            self._effects_badge.setText(tr("pool.fixed", name=effect_label(picked_effects[0])))
        elif picked_effects:
            self._effects_badge.setText(tr("pool.alternating_equal", n=len(picked_effects)))
        else:
            self._effects_badge.setText(tr("pool.empty"))
        self._edge_card.setVisible(edge)
        self._edge_card.show_row(self.blink_count, "blink_stay" in effects)
        self._dim_card.setVisible(dim)

        rot_c = self.color_rotate.isChecked()
        self._colors_card.setVisible((not audio) or bar_on or counter_on or warn_on)
        self._colors_card.show_row(self._color_fixed_row, not rot_c)
        self._colors_card.show_row(self._color_grid_row, rot_c)
        self._colors_card.show_row(self._color_badge_row, rot_c)
        self._colors_badge.setText(self._pool_status_text(self._picked(self._color_boxes)) or tr("pool.empty"))

        # --- break panel page
        self._counter.show_row(self._hud_audio_row, audio)
        rot_k = self.corner_rotate.isChecked()
        corner_used = counter_on or bar_on
        self._counter.show_row(self._corner_rotate_row, corner_used)
        self._counter.show_row(self._corner_fixed_row, corner_used and not rot_k)
        self._counter.show_row(self._corners_widget, corner_used and rot_k)
        self._counter.show_row(self._corners_badge_row, corner_used and rot_k)
        self._corners_badge.setText(self._pool_status_text(
            [corner_label(c) for c in self._picked(self._corner_boxes)]) or tr("pool.empty"))
        for w in (self._since_break_row, self._clickable_row, self._clickable_hint):
            self._counter.show_row(w, counter_on)
        self._bar.setVisible(hud_shown)
        self._bar.show_row(self.bar_height, bar_on)
        self._bar.show_row(self.bar_opacity, bar_on)
        self._warn.setVisible(not audio)
        for w in self._warn_rows:
            self._warn.show_row(w, warn_on)

        # --- sound page
        snd_on = self.sound_toggle.isChecked()
        rot_s = self.sound_rotate.isChecked()
        self._sound_rotate_row.setEnabled(snd_on)
        sound_labels = dict(sound_choices())
        for ns in (self._snd_start, self._snd_end):
            ns.card.setEnabled(snd_on)
            ns.card.show_row(ns.fixed_row, not rot_s)
            for w in (ns.btns, ns.grid, ns.badge_row):
                ns.card.show_row(w, rot_s)
            picks = self._picked(ns.boxes)
            ns.badge.setText(self._pool_status_text([sound_labels.get(s, s) for s in picks]) or tr("pool.empty"))
            custom = "custom" in self._sound_picks(ns)
            ns.card.show_row(ns.custom_row, custom)
            ns.card.show_row(ns.custom_hint, custom)
        self._vol_card.setEnabled(snd_on)

        # One period for every rotation, shown while anything rotates.
        rotating = [name for name, on in (
            ("rot.what.effects", (not audio) and rot_e),
            ("rot.what.colors", ((not audio) or bar_on or counter_on or warn_on) and rot_c),
            ("rot.what.corners", corner_used and rot_k),
            ("rot.what.sounds", snd_on and rot_s)) if on]
        self._rotation_status.setText(
            tr("rot.now", what=", ".join(tr(k) for k in rotating)) if rotating else tr("rot.none"))
        self.rotation_period.setEnabled(bool(rotating))

        # --- breaks / general pages
        self._hk.show_row(self.pause_minutes, self.hk_pause_on.isChecked())
        mo = self.micro_on.isChecked()
        for w in (self.micro_every, self.micro_secs, self.micro_style, self.micro_color, self._micro_hint):
            self._micro.show_row(w, mo)
        q = self.quiet.isChecked()
        self._hours.show_row(self._hours_row, q)
        self._hours.show_row(self._days_row, q)
        self._hours.show_row(self._hours_hint, q)
        self._away.show_row(self._media_strict_row, self.media_keep.isChecked())
        self._away.show_row(self._strict_hint, self.media_keep.isChecked())

    def _rebuild_colors(self, checked: set[str], fixed: Optional[str] = None) -> None:
        """Rebuild the rotation grid and the fixed-color dropdown (defaults + own colors)."""
        if fixed is None:
            fixed = self.color_fixed.currentData()
        while self._colors_grid.count():
            item = self._colors_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._color_boxes.clear()
        defaults_upper = [c.upper() for c in DEFAULT_COLORS]
        all_colors = defaults_upper + [c.upper() for c in self._colors_custom if c.upper() not in defaults_upper]
        if fixed and fixed.upper() not in all_colors:
            all_colors.append(fixed.upper())
        for idx, hex_c in enumerate(all_colors):
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(6)
            cb = QCheckBox()
            cb.setChecked(hex_c in checked)
            cb.toggled.connect(self._update_visibility)
            swatch = QFrame()
            swatch.setFixedSize(22, 16)
            swatch.setStyleSheet(f"background:{hex_c}; border:1px solid #3A3F47; border-radius:4px;")
            cl.addWidget(cb)
            cl.addWidget(swatch)
            cl.addWidget(QLabel(hex_c))
            if hex_c not in defaults_upper:
                rm = QPushButton("×")
                rm.setFixedSize(22, 22)
                rm.setToolTip(tr("rot.colors_remove"))
                rm.clicked.connect(lambda _=False, col=hex_c: self._remove_color(col))
                cl.addWidget(rm)
            cl.addStretch(1)
            self._color_boxes[hex_c] = cb
            self._colors_grid.addWidget(cell, idx // 2, idx % 2)
        self.color_fixed.blockSignals(True)
        self.color_fixed.clear()
        for hex_c in all_colors:
            pm = QPixmap(18, 12)
            pm.fill(QColor(hex_c))
            self.color_fixed.addItem(QIcon(pm), hex_c, hex_c)
        self._set_combo(self.color_fixed, (fixed or all_colors[0]).upper())
        self.color_fixed.blockSignals(False)

    def _add_color(self) -> None:
        for i, c in enumerate(PRESET_COLORS):
            QColorDialog.setCustomColor(i, QColor(c))
        dlg = QColorDialog(QColor("#FF5C8D"), self.window())
        dlg.setWindowTitle(tr("rot.colors_pick"))
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selectedColor().isValid():
                hex_c = dlg.selectedColor().name().upper()
                checked = set(self._picked(self._color_boxes))
                checked.add(hex_c)
                if hex_c not in {c.upper() for c in DEFAULT_COLORS} and hex_c not in self._colors_custom:
                    self._colors_custom.append(hex_c)
                # A new color is ticked in the rotation and becomes the fixed color.
                self._rebuild_colors(checked, hex_c)
                self._update_visibility()
        finally:
            dlg.deleteLater()

    def _remove_color(self, hex_c: str) -> None:
        checked = {c for c in self._picked(self._color_boxes) if c != hex_c}
        self._colors_custom = [c for c in self._colors_custom if c.upper() != hex_c.upper()]
        fixed = self.color_fixed.currentData()
        self._rebuild_colors(checked, None if fixed == hex_c else fixed)
        if fixed == hex_c:
            self.color_fixed.setCurrentIndex(0)
        self._update_visibility()

    def _choice_fields(self, prev: Config) -> dict:
        """Effect / color / corner / sound choices as Config fields. Pools are kept
        even while their rotation is off, so switching it back on restores them."""
        return dict(
            visuals_enabled=self.visuals_toggle.isChecked(),
            effect_rotate=self.effect_rotate.isChecked(),
            effect_fixed=self.effect_fixed.currentData() or prev.effect_fixed,
            effect_skip=join_csv(self._unpicked(self._effect_boxes)),
            effect_options=validate_effect_options(self._effect_options),
            color_rotate=self.color_rotate.isChecked(),
            color_fixed=(self.color_fixed.currentData() or prev.color_fixed).upper(),
            color_skip=join_csv(self._unpicked(self._color_boxes)),
            colors_custom=join_csv(self._colors_custom),
            corner_rotate=self.corner_rotate.isChecked(),
            corner_fixed=self.corner_fixed.currentData() or prev.corner_fixed,
            corner_skip=join_csv(self._unpicked(self._corner_boxes)),
            rotation_period=self.rotation_period.currentData(),
            sound_rotate=self.sound_rotate.isChecked(),
            sound_start_fixed=self._snd_start.fixed.currentData() or prev.sound_start_fixed,
            sound_end_fixed=self._snd_end.fixed.currentData() or prev.sound_end_fixed,
            sound_start_skip=join_csv(self._unpicked(self._snd_start.boxes)),
            sound_end_skip=join_csv(self._unpicked(self._snd_end.boxes)),
        )

    def _draft_config(self) -> Config:
        """The saved config with the look-related values currently shown in the
        dialog, so ▶ previews match what the user sees before pressing Save."""
        prev = self._result
        return replace(
            prev,
            **self._choice_fields(prev),
            overlay_opacity=self.overlay_opacity.fraction(),
            edge_depth=self.edge_depth.int_value(),
            blink_count=self.blink_count.value(),
            bar_opacity=self.bar_opacity.fraction(),
            top_bar_height=self.bar_height.value(),
            dim_color=self.dim_color.color_name(),
            dim_opacity=self.dim_opacity.fraction(),
            fade_ms=self.fade.value(),
            show_top_bar=self.show_bar.isChecked(),
            show_countdown=self.show_counter.isChecked(),
            show_since_break=self.show_since_break.isChecked(),
            countdown_clickable=self.countdown_clickable.isChecked(),
            warning_opacity=self.warning_opacity.fraction(),
            warning_depth=self.warning_depth.int_value(),
            hud_screen=self.hud_screen.currentData(),
            effect_screens=self.effect_screens.currentData(),
            exclude_from_capture=self.exclude_capture.isChecked(),
        ).validated()

    def _refresh_effect_edit_buttons(self) -> None:
        if not hasattr(self, "_effect_edit_btns"):
            return
        for eid, btn in self._effect_edit_btns.items():
            _style_edit_button(btn, bool(self._effect_options.get(eid)))
        if hasattr(self, "_fixed_edit_btn"):
            cur = self.effect_fixed.currentData()
            has_opts = cur in EFFECT_OPTIONS_SCHEMA
            self._fixed_edit_btn.setVisible(has_opts)
            if has_opts:
                _style_edit_button(self._fixed_edit_btn, bool(self._effect_options.get(cur)))

    def _open_effect_options(self, effect_id: Optional[str]) -> None:
        if not effect_id or effect_id not in EFFECT_OPTIONS_SCHEMA:
            return
        cur = dict(self._effect_options.get(effect_id, {}))

        def preview_with(eid: str, draft_opts: dict) -> None:
            if self._preview_effect_fn is None:
                return
            merged = dict(self._effect_options)
            if draft_opts:
                merged[eid] = draft_opts
            else:
                merged.pop(eid, None)
            draft_cfg = replace(self._draft_config(), effect_options=validate_effect_options(merged))
            self._preview_effect_fn(eid, self._preview_color(), draft_cfg)

        dlg = EffectOptionsDialog(
            effect_id,
            cur,
            on_preview=preview_with if self._preview_effect_fn is not None else None,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            opts = dlg.result_options()
            if opts:
                self._effect_options[effect_id] = opts
            else:
                self._effect_options.pop(effect_id, None)
            self._refresh_effect_edit_buttons()

    def _preview_effect(self, effect: Optional[str]) -> None:
        if self._preview_effect_fn is None or not effect:
            return
        colors = self._color_choices()
        draft = self._draft_config()
        self._preview_effect_fn(effect, colors[0] if colors else None, draft)

    def _preview_warning(self) -> None:
        if self._preview_warning_fn is not None:
            self._preview_warning_fn(self._draft_config())

    def _preview_sound(self, sid: str, kind: str = "start") -> None:
        edit = self.custom_start_path if kind == "start" else self.custom_end_path
        path = edit.text().strip() if sid == "custom" else ""
        self._preview(sid, path, max(self.volume.int_value(), 1), kind)

    def _custom_picker(self) -> tuple[QLineEdit, QWidget]:
        edit = QLineEdit()
        edit.setPlaceholderText(tr("snd.custom_ph"))
        browse = QPushButton(tr("snd.browse"))
        browse.clicked.connect(lambda: self._browse_sound(edit))
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        lay.addWidget(browse)
        return edit, row

    def _browse_sound(self, edit: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("snd.pick_title"), edit.text(), tr("snd.filter"))
        if path:
            edit.setText(path)

    @staticmethod
    def _screen_choices() -> list[tuple[str, str]]:
        items = [(tr("scr.primary"), "primary"), (tr("scr.cursor"), "cursor")]
        for i, scr in enumerate(QGuiApplication.screens(), start=1):
            g = scr.geometry()
            dpr = scr.devicePixelRatio()
            items.append((tr("scr.n", n=i, w=round(g.width() * dpr), h=round(g.height() * dpr)), scr.name()))
        return items

    def _open_logs_folder(self) -> None:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_PATH.parent)))

    def _open_sounds_folder(self) -> None:
        USER_SOUNDS_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(USER_SOUNDS_DIR)))

    @staticmethod
    def _set_combo(combo: QComboBox, data: str) -> None:
        combo.setCurrentIndex(max(0, combo.findData(data)))

    def _load(self, c: Config) -> None:
        self._loading = True
        try:
            self.work.set_minutes(c.work_minutes)
            self.brk.set_minutes(c.break_minutes)
            self.idle.set_minutes(c.idle_reset_minutes)
            self.postpone_minutes.setValue(c.postpone_minutes)
            idx = self.warning.findData(str(c.warning_seconds))
            if idx < 0:
                self.warning.addItem(self._warning_label(c.warning_seconds), str(c.warning_seconds))
                idx = self.warning.count() - 1
            self.warning.setCurrentIndex(idx)
            self.warning_opacity.set_fraction(c.warning_opacity)
            self.warning_depth.set_int(c.warning_depth)
            self.shake_postpone.setChecked(c.shake_to_postpone)
            self.quiet.setChecked(c.quiet_hours_enabled)
            self.work_start.setTime(QTime.fromString(c.work_start, "HH:mm"))
            self.work_end.setTime(QTime.fromString(c.work_end, "HH:mm"))
            for i, cb in enumerate(self._day_boxes, start=1):
                cb.setChecked(str(i) in c.work_days)
            self.media_keep.setChecked(c.media_keeps_timer)
            self.call_keep.setChecked(c.call_keeps_timer)
            self.micro_on.setChecked(c.micro_enabled)
            self.micro_every.setValue(c.micro_every_minutes)
            self.micro_secs.setValue(c.micro_seconds)
            self._set_combo(self.micro_style, c.micro_style)
            self.micro_color.set_color(c.micro_color)
            self.call_mute.setChecked(c.call_mutes_sound)
            self.media_strict.setChecked(c.media_require_wake_lock)

            self.visuals_toggle.setChecked(c.visuals_enabled)
            self.effect_rotate.setChecked(c.effect_rotate)
            self._set_combo(self.effect_fixed, c.effect_fixed)
            self._effect_options = {k: dict(v) for k, v in c.effect_options.items()}
            self._refresh_effect_edit_buttons()
            skipped = set(parse_csv(c.effect_skip))
            for eid, cb in self._effect_boxes.items():
                cb.setChecked(eid not in skipped)
            self._set_combo(self.rotation_period, c.rotation_period)
            self.color_rotate.setChecked(c.color_rotate)
            self._colors_custom = [col.upper() for col in parse_csv(c.colors_custom)]
            skipped = set(parse_csv(c.color_skip))
            self._rebuild_colors({col for col in all_colors(c) if col not in skipped}, c.color_fixed)

            self.overlay_opacity.set_fraction(c.overlay_opacity)
            self.edge_depth.set_int(c.edge_depth)
            self.bar_opacity.set_fraction(c.bar_opacity)
            self.bar_height.setValue(c.top_bar_height)
            self.dim_color.set_color(c.dim_color)
            self.dim_opacity.set_fraction(c.dim_opacity)
            self.fade.setValue(c.fade_ms)
            self.blink_count.setValue(c.blink_count)
            self.show_bar.setChecked(c.show_top_bar)
            self.show_counter.setChecked(c.show_countdown)
            self.corner_rotate.setChecked(c.corner_rotate)
            self._set_combo(self.corner_fixed, c.corner_fixed)
            skipped = set(parse_csv(c.corner_skip))
            for corner, cb in self._corner_boxes.items():
                cb.setChecked(corner not in skipped)
            self.show_since_break.setChecked(c.show_since_break)
            self.hud_audio.setChecked(c.hud_in_audio_only)
            self.countdown_clickable.setChecked(c.countdown_clickable)

            self.sound_toggle.setChecked(c.sound_enabled)
            self.sound_rotate.setChecked(c.sound_rotate)
            for ns, fixed, skip in ((self._snd_start, c.sound_start_fixed, c.sound_start_skip),
                                    (self._snd_end, c.sound_end_fixed, c.sound_end_skip)):
                self._set_combo(ns.fixed, fixed)
                skipped = set(parse_csv(skip))
                for sid, cb in ns.boxes.items():
                    cb.setChecked(sid not in skipped)
            self.custom_start_path.setText(c.custom_sound_path)
            self.custom_end_path.setText(c.custom_sound_end_path)
            self.volume.set_int(c.sound_volume)

            self._set_combo(self.language, c.language)
            self.exclude_capture.setChecked(c.exclude_from_capture)
            self.check_updates.setChecked(c.check_updates)
            self.hk_skip.set_value(c.hotkey_skip)
            self.hk_pause.set_value(c.hotkey_pause)
            self.hk_postpone.set_value(c.hotkey_postpone)
            self.hk_break_now.set_value(c.hotkey_break_now)
            for check, edit, on in ((self.hk_skip_on, self.hk_skip, c.hotkey_skip_enabled),
                                    (self.hk_postpone_on, self.hk_postpone, c.hotkey_postpone_enabled),
                                    (self.hk_break_now_on, self.hk_break_now, c.hotkey_break_now_enabled),
                                    (self.hk_pause_on, self.hk_pause, c.hotkey_pause_enabled)):
                check.setChecked(on)
                edit.setEnabled(on)
            self.pause_minutes.setValue(c.pause_hotkey_minutes)
            idx = self.hud_screen.findData(c.hud_screen)
            if idx < 0:
                self.hud_screen.addItem(tr("scr.missing", name=c.hud_screen), c.hud_screen)
                idx = self.hud_screen.count() - 1
            self.hud_screen.setCurrentIndex(idx)
            self._set_combo(self.effect_screens, c.effect_screens)
        finally:
            self._loading = False
        self._update_visibility()

    def _go_to(self, page: int, widget: QWidget) -> None:
        self._nav.setCurrentRow(page)
        widget.setFocus()

    # ----------------------------------------------------------------- accept
    def accept(self) -> None:
        durations = {}
        for name, label_key, combo in (("work", "val.label.work", self.work),
                                       ("brk", "val.label.break", self.brk),
                                       ("idle", "val.label.idle", self.idle)):
            v = combo.minutes()
            if v is None:
                self._go_to(0, combo)
                QMessageBox.warning(
                    self, tr("val.invalid_value"),
                    tr("val.range", label=tr(label_key), range=combo.range_text()),
                )
                return
            durations[name] = v

        audio_only = not self.visuals_toggle.isChecked()
        if not audio_only:
            if self.effect_rotate.isChecked() and not self._picked(self._effect_boxes):
                self._go_to(2, self._effect_card)
                QMessageBox.warning(self, tr("val.invalid_value"), tr("val.rot_effects"))
                return
        if self._colors_card.isVisible() and self.color_rotate.isChecked() and not self._picked(self._color_boxes):
            self._go_to(2, self._colors_card)
            QMessageBox.warning(self, tr("val.invalid_value"), tr("val.rot_colors"))
            return
        hud_shown = not audio_only or self.hud_audio.isChecked()
        if (hud_shown and (self.show_counter.isChecked() or self.show_bar.isChecked())
                and self.corner_rotate.isChecked() and not self._picked(self._corner_boxes)):
            self._go_to(1, self._counter)
            QMessageBox.warning(self, tr("val.invalid_value"), tr("val.corners_empty"))
            return

        if self.sound_toggle.isChecked():
            for ns in (self._snd_start, self._snd_end):
                picks = self._sound_picks(ns)
                if not picks:
                    self._go_to(3, ns.card)
                    QMessageBox.warning(self, tr("val.invalid_value"), tr("val.rot_sounds"))
                    return
                if "custom" in picks and not re.search(r"\.wav$", ns.custom_edit.text().strip(), re.IGNORECASE):
                    self._go_to(3, ns.custom_edit)
                    QMessageBox.warning(self, tr("val.custom_title"), tr("val.custom_msg"))
                    return

        prev = self._result
        combos: dict[str, str] = {}
        enabled: list[tuple[int, int]] = []
        for name, check, edit, old in (
            ("skip", self.hk_skip_on, self.hk_skip, prev.hotkey_skip),
            ("pause", self.hk_pause_on, self.hk_pause, prev.hotkey_pause),
            ("postpone", self.hk_postpone_on, self.hk_postpone, prev.hotkey_postpone),
            ("break_now", self.hk_break_now_on, self.hk_break_now, prev.hotkey_break_now),
        ):
            if check.isChecked():
                try:
                    parsed = parse_hotkey(edit.value())
                except HotkeyError as exc:
                    self._go_to(4, edit)
                    QMessageBox.warning(self, tr("val.hk_title"), tr("val.hk_required", err=str(exc)))
                    return
                enabled.append(parsed)
                combos[name] = format_hotkey(*parsed)
            else:
                combos[name] = normalize_hotkey(edit.value()) or old
        if len(set(enabled)) < len(enabled):
            self._go_to(4, self.hk_skip)
            QMessageBox.warning(self, tr("val.hk_title"), tr("val.hk_differ"))
            return

        days = "".join(str(i) for i, cb in enumerate(self._day_boxes, start=1) if cb.isChecked())
        if self.quiet.isChecked() and not days:
            self._go_to(0, self._day_boxes[0])
            QMessageBox.warning(self, tr("val.invalid_value"), tr("val.no_days"))
            return

        c_start_path = self.custom_start_path.text().strip()
        c_end_path = self.custom_end_path.text().strip()
        self._result = replace(
            prev,
            **self._choice_fields(prev),
            language=self.language.currentData(),
            work_minutes=durations["work"],
            break_minutes=durations["brk"],
            idle_reset_minutes=durations["idle"],
            postpone_minutes=self.postpone_minutes.value(),
            warning_seconds=int(self.warning.currentData()),
            warning_opacity=self.warning_opacity.fraction(),
            warning_depth=self.warning_depth.int_value(),
            shake_to_postpone=self.shake_postpone.isChecked(),
            quiet_hours_enabled=self.quiet.isChecked(),
            work_start=self.work_start.time().toString("HH:mm"),
            work_end=self.work_end.time().toString("HH:mm"),
            work_days=days or "12345",
            media_keeps_timer=self.media_keep.isChecked(),
            call_keeps_timer=self.call_keep.isChecked(),
            micro_enabled=self.micro_on.isChecked(),
            micro_every_minutes=self.micro_every.value(),
            micro_seconds=self.micro_secs.value(),
            micro_style=self.micro_style.currentData(),
            micro_color=self.micro_color.color_name(),
            call_mutes_sound=self.call_mute.isChecked(),
            media_require_wake_lock=self.media_strict.isChecked(),
            overlay_opacity=self.overlay_opacity.fraction(),
            edge_depth=self.edge_depth.int_value(),
            bar_opacity=self.bar_opacity.fraction(),
            top_bar_height=self.bar_height.value(),
            dim_color=self.dim_color.color_name(),
            dim_opacity=self.dim_opacity.fraction(),
            fade_ms=self.fade.value(),
            blink_count=self.blink_count.value(),
            show_top_bar=self.show_bar.isChecked(),
            show_countdown=self.show_counter.isChecked(),
            show_since_break=self.show_since_break.isChecked(),
            hud_in_audio_only=self.hud_audio.isChecked(),
            countdown_clickable=self.countdown_clickable.isChecked(),
            sound_enabled=self.sound_toggle.isChecked(),
            custom_sound_path=c_start_path,
            custom_sound_end_path=c_end_path,
            sound_volume=self.volume.int_value(),
            exclude_from_capture=self.exclude_capture.isChecked(),
            check_updates=self.check_updates.isChecked(),
            hotkey_skip=combos["skip"],
            hotkey_pause=combos["pause"],
            hotkey_postpone=combos["postpone"],
            hotkey_skip_enabled=self.hk_skip_on.isChecked(),
            hotkey_pause_enabled=self.hk_pause_on.isChecked(),
            hotkey_postpone_enabled=self.hk_postpone_on.isChecked(),
            hotkey_break_now=combos["break_now"],
            hotkey_break_now_enabled=self.hk_break_now_on.isChecked(),
            pause_hotkey_minutes=self.pause_minutes.value(),
            hud_screen=self.hud_screen.currentData(),
            effect_screens=self.effect_screens.currentData(),
        ).validated()
        super().accept()

    def set_effect_toggles(self, visuals: bool, rotate: bool) -> None:
        """Keep the open dialog in sync when effects are switched from the tray."""
        self.visuals_toggle.setChecked(visuals)
        self.effect_rotate.setChecked(rotate)

    def set_sound_enabled(self, on: bool) -> None:
        """Keep the open dialog in sync when sound is toggled from the tray."""
        if self.sound_toggle.isChecked() != on:
            self.sound_toggle.setChecked(on)

    def _trigger_update_check(self) -> None:
        if self._on_check_updates is None:
            return
        self._upd_check_btn.setEnabled(False)
        self._upd_status.setText(tr("upd.checking"))
        self._on_check_updates()

    def set_update_available(self, version: str) -> None:
        self._upd_check_btn.setEnabled(self._on_check_updates is not None)
        self._upd_install_btn.setText(tr("upd.btn", ver=version))
        self._upd_install_btn.setEnabled(True)
        self._upd_install_btn.setVisible(True)
        self._upd_status.setText(tr("upd.available", ver=version))

    def set_update_check_result(self, status: str) -> None:
        self._upd_check_btn.setEnabled(self._on_check_updates is not None)
        if status == "up_to_date":
            self._upd_status.setText(tr("upd.up_to_date", ver=__version__))
        elif status == "no_releases":
            self._upd_status.setText(tr("upd.no_releases"))
        elif status == "error":
            self._upd_status.setText(tr("upd.error"))

    def set_update_progress(self, pct: int) -> None:
        self._upd_install_btn.setEnabled(False)
        self._upd_install_btn.setVisible(True)
        self._upd_status.setText(tr("upd.downloading", pct=pct))

    def set_update_failed(self, err: str) -> None:
        self._upd_install_btn.setEnabled(True)
        self._upd_status.setText(tr("upd.failed", err=err))

    def _on_factory_reset(self) -> None:
        reply = QMessageBox.question(
            self,
            tr("settings.reset_title"),
            tr("settings.reset_msg"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._factory_reset = True
            self.reject()

    def result_config(self) -> Config:
        return self._result

    def autostart_requested(self) -> bool:
        return self.autostart.isChecked()

    def factory_reset_requested(self) -> bool:
        return self._factory_reset
