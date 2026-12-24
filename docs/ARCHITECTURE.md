# Architecture & Developer Notes

Internal reference for Softglow Break. For end-user documentation and quick-start
commands, see [README.md](../README.md).

## Startup & safety design

`main.py` enforces a strict startup order:

1. **Retired helper switches** from 0.9.0 (`--watchdog`, `--reset-colors`) exit
   immediately, so an older installer or uninstaller that still calls them never
   starts a second copy of the app.
2. **Per-Monitor DPI Awareness v2** is enabled before `QApplication` exists.
3. **`app.controller.run_app()`** initializes logging, acquires the single-instance
   mutex, applies the dark Fusion theme and starts `SoftglowBreakApp`.

`app/__init__.py`, `config.py`, `keys.py`, `i18n.py`, `paths.py` and `win32.py`
must stay free of Qt imports.

Every visual is drawn by the app's own click-through overlay windows; nothing
changes system-wide display settings, so there is no state to restore after a
crash. (The Grayscale mode, which used the Windows Magnification API together with
a crash-recovery watchdog, was removed in 0.9.1.)

### Config format

`config.json` carries `config_version` (currently 3). `app.config._migrate()` upgrades
step by step (`if version == N:`); version 2 → 3 turned the "ticked" pools into skip
lists. Files older than version 2 are not migrated: they are renamed to
`config.json.old` and the app starts with factory defaults (only the language is kept).

A migration step is needed only when a field is renamed or changes its meaning.
Adding or removing an effect, color or sound needs none: the config stores what the
user switched **off** (`*_skip`), so new items join the rotation automatically and
unknown ids are dropped by `Config.validated()`. New fields simply get their defaults.

## Module map

| Path | Responsibility |
|---|---|
| `main.py` | Entry point, helper dispatch, DPI v2 setup |
| `app/__init__.py` | Version single source of truth (`__version__`) |
| `app/controller.py` | `SoftglowBreakApp` coordinator, lifecycle, logging, mutex, signal handling |
| `app/timer_engine.py` | Work / break state machine, skip, postpone, pause, since-break tracking |
| `app/activity.py` | Input polling (mouse, keyboard, XInput), call detection (Core Audio + `CapabilityAccessManager`), fullscreen video detection |
| `app/overlays.py` | Click-through layered overlays: 4-strip edge glow animations (incl. frost/roots growth and fire), warm dim, break finale, progress bar, hover-expandable control panel, warning brackets, postpone toast |
| `app/glow.py` | Dithered gradient strip renderer and cache (prevents color banding) |
| `app/effects.py` | Connects breaks, warnings, rotation pools, visuals, and sounds |
| `app/audio.py` | Synthesized sounds (calm presets + chimes) and normalized WAV playback via Windows `PlaySound` |
| `app/shake.py` | Hook-free, mixed-DPI-safe mouse-shake gesture detector |
| `app/tray.py`, `app/icons.py` | Semantic tray icon, left-click flyout dashboard, context menu, vector icons |
| `app/first_run_dialog.py` | Frameless onboarding wizard with live language switching |
| `app/settings_dialog.py`, `app/theme.py` | 5-page settings UI (Breaks, Indicators, Effects, Sound, General), Aurora dark theme, custom switches, foldable effect groups |
| `app/config.py` | Dataclass model, validation, version check, `effect_choices()` / `color_choices()` / `corner_choices()` / `sound_list()` helpers |
| `app/updater.py` | Daily GitHub Releases checker, fail-closed SHA-256 verification, silent installer launch |
| `app/hotkeys.py`, `app/keys.py` | Layout-independent global hotkeys |
| `app/i18n.py` | English and Ukrainian translations |
| `app/autostart.py`, `app/win32.py`, `app/paths.py` | Windows integration, paths (`APP_DIR`, `ASSETS_DIR`, `CONFIG_DIR`, `DATA_DIR`) |
| `tools/make_icon.py` | Generates multi-size `assets/app.ico` and `assets/logo.png` |
| `tools/version_info.py` | Writes `assets/version_info.txt` from `app/__init__.py` |
| `tools/slim_dist.py` | Removes unused Qt DLLs/plugins/translations from `dist/SoftglowBreak/` |
| `build.bat`, `installer.iss` | Isolated `.venv-build` build pipeline, PyInstaller bundling, Inno Setup 6 script |

## Effects & rotation model

All effect ids live in `app.config.EFFECT_GROUPS` (calm, break timers, movement
along the edges, rhythm, atmosphere, artistic, full screen). Every id is an Edge
Glow style except `warm_dim`; `effect_mode()` maps an id to its overlay mode. The
groups only order the Settings list and the dropdowns. `EFFECT_INTENSITY` marks each
effect soft / medium / strong; it is not used yet (reserved for a future
escalation after skipped breaks).

Every choice uses the same three fields: `*_rotate`, `*_fixed`, `*_skip`
(effects, colors, panel corners; sounds have one switch and separate start/end
fixed items and skip lists). Rotation off = the fixed item; on = every item except
the skipped ones. The skip list is kept while rotation is off.
`visuals_enabled = false` is Audio Only. One `rotation_period` (Settings → General →
Rotation) applies to every rotation.
`effect_choices()`, `color_choices()`, `corner_choices()` and `sound_list()`
return what the next break may use.

`EffectController` picks from those lists using `rotation_period`: `break` and
`session` avoid repeating the previous pick; `day` and `week` use a deterministic
shuffled cycle per period number (`_pick_seeded`), so every item is used once per
cycle and two consecutive days/weeks never get the same item. A tray test picks a
random item from the same lists without touching the rotation history.

All edge animations are computed in full-monitor coordinates, so the four strip
windows match at the corners. Frost and roots are generated once per break
(`art_segments`) and drawn incrementally into a cached image per strip; fire is
drawn from fixed flame/ember specs every frame.

**Finale.** A break that runs to its end (the end chime plays) calls
`OverlayManager.hide(finale=True)`: for `FINALE_S` (1.8 s) each effect ends in its own
way, then fades out (`finale_envelope`). Moving effects (runner, spinner, eye path,
wave, ripples, aurora, speed lines) speed up in their own direction
(`FINALE_TIME_WARP`) and merge into a fully lit frame; the perimeter timer refills
clockwise; the hourglass sends a shine to the top; corners grow along the edges until
they meet; the pendulum settles in the middle; sunset turns into sunrise; warm-up cools
down; heartbeat gives one last beat; breathing takes one deep breath; blink & stay
blinks twice; the vignette lifts into a soft light; sparkles all shine at once; frost
melts; roots blossom; fire flares up and settles; Warm Dim lifts with a warm
"sunrise". The panel shows a check mark instead of the time and ignores clicks.
Skipping, postponing and turning effects off use the plain fade-out. With Windows
animations disabled there is no finale.

Roots form a woven frame: several long roots run along each edge, wandering in and
out of the glow band so they cross each other, with short twigs towards the centre.
Fire follows the "Glow brightness" slider, stays low at the bottom (taskbar) and
climbs the sides.

Settings previews (▶) pass the dialog's unsaved values as a draft config; the
overlays read it only while the preview is on screen.

## Packaging, sounds & releases

- **Bundled UI assets:** `build.bat` passes `--add-data assets\app.ico;assets` and
  `--add-data assets\logo.png;assets` so PyInstaller places them in
  `_internal\assets\` (resolved via `app.paths.ASSETS_DIR`).
- **Extra sounds:** only `sounds/*.wav` directly inside `sounds/` are compiled
  into the installer (as an optional checkbox). Keep personal/unreleased WAV files
  in `sounds/local/` (git-ignored and skipped by `build.bat`) or in
  `%APPDATA%\SoftglowBreak\sounds\`.
- **Auto-updater contract:** `app/updater.py` queries
  `https://api.github.com/repos/Nyaxim/softglow-break/releases/latest`, matches an
  `.exe` asset whose name contains `setup`, verifies SHA-256 (from GitHub's asset
  `digest` field or a `checksums.txt` / `sha256sums.txt` / `sha256.txt` asset),
  and launches the installer with
  `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /AUTORESTART`.
  `installer.iss` checks `/AUTORESTART` to relaunch the app after upgrading.
  Verification is fail-closed: without a published checksum, or when the
  downloaded file does not match it, nothing is installed and the user is told to
  download the release manually. `build.bat` writes `installer\sha256sums.txt`.
- **Migrating from legacy Break Reminder builds:** copy `config.json` and
  `sounds\` from `%APPDATA%\BreakReminder\` to `%APPDATA%\SoftglowBreak\`.

## Detailed technical limitations

- Some borderless fullscreen games show overlays without refreshing every frame,
  so animations can look paused while the control panel and its buttons remain usable.
- Active overlays may add roughly one frame of latency in borderless games;
  Audio Only (without HUD) adds no overlay cost.
- A maximized windowed game with a title bar cannot be distinguished from a normal
  maximized app, so the control panel opens on hover at desktop speed.
- Windows 11 Media Player in fullscreen renders above all overlays (sound still
  plays). `mpv` and browsers behave normally.
- Some games (e.g. DOOM: The Dark Ages, Devil May Cry 5) suppress global hotkeys
  while focused.
- Call muting identifies meeting apps by process name; any browser capturing the
  microphone is treated as a meeting (e.g. Google Meet).
- Idle memory footprint is roughly 15 MB (higher during active effects or when
  Settings is open).
