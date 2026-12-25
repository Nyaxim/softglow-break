# Changelog

All notable changes to Softglow Break are listed here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [0.9.2] - 2026-12-25

### Added
- **Eight new break effects** (32 total): **Prism**, **Zen circle (enso)**,
  **Gentle tide**, **Fireflies**, **Floating lanterns (bokeh)**, **Morning mist
  & rain**, **Candle** (burns down with soft vertical pillars and curling smoke
  at the end) and **Twin bouncing beams**.
- **Per-effect customization:** a compact borderless edit button (✎) opens a
  popup for effect options (`speed`, `direction`, `dwell_s` for Eye path, and
  theme accent color for Fire). Customized effects are highlighted in amber.
  Saved in `config.json` as `effect_options` (backwards-compatible).
- **Open logs folder** button in *Settings → General*.
- `build.bat` now supports **Inno Setup 7** (with fallback to Inno Setup 6).

### Changed
- **New defaults** for fresh installs (existing configs keep their values):
  default break length `5 min`, glow brightness `35%`, edge depth `15%`.
- **Visual & finale upgrades:**
  - **Roots:** split into separate halo and core layers to remove dark seam
    artifacts, made more translucent, and enriched with more side branches.
  - **Frost:** richer ice opacity and a stronger shattering-glass finale with
    flashing fractures along real frost crystals.
  - **Fire:** taller flare during the finale plus a subtle warm rim glow.
  - **Sparkles:** softer feathered halos and gradient-filled starlight points.
  - **Perimeter & Enso:** anchored tightly to the top-left corner with a soft
    rounded start and feathered moving front.
  - **Vignette:** finale now uses a matching dark-neutral tone instead of a
    random accent color.
  - **Eye path, Wave, Ripple, Speed lines, Steady:** calmer or custom finale
    choreographies instead of abrupt speed-ups.
  - **Multi-layer depth:** added subtle parallax layers to Aurora, Prism,
    Fireflies, Lanterns and Mist, vertical sky temperature depth to Sunset and
    Warm-up, comet-head glints on Runner and Twins, and a soft crest sheen on Tide.
- **Pre-break corner brackets** match the real tone of Fire, Candle and Vignette.
- **Effect list & groups:** Prism moved next to Aurora, Speed lines moved to
  Motion, Rhythm ordered soft → strong; select/fold toolbar buttons are now
  visually separated with icons.
- **Settings wording** clarified for active hours/days, hover buttons on the
  break panel, strict video check heuristic, idle reset, rotation schedule and
  custom sound loudness.

### Fixed
- **First-run dialog DPI bug:** dragging the frameless welcome window between
  monitors with different DPI scaling no longer causes it to grow continuously;
  replaced manual dragging with native `startSystemMove()` and physical-size
  refitting on `screenChanged`.
- **First-run dialog placement:** now opens centered on the screen with the
  mouse cursor.
- **First-run dialog wheel guard:** mouse-wheel scrolling no longer changes
  closed combo boxes or spin boxes.
- **Config persistence:** `_coerce` now properly preserves `dict` fields
  (`effect_options`) across restarts.

## [0.9.1] - 2026-12-24

### Important
- **Settings are reset once.** The settings format changed (`config_version` 3).
  A `config.json` from an older version is renamed to `config.json.old` and the
  app starts with factory defaults; only the interface language is kept.
- **Safer updates.** The in-app updater now installs a release only after the
  installer's SHA-256 matches the checksum published with the release. Without
  a published checksum, or on a mismatch, nothing is installed and you are asked
  to download the release manually.

### Added
- New artistic effects: **Frost**, **Roots** (a woven frame of roots along the
  screen edges) and **Fire** (flames along the bottom edge, climbing the sides,
  with rising embers).
- **Break finale:** when a break runs to its end, every effect ends in its own
  way (moving effects speed up in their own direction, frost melts, roots
  blossom, fire flares up and settles, Warm Dim lifts like a sunrise) and the
  time on the break panel turns into a check mark. Skipped breaks simply fade out.
- **Five calm sounds:** singing bowl, warm chord, wind chimes, harp and ocean
  wave, next to the five short chimes.
- An **Alternate** switch for effects, accent colors, the panel corner and
  sounds: off = one item chosen from a dropdown, on = the ticked items alternate.
- Tray menu: **Visual effects** and **Alternate effects** toggles.
- `build.bat` writes `installer\sha256sums.txt` for the release page.

### Changed
- Settings reorganized into five pages: Breaks, Indicators, Effects, Sound,
  General. Effect groups can be expanded and collapsed and show how many effects
  are ticked; the warning time now sits next to the warning's look; the
  rotation period moved to General and lists what currently alternates.
- "Countdown" is now the **break panel** (time left plus "+N min" / "Skip").
- New effects and sounds join an existing rotation automatically (rotation
  lists now store the items you switched off, not the ones you ticked).
- Defaults: the break panel appears on the screen with the mouse cursor; all
  built-in effects and sounds are in the rotation.
- Edge glow depth can go up to 30% of the shorter screen side.
- Fire and the other effects follow the glow brightness slider.

### Fixed
- Slider handles were clipped at the top and bottom.
- Effect rotation, effect previews from Settings and the time of the last update
  check (`last_update_check`).

### Removed
- **Grayscale** mode together with the Windows Magnification API code, the
  crash-recovery watchdog and the related command-line helpers. Older installers
  that still call the retired switches exit immediately instead of starting a
  second copy.
- The separate top-bar mode: the progress bar is now an option for every break.
- Migration code for pre-release config formats.

## [0.9.0]
- First public release.

[0.9.1]: https://github.com/Nyaxim/softglow-break/releases/tag/v0.9.1
[0.9.0]: https://github.com/Nyaxim/softglow-break/releases/tag/v0.9.0
