# Architecture & Developer Notes

Internal reference for Softglow Break. For end-user documentation and quick-start
commands, see [README.md](../README.md).

## Startup & safety design

`main.py` enforces a strict startup order:

1. **Qt-free helper modes** (`--watchdog`, `--reset-colors`) execute before Qt is
   imported or any mutex is acquired.
2. **Per-Monitor DPI Awareness v2** is enabled before `QApplication` exists.
3. **`app.controller.run_app()`** initializes logging, acquires the single-instance
   mutex, applies the dark Fusion theme, recovers from any stale grayscale state,
   spawns the watchdog process, and starts `SoftglowBreakApp`.

Because of step 1, `app/__init__.py`, `config.py`, `keys.py`, `i18n.py`,
`magnification.py`, `paths.py`, `cli.py`, `watchdog.py`, and `win32.py` must stay
free of Qt imports.

### Grayscale crash safety

- Before applying a non-identity matrix via `MagSetFullscreenColorEffect`, a flag
  file is written to `%LOCALAPPDATA%\SoftglowBreak\grayscale_active.flag`.
- On shutdown or normal exit, identity is re-applied several times asynchronously
  before calling `MagUninitialize()`, and the flag is removed only after success.
- A separate `--watchdog` process monitors the main PID and resets screen colors if
  the app terminates unexpectedly while the flag exists.

## Module map

| Path | Responsibility |
|---|---|
| `main.py` | Entry point, helper dispatch, DPI v2 setup |
| `app/__init__.py` | Version single source of truth (`__version__`) |
| `app/controller.py` | `SoftglowBreakApp` coordinator, lifecycle, logging, mutex, signal handling |
| `app/timer_engine.py` | Work / break state machine, skip, postpone, pause, since-break tracking |
| `app/activity.py` | Input polling (mouse, keyboard, XInput), call detection (Core Audio + `CapabilityAccessManager`), fullscreen video detection |
| `app/overlays.py` | Click-through layered overlays: 4-strip edge glow animations, warm dim, progress bar, hover-expandable countdown, warning brackets, postpone toast |
| `app/glow.py` | Dithered gradient strip renderer and cache (prevents color banding) |
| `app/grayscale.py`, `app/magnification.py` | Windows Magnification API wrapper and fade/pulse/recovery controller |
| `app/effects.py` | Connects breaks, warnings, rotation pools, visuals, and sounds |
| `app/audio.py` | Synthesized chimes and normalized WAV playback via Windows `PlaySound` |
| `app/shake.py` | Hook-free, mixed-DPI-safe mouse-shake gesture detector |
| `app/tray.py`, `app/icons.py` | Semantic tray icon, left-click flyout dashboard, context menu, vector icons |
| `app/first_run_dialog.py` | Frameless onboarding wizard with live language switching |
| `app/settings_dialog.py`, `app/theme.py` | 4-tab settings UI, Aurora dark theme, custom switches and checkboxes |
| `app/config.py` | Dataclass model, validation, migrations, `active_effect_tokens()` flat pool helper |
| `app/updater.py` | Daily GitHub Releases checker, HTTPS/SHA-256 verification, silent installer launch |
| `app/hotkeys.py`, `app/keys.py` | Layout-independent global hotkeys |
| `app/i18n.py` | English and Ukrainian translations |
| `app/autostart.py`, `app/watchdog.py`, `app/cli.py`, `app/win32.py`, `app/paths.py` | Windows integration, paths (`APP_DIR`, `ASSETS_DIR`, `CONFIG_DIR`, `DATA_DIR`) |
| `tools/make_icon.py` | Generates multi-size `assets/app.ico` and `assets/logo.png` |
| `tools/version_info.py` | Writes `assets/version_info.txt` from `app/__init__.py` |
| `tools/slim_dist.py` | Removes unused Qt DLLs/plugins/translations from `dist/SoftglowBreak/` |
| `build.bat`, `installer.iss` | Isolated `.venv-build` build pipeline, PyInstaller bundling, Inno Setup 6 script |

## Rotation model

Break effects use a single flat equal-weight pool built by
`app.config.active_effect_tokens()`:

- If `edge_glow` is enabled, each ticked Edge Glow style becomes its own token
  (`edge_glow:<style>`).
- If `warm_dim` or `grayscale` is enabled, each adds one token (`warm_dim`,
  `grayscale`).
- `EffectController` picks from this flat list using the configured cadence
  (`break`, `session`, `day`, or `week`), avoiding back-to-back repeats.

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
- **Migrating from legacy Break Reminder builds:** copy `config.json` and
  `sounds\` from `%APPDATA%\BreakReminder\` to `%APPDATA%\SoftglowBreak\`.

## Detailed technical limitations

- Some borderless fullscreen games show overlays without refreshing every frame,
  so animations can look paused while the countdown and buttons remain usable.
- Active overlays may add roughly one frame of latency in borderless games;
  Audio Only (without HUD) adds no overlay cost.
- A maximized windowed game with a title bar cannot be distinguished from a normal
  maximized app, so countdown hover opens at desktop speed.
- Windows 11 Media Player in fullscreen renders above all overlays (sound still
  plays). `mpv` and browsers behave normally.
- Some games (e.g. DOOM: The Dark Ages, Devil May Cry 5) suppress global hotkeys
  while focused.
- Call muting identifies meeting apps by process name; any browser capturing the
  microphone is treated as a meeting (e.g. Google Meet).
- Idle memory footprint is roughly 15 MB (higher during active effects or when
  Settings is open).
