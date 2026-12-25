# ✨ Softglow Break

A quiet, non-intrusive break reminder for Windows that stays out of your way —
and stays varied so you don't learn to tune it out.

Instead of popping up windows or stealing focus, Softglow Break uses **passive
visual cues** (soft animated edge glow, warm screen tint, thin progress bar, and
a compact break control panel) plus optional start/end chimes. Overlays are
click-through, never steal focus, and stay hidden from screen sharing and
recordings by default.

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%282004%2B%29%20%7C%2011%20%2864--bit%29-0078D6?logo=windows&logoColor=white)
![Languages](https://img.shields.io/badge/Languages-English%20%7C%20%D0%A3%D0%BA%D1%80%D0%B0%D1%97%D0%BD%D1%81%D1%8C%D0%BA%D0%B0-2EC4B6)
![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)

<!-- Drop a recorded demo GIF at docs/demo.gif and uncomment:
![Softglow Break demo](docs/demo.gif)
-->

---

https://github.com/user-attachments/assets/ca326e26-5c7e-47e9-a005-2954a40e886c


## ✨ Why Softglow Break?

- **Zero interruptions.** No modal popups, no stolen focus, click-through
  overlays that stay invisible in screen shares and recordings.
- **32 break effects + per-effect tweaking.** Choose one favorite or let them
  rotate automatically so your eyes keep noticing the cue.
- **A small reward when you finish.** Complete a break and the effect plays its
  own finale — frost shatters and melts, roots blossom, the fire flares up, the
  candle curls smoke, moving lights close the frame — and the timer turns into a
  check mark. Skipped breaks simply fade out.
- **Built for real-life scenarios.** Whether you're **working**, **gaming**,
  **watching fullscreen video**, in a **meeting**, or just **using your PC day
  to day**, Softglow Break adapts automatically — counts real screen time
  (mouse, keyboard, Xbox controllers), keeps your view and controls
  unobstructed, stays invisible in screen shares, and auto-mutes chimes during
  calls.

---

## 🎨 Effects (32 built-in + Audio Only)

All effects live in one grouped, foldable list in *Settings → Effects*. Click
the **✎** button next to an effect to customize its **speed**, **direction**,
eye-exercise **dwell time**, or **accent color** (Fire). Customized effects are
highlighted in amber.

| Group | Effects |
|---|---|
| 🌿 **Calm** (4) | Steady · Blink & stay · Once · Soft vignette |
| ⏳ **Break timers** (6) | Perimeter countdown · Zen circle (enso) · Warm-up escalation · Hourglass · Sunset · Candle |
| 💫 **Motion** (8) | Orbiting beam · Top-to-bottom wave · Side-to-side pendulum · Diagonal corner brackets · Loading spinner · Soft speed lines · Twin bouncing beams · Eye exercise (follow the light) |
| 🫁 **Rhythm** (3) | Breathing rhythm 4-4-4-4 · Gentle tide · Double heartbeat |
| 🌌 **Atmosphere** (6) | Northern lights (aurora) · Prism · Soft sparkles · Fireflies · Floating lanterns (bokeh) · Ripples from the panel corner |
| 🎨 **Artistic** (4) | Frost · Fire · Roots · Morning mist & rain |
| 🌙 **Full screen** (1) | Warm Dim |

---

## 🧩 Features at a glance

- **🔁 Flexible rotation.** Effects, accent colors, the control panel corner, and
  start/end sounds each have their own *Alternate* switch: off = one fixed item,
  on = every ticked item gets an equal chance. One shared schedule rotates them
  every **break**, **session**, **day**, or **week** without back-to-back
  repeats.
- **🧠 Smart activity tracking.** Tracks mouse, keyboard, and Xbox (XInput)
  controllers. Fullscreen video and calls keep the timer running; stepping away
  (10 min default) resets it.
- **📞 Calls & working hours.** Auto-mutes chimes during meetings (Teams, Zoom,
  Webex, Slack, browser calls) while keeping Discord and games audible. Optional
  working-hours schedule and quiet corner micro-breaks.
- **🎛️ Gentle warnings & quick controls.** Corner brackets warn before a break;
  shake the mouse to postpone (`+N min`); hover the control panel for quick
  buttons (with a hold delay over fullscreen games); semantic tray icon; and
  optional global hotkeys (`Ctrl+Shift+Q` to skip by default).
- **🔊 Custom sounds.** 5 calm sounds (*singing bowl, warm chord, wind chimes,
  harp, ocean wave*) and 5 short chimes (*chime, soft bell, marimba, kalimba,
  glass*), plus your own `.wav` files (auto-normalized loudness, preserved across
  updates).
- **🖥️ Multi-monitor support.** Pick which screen shows the HUD (primary, cursor
  screen, or a specific display) and whether effects span all monitors.
- **🚀 Easy setup & verified updates.** Compact first-run wizard (reopenable via
  *Factory reset…*), no-admin per-user install, and optional daily GitHub
  Releases checks with one-click install — only after the installer's **SHA-256**
  matches the checksum published with the release.

> Defaults for fresh installs: **5 min** break, **35%** glow brightness, **15%**
> edge depth, **10 min** idle reset.

---

## 📦 Install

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

---

## 💡 Quick tips

- Right-click the tray icon → **Test effect (5 s)** to preview visuals and verify
  they stay hidden in your screen share.
- Use the **▶** buttons in Settings to preview any effect, animation, warning, or
  sound instantly.
- Need to capture overlays in a screenshot or recording? Temporarily disable
  *Settings → General → Hide overlays from screen sharing and recording*.

---

## ⚠️ Good to know

- **Exclusive fullscreen** games bypass the Windows compositor, so overlays
  aren't visible there (use borderless / windowed fullscreen).
- **Anti-cheat:** the app is generally designed to be safe around anti-cheats
  (no memory reading, injection, or game hooks), though we cannot guarantee
  compatibility with every anti-cheat. Capture-exclusion
  (`WDA_EXCLUDEFROMCAPTURE`) is on by default — turn it off in
  *Settings → General* if a strict anti-cheat dislikes it.
- **Detection heuristics aren't perfect.** Softglow Break tries to account for
  work, games, fullscreen video, calls, and everyday use, but exceptions happen.
  If a specific app, game, or site isn't handled right, please open an issue on
  [GitHub Issues](https://github.com/Nyaxim/softglow-break/issues) and include:
  - the **app / game / site name** (and `.exe` name or window title, if known),
  - **what happened** vs. what you expected (e.g., chimes weren't muted, timer
    kept/stopped counting, overlay didn't show),
  - **display mode** (exclusive fullscreen, borderless, windowed, or browser),
  - your **Windows version**.
- Some games block global hotkeys while focused; use the hover buttons on the
  control panel instead.
- Only XInput controllers are detected natively (PlayStation controllers work via
  Steam Input or DS4Windows).

---

## 🗂️ Where data is stored

| What | Location |
|---|---|
| Settings | `%APPDATA%\SoftglowBreak\config.json` |
| Your own sounds | `%APPDATA%\SoftglowBreak\sounds\` (kept across updates & uninstall) |
| Logs & cache | `%LOCALAPPDATA%\SoftglowBreak\` |
| Program files | `%LOCALAPPDATA%\Programs\Softglow Break\` |
| Autostart entry | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SoftglowBreak` |

---

## 🛠️ Development

Requires **64-bit Python 3.11+** on Windows 10 (2004+) / 11.

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pythonw main.py   # or: python main.py (console logs)
```

To build the executable and installer (install
[Inno Setup 7](https://jrsoftware.org/isinfo.php) — or Inno Setup 6 — first to
produce the setup `.exe`):

```powershell
build.bat
```

Output: `dist\SoftglowBreak\`, `installer\SoftglowBreak-Setup-<version>.exe` and
`installer\sha256sums.txt` (upload both to the release: the in-app updater refuses
to install a release whose checksum it cannot verify).
The single source of truth for the version is `app/__init__.py`.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the module map, rotation
internals, release packaging notes, and detailed limitations.

---

## 📄 License

Copyright (c) 2026 Nyaxim. Released under the [GNU General Public License v3.0](LICENSE) (GPL-3.0).
