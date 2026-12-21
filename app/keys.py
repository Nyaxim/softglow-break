"""Layout-independent hotkey model (Qt-free).

Hotkeys are stored and registered by *virtual-key code*, never by the character
the current keyboard layout produces. On Cyrillic layouts (UA/RU) the physical
"Q" key still sends VK_Q, so "Ctrl+Shift+Q" works regardless of the active language
and is always displayed in Latin.
"""
from __future__ import annotations

from typing import Optional

from .i18n import tr

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MOD_ORDER = ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win"))
_MOD_ALIASES = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN, "meta": MOD_WIN,
}

# VK code → canonical Latin display name. Punctuation keys are intentionally
# absent: their VK/position differs between layouts.
VK_NAMES: dict[int, str] = {}
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    VK_NAMES[ord(_c)] = _c
for _i in range(1, 25):
    VK_NAMES[0x6F + _i] = f"F{_i}"
for _i in range(10):
    VK_NAMES[0x60 + _i] = f"Num{_i}"
VK_NAMES.update({
    0x20: "Space", 0x09: "Tab", 0x0D: "Enter", 0x08: "Backspace", 0x1B: "Esc",
    0x13: "Pause", 0x91: "ScrollLock", 0x2C: "PrintScreen",
    0x2D: "Insert", 0x2E: "Delete", 0x24: "Home", 0x23: "End",
    0x21: "PgUp", 0x22: "PgDown",
    0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
})

_NAME_TO_VK = {name.lower(): vk for vk, name in VK_NAMES.items()}
_NAME_TO_VK.update({
    "escape": 0x1B, "return": 0x0D, "del": 0x2E, "ins": 0x2D,
    "pageup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "print": 0x2C,
})

# Keys that are modifiers/locks by themselves (ignored while recording).
MODIFIER_VKS = {0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C, 0x14, 0x90}
VK_BACKSPACE, VK_DELETE, VK_ESCAPE = 0x08, 0x2E, 0x1B


class HotkeyError(ValueError):
    pass


def _is_fkey(vk: int) -> bool:
    return 0x70 <= vk <= 0x87


def validate(mods: int, vk: int) -> None:
    if vk not in VK_NAMES:
        raise HotkeyError(tr("hk.err.unsupported"))
    if mods in (0, MOD_SHIFT) and not _is_fkey(vk):
        raise HotkeyError(tr("hk.err.needs_modifier"))


def format_hotkey(mods: int, vk: int) -> str:
    parts = [name for bit, name in _MOD_ORDER if mods & bit]
    parts.append(VK_NAMES.get(vk, f"VK{vk:02X}"))
    return "+".join(parts)


def parse_hotkey(text: str) -> tuple[int, int]:
    """'Ctrl+Alt+Q' → (modifier bits, virtual-key). Raises HotkeyError."""
    chord = (text or "").split(",")[0].strip()
    if not chord:
        raise HotkeyError(tr("hk.err.empty"))
    *mod_parts, key = [p.strip() for p in chord.split("+")]
    mods = 0
    for m in mod_parts:
        bit = _MOD_ALIASES.get(m.lower())
        if bit is None:
            raise HotkeyError(tr("hk.err.modifier", m=m))
        mods |= bit
    if not key.isascii():
        raise HotkeyError(tr("hk.err.nonlatin", key=key))
    vk = _NAME_TO_VK.get(key.lower())
    if vk is None:
        raise HotkeyError(tr("hk.err.unsupported"))
    validate(mods, vk)
    return mods, vk


def normalize_hotkey(text: str) -> Optional[str]:
    try:
        return format_hotkey(*parse_hotkey(text))
    except HotkeyError:
        return None
