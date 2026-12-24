# Softglow Break

A quiet, non-intrusive break reminder for Windows that stays out of your way —
and stays varied so you don't learn to tune it out.

Instead of popping up windows or stealing focus, Softglow Break uses **passive
visual cues** (soft animated edge glow, warm screen tint, thin progress bar,
compact countdown) plus optional start/end chimes. Overlays are
click-through, never steal focus, and stay hidden from screen sharing and
recordings by default.

Interface languages: **English** and **Ukrainian**.

## Features

- **Equal-chance rotation (zero hidden overrides).** Every ticked Edge Glow
  animation and Warm Dim share equal probability in one flat pool.
  The same rule applies to colors, HUD corners, and start/end sounds: tick **1**
  to fix it, or **2+** to alternate every **break**, **session**, **day**, or
  **week** without back-to-back repeats.
- **Break effects:** 22 seamless **Edge Glow** animations in one grouped list —
  calm (steady, blink & stay, once, soft vignette), break timers (perimeter,
  warm-up, hourglass, sunset), movement along the edges (runner beam, wave,
  pendulum, corner brackets, loading spinner, eye-exercise light), rhythm
  (heartbeat, 4-4-4-4 breathing), atmosphere (aurora, sparkles, speed lines,
  ripples from the countdown corner) and artistic (frost, roots) — plus
  **Warm Dim** (full-screen overlay) or **Audio Only**.
- **Smart activity tracking:** counts real screen time from mouse, keyboard,
  and Xbox (XInput) controllers. Fullscreen video and calls keep the timer
  counting; leaving the PC (10 min default) resets it.
- **Calls & working hours:** automatically mutes chimes during meetings (Teams,
  Zoom, Webex, Slack, browser calls) while keeping Discord/games audible. Optional
  working-hours schedule and short corner micro-breaks.
- **Gentle warnings & quick controls:** glowing corner brackets before a break,
  mouse-shake to postpone (`+N min`), interactive countdown buttons on hover
  (with a deliberate hold delay over fullscreen games), semantic tray icon, and
  optional global hotkeys (`Ctrl+Shift+Q` to skip by default).
- **Custom sounds & multi-monitor support:** 5 built-in chimes plus your own
  `.wav` files (auto-normalized loudness, kept across updates). Choose which
  monitor shows the HUD and whether effects span all screens.
- **First-run setup & auto-updates:** compact welcome wizard (reopenable via
  *Factory reset…*), no-admin per-user install, and optional daily GitHub
  Releases update checks with one-click silent install.

## Install

Requires **Windows 10 (2004+) / Windows 11, 64-bit**.

1. Download and run `SoftglowBreak-Setup-<version>.exe` from the
   [Releases](https://github.com/Nyaxim/softglow-break/releases) page.
2. If Windows SmartScreen warns *"Windows protected your PC"*, click **More info →
   Run anyway** (the installer is not code-signed).
3. Look for the icon in the system tray (check **`^`** near the clock if hidden).
   **Left-click** opens the control panel; **right-click** opens the menu.

- **Update:** use the in-app update button (when available) or run a newer
  installer over the existing one. Your settings and personal sounds are kept.
- **Uninstall:** *Settings → Apps → Softglow Break → Uninstall*. Settings in
  `%APPDATA%\SoftglowBreak` are preserved; logs and cache are removed.

## Quick tips

- Right-click the tray icon → **Test effect (5 s)** to preview visuals and verify
  they are hidden in your screen share.
- Use the **▶** buttons in Settings to preview any effect, animation, warning, or
  sound instantly.
- To capture overlays in screenshots or recordings, temporarily disable
  *Settings → General → Hide overlays from screen sharing and recording*.

## Good to know

- **Exclusive fullscreen** games bypass the Windows compositor, so overlays aren't
  visible there (use borderless / windowed fullscreen).
- **Anti-cheat:** capture-exclusion (`WDA_EXCLUDEFROMCAPTURE`) is on by default;
  turn it off in *Settings → General* if a strict anti-cheat dislikes it.
- Some games block global hotkeys while focused; use the hover buttons on the
  countdown instead.
- Only XInput controllers are detected natively (PlayStation controllers work via
  Steam Input or DS4Windows).

## Where data is stored

| What | Location |
|---|---|
| Settings | `%APPDATA%\SoftglowBreak\config.json` |
| Your own sounds | `%APPDATA%\SoftglowBreak\sounds\` (kept across updates & uninstall) |
| Logs & cache | `%LOCALAPPDATA%\SoftglowBreak\` |
| Program files | `%LOCALAPPDATA%\Programs\Softglow Break\` |
| Autostart entry | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SoftglowBreak` |

## Development

Requires **64-bit Python 3.11+** on Windows 10 (2004+) / 11.

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pythonw main.py   # or: python main.py (console logs)
```

To build the executable and installer (install
[Inno Setup 6](https://jrsoftware.org/isinfo.php) first to produce the setup `.exe`):

```powershell
build.bat
```

Output: `dist\SoftglowBreak\` and `installer\SoftglowBreak-Setup-<version>.exe`.
The single source of truth for the version is `app/__init__.py`.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the module map, rotation
internals, release packaging notes, and detailed limitations.

## License

Copyright (c) 2026 Nyaxim. Released under the [GNU General Public License v3.0](LICENSE) (GPL-3.0).
