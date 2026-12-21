"""Module C (audio) — selectable chimes, played with the Windows PlaySound API.

QtMultimedia is deliberately NOT used: it ships an FFmpeg backend (tens of MB on disk)
and loads it into memory just to play a one-second chime.

Volume: PlaySound has no volume control, so the volume is baked into the file. Every
(sound, start/end, volume step of 5%) combination is rendered once into the cache
folder and reused. 100% is the loudest CLEAN level: built-in sounds peak at -1 dBFS
and custom files are normalized to the same peak. There is no boost above that: a
digital file cannot exceed full scale, so "louder than 100%" can only be made by
clipping or squashing the waveform, which is what crackled in 1.11.

Bundled sounds: every uncompressed WAV in the `sounds` folder of the project becomes a
choice. "name.wav" is used for both start and end; "name_start.wav" + "name_end.wav"
form one sound with different start and end cues. Built-in sounds are synthesized; a custom WAV is scaled sample by
sample (8/16/24/32-bit PCM). All work happens on a background thread, so neither the
first chime nor a preview ever blocks the UI.
"""
from __future__ import annotations

import array
import hashlib
import logging
import math
import os
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal

from .i18n import tr
from .paths import SOUNDS_DIR, USER_SOUNDS_DIR

try:
    import winsound
except ImportError:  # non-Windows (tests); playback becomes a no-op
    winsound = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

SAMPLE_RATE = 44100
SYNTH_VERSION = 3          # bump to regenerate cached files after changing presets
VOLUME_STEP = 5            # cache granularity in percent
MAX_VOLUME = 100           # %
PEAK = 0.89                # -1 dBFS: as loud as possible without clipping
FILE_PREFIX = "file:"      # sound_id of a bundled sound: "file:<name>"
BUILTIN_IDS = ("chime", "soft_bell", "marimba", "kalimba", "glass")
MAX_CUSTOM_BYTES = 8 * 1024 * 1024   # custom sounds are short cues, not music

C5, E5, G5, A4, B5, C6 = 523.25, 659.25, 783.99, 440.0, 987.77, 1046.50


@dataclass(frozen=True)
class Preset:
    # (frequency ratio, amplitude, exponential decay tau in seconds)
    partials: tuple[tuple[float, float, float], ...]
    start: tuple[tuple[float, float], ...]   # (frequency, onset seconds)
    end: tuple[tuple[float, float], ...]
    duration: float
    attack: float


PRESETS: dict[str, Preset] = {
    # Bell with a rising (start) / falling (end) fifth — the v1 sound.
    "chime": Preset(((1.0, 1.0, 0.55), (2.0, 0.28, 0.35), (2.76, 0.12, 0.22)),
                    ((E5, 0.0), (B5, 0.16)), ((B5, 0.0), (E5, 0.16)), 1.6, 0.012),
    # Lower, longer and rounder.
    "soft_bell": Preset(((1.0, 1.0, 1.1), (2.0, 0.18, 0.6), (3.0, 0.06, 0.35)),
                        ((A4, 0.0), (E5, 0.22)), ((E5, 0.0), (A4, 0.22)), 2.4, 0.02),
    # Short wooden mallet (inharmonic overtones ~4× and ~9×).
    "marimba": Preset(((1.0, 1.0, 0.25), (3.93, 0.25, 0.06), (9.2, 0.06, 0.02)),
                      ((C5, 0.0), (G5, 0.13)), ((G5, 0.0), (C5, 0.13)), 1.0, 0.003),
    # Plucked tines, three-note arpeggio.
    "kalimba": Preset(((1.0, 1.0, 0.45), (5.4, 0.12, 0.05), (2.0, 0.08, 0.2)),
                      ((C5, 0.0), (E5, 0.11), (G5, 0.22)), ((G5, 0.0), (E5, 0.11), (C5, 0.22)), 1.4, 0.004),
    # Single high tone with a slow shimmer (two slightly detuned partials).
    "glass": Preset(((1.0, 1.0, 1.2), (1.004, 0.7, 1.2), (2.0, 0.1, 0.4)),
                    ((C6, 0.0),), ((G5, 0.0),), 2.6, 0.03),
}


def volume_gain(volume_pct: int) -> float:
    """Perceptual curve: 100% = 1.0, 60% ≈ -9 dB, 40% ≈ -16 dB."""
    return (max(0, min(MAX_VOLUME, volume_pct)) / 100.0) ** 2


# --------------------------------------------------------------------------- #
# Bundled sounds
# --------------------------------------------------------------------------- #
_warned_unpaired: set[str] = set()


def bundled_sounds() -> dict[str, tuple[Path, Path]]:
    """name → (start file, end file) for every WAV in the app's sounds folder and in
    the user's sounds folder (%APPDATA%\\SoftglowBreak\\sounds; wins on equal names)."""
    out: dict[str, tuple[Path, Path]] = {}
    files: dict[str, Path] = {}
    for folder in (SOUNDS_DIR, USER_SOUNDS_DIR):
        if folder.is_dir():
            files.update({p.stem: p for p in sorted(folder.glob("*.wav")) if p.is_file()})
    if not files:
        return out
    used = set()
    for stem, p in files.items():
        if stem.endswith("_start") and stem[:-6] + "_end" in files:
            name = stem[:-6]
            out[name] = (p, files[name + "_end"])
            used.update({stem, name + "_end"})
    for stem, p in files.items():
        if stem in used:
            continue
        if stem.endswith(("_start", "_end")):
            if stem not in _warned_unpaired:
                _warned_unpaired.add(stem)
                log.warning("Ignoring unpaired bundled sound (needs both _start and _end): %s", p.name)
            continue
        out[stem] = (p, p)
    return out


def sound_choices() -> list[tuple[str, str]]:
    """(sound_id, label) for the settings lists (start and end): built-ins, bundled
    files, custom. A bundled start/end pair is one entry; the start list plays its
    _start file and the end list its _end file."""
    choices = [(sid, tr(f"sound.{sid}")) for sid in BUILTIN_IDS]
    for name in bundled_sounds():
        choices.append((FILE_PREFIX + name, name.replace("_", " ").replace("-", " ").capitalize()))
    choices.append(("custom", tr("sound.custom")))
    return choices


def quantize_volume(volume_pct: int) -> int:
    return max(VOLUME_STEP, int(round(volume_pct / VOLUME_STEP)) * VOLUME_STEP)


def synthesize(preset: Preset, kind: str, gain: float) -> bytes:
    n = int(SAMPLE_RATE * preset.duration)
    buf = [0.0] * n
    two_pi = 2.0 * math.pi
    for freq, onset in (preset.start if kind == "start" else preset.end):
        first = int(onset * SAMPLE_RATE)
        for i in range(first, n):
            t = (i - first) / SAMPLE_RATE
            env = min(1.0, t / preset.attack)  # soft attack, no click
            s = 0.0
            for ratio, amp, tau in preset.partials:
                s += amp * math.exp(-t / tau) * math.sin(two_pi * freq * ratio * t)
            buf[i] += s * env
    fade_n = int(0.05 * SAMPLE_RATE)  # 50 ms tail fade
    for k in range(fade_n):
        buf[n - 1 - k] *= k / fade_n
    peak = max(abs(v) for v in buf) or 1.0
    scale = PEAK * gain * 32767.0 / peak      # never exceeds -1 dBFS → no clipping
    return array.array("h", (int(v * scale) for v in buf)).tobytes()


def pcm_peak(frames: bytes, sampwidth: int) -> float:
    """Peak level 0..1 of little-endian PCM (8-bit unsigned, 16/24/32-bit signed)."""
    if sampwidth == 1:
        return max((abs(b - 128) for b in frames), default=0) / 128.0
    if sampwidth in (2, 4):
        a = array.array("h" if sampwidth == 2 else "i")
        a.frombytes(frames[: len(frames) - len(frames) % sampwidth])
        return max((abs(v) for v in a), default=0) / float(1 << (8 * sampwidth - 1))
    if sampwidth == 3:
        peak = 0
        for i in range(0, len(frames) - len(frames) % 3, 3):
            peak = max(peak, abs(int.from_bytes(frames[i:i + 3], "little", signed=True)))
        return peak / 8388608.0
    raise ValueError(f"unsupported sample width {sampwidth}")


def scale_pcm(frames: bytes, sampwidth: int, gain: float) -> bytes:
    """Scale little-endian PCM samples by `gain` (8-bit unsigned, 16/24/32-bit signed).
    Callers keep gain × peak ≤ PEAK, so nothing is ever clipped."""

    def scaled(v: int, full: int) -> int:
        return max(-full, min(full - 1, int(v * gain)))

    if sampwidth == 1:
        return bytes(scaled(b - 128, 128) + 128 for b in frames)
    if sampwidth in (2, 4):
        code = "h" if sampwidth == 2 else "i"
        a = array.array(code)
        a.frombytes(frames[: len(frames) - len(frames) % sampwidth])
        full = 1 << (8 * sampwidth - 1)
        for i, v in enumerate(a):
            a[i] = scaled(v, full)
        return a.tobytes()
    if sampwidth == 3:
        out = bytearray(len(frames) - len(frames) % 3)
        for i in range(0, len(out), 3):
            v = int.from_bytes(frames[i:i + 3], "little", signed=True)
            out[i:i + 3] = scaled(v, 8388608).to_bytes(3, "little", signed=True)
        return bytes(out)
    raise ValueError(f"unsupported sample width {sampwidth}")


class ChimePlayer(QObject):
    error = pyqtSignal(str)   # emitted from a worker thread → queued to the UI thread

    def __init__(self, cache_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._dir = cache_dir
        self._lock = threading.Lock()      # one render at a time; cache files are shared
        self._reported: set[str] = set()

    # ----------------------------------------------------------------- public
    def play(self, kind: str, sound_id: str, custom_path: str, volume_pct: int) -> None:
        if volume_pct <= 0 or kind not in ("start", "end") or winsound is None:
            return
        threading.Thread(target=self._worker, args=(kind, sound_id, custom_path, volume_pct, True),
                         daemon=True).start()

    def prepare(self, start: tuple[str, str], end: tuple[str, str], volume_pct: int) -> None:
        """Render the files for the current settings in the background (no playback),
        so the first chime of a break starts instantly. start/end = (sound_id, path)."""
        if volume_pct <= 0:
            return
        for kind, (sid, path) in (("start", start), ("end", end)):
            threading.Thread(target=self._worker, args=(kind, sid, path, volume_pct, False),
                             daemon=True).start()

    # ---------------------------------------------------------------- private
    def _worker(self, kind: str, sound_id: str, custom_path: str, volume_pct: int, play: bool) -> None:
        try:
            with self._lock:
                path = self._resolve(kind, sound_id, custom_path, quantize_volume(volume_pct))
            if play and path is not None and winsound is not None:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC
                                   | winsound.SND_NODEFAULT)
        except Exception:  # never let audio break the app
            log.exception("Chime playback failed")

    def _resolve(self, kind: str, sound_id: str, custom_path: str, vol: int) -> Optional[Path]:
        self._dir.mkdir(parents=True, exist_ok=True)
        if sound_id == "custom":
            path = self._custom(custom_path, vol)
            if path is not None:
                return path
            sound_id = "chime"
        elif sound_id.startswith(FILE_PREFIX):
            pair = bundled_sounds().get(sound_id[len(FILE_PREFIX):])
            if pair is not None:
                path = self._custom(str(pair[0] if kind == "start" else pair[1]), vol)
                if path is not None:
                    return path
            sound_id = "chime"
        preset_id = sound_id if sound_id in PRESETS else "chime"
        path = self._dir / f"{preset_id}_{kind}_{vol}_v{SYNTH_VERSION}.wav"
        if not path.exists():
            self._write(path, 1, 2, SAMPLE_RATE, synthesize(PRESETS[preset_id], kind, volume_gain(vol)))
        return path

    def _custom(self, custom_path: str, vol: int) -> Optional[Path]:
        src = Path(custom_path) if custom_path else None
        if src is None or not src.is_file() or src.suffix.lower() != ".wav":
            self._report(tr("warn.custom_missing", path=custom_path or "—"))
            return None
        st = src.stat()
        if st.st_size > MAX_CUSTOM_BYTES:
            self._report(tr("warn.wav_format"))
            return None
        key = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:12]
        out = self._dir / f"custom_{key}_{vol}_n.wav"     # _n: normalized (v1.12+)
        if out.exists():
            return out
        try:
            with wave.open(str(src), "rb") as wf:   # raises for non-PCM (compressed) WAV
                params = wf.getparams()
                frames = wf.readframes(params.nframes)
            # Normalize: quiet recordings are lifted, loud ones lowered, to the same
            # clean peak as the built-in sounds; then the volume slider applies.
            peak = pcm_peak(frames, params.sampwidth)
            gain = volume_gain(vol) * (PEAK / peak if peak > 0 else 1.0)
            data = scale_pcm(frames, params.sampwidth, gain)
        except (wave.Error, EOFError, ValueError, OSError) as exc:
            log.warning("Custom sound %s not usable: %s", src, exc)
            self._report(tr("warn.wav_format"))
            return None
        self._write(out, params.nchannels, params.sampwidth, params.framerate, data)
        self._prune_custom_cache()
        return out

    def _prune_custom_cache(self, keep: int = 40) -> None:
        """Keep the custom WAV cache bounded by evicting the oldest entries."""
        try:
            files = sorted(
                self._dir.glob("custom_*_n.wav"),
                key=lambda p: p.stat().st_mtime_ns,
                reverse=True,
            )
            for old in files[keep:]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _write(path: Path, channels: int, sampwidth: int, rate: int, data: bytes) -> None:
        tmp = path.with_suffix(".tmp")
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(sampwidth)
            wf.setframerate(rate)
            wf.writeframes(data)
        os.replace(tmp, path)

    def _report(self, message: str) -> None:
        if message not in self._reported:  # don't spam the same warning every break
            self._reported.add(message)
            log.warning(message)
            self.error.emit(message)
