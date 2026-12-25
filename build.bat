@echo off
rem ===========================================================================
rem  Softglow Break - build script
rem  1) creates an isolated build venv   2) builds dist\SoftglowBreak\ (PyInstaller)
rem  3) if Inno Setup 7 (or 6) is installed, also builds installer\SoftglowBreak-Setup-*.exe
rem ===========================================================================
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
    echo [!] Python launcher "py" not found. Install Python from python.org first.
    exit /b 1
)

if not exist ".venv-build\Scripts\python.exe" (
    echo [*] Creating build environment...
    py -3 -m venv .venv-build
    if errorlevel 1 exit /b 1
)
set "PY=.venv-build\Scripts\python.exe"

echo [*] Installing dependencies...
"%PY%" -m pip install --upgrade pip >nul
"%PY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1

echo [*] Reading version...
set "APPVER="
for /f "usebackq delims=" %%v in (`"%PY%" tools\version_info.py`) do set "APPVER=%%v"
if not defined APPVER (
    echo [!] Could not read the version from app\__init__.py
    exit /b 1
)
echo     Version %APPVER%

echo [*] Rendering icon...
"%PY%" tools\make_icon.py

set "ICON_ARG="
set "DATA_ARG="
if exist "assets\app.ico" set "ICON_ARG=--icon assets\app.ico"
if exist "assets\app.ico" set "DATA_ARG=--add-data assets\app.ico;assets"
if exist "assets\logo.png" set "DATA_ARG=%DATA_ARG% --add-data assets\logo.png;assets"

echo [*] Building with PyInstaller...
rem Modules the app never imports are excluded so PyInstaller does not bundle them.
set "EXCLUDES=--exclude-module PyQt6.QtMultimedia --exclude-module PyQt6.QtNetwork --exclude-module PyQt6.QtQml --exclude-module PyQt6.QtQuick --exclude-module PyQt6.QtSvg --exclude-module PyQt6.QtPdf --exclude-module PyQt6.QtOpenGL --exclude-module tkinter --exclude-module unittest --exclude-module pydoc_data"
rem The author's extra sounds (sounds\*.wav) are NOT baked into the program: the
rem installer copies them next to the exe only if the user keeps that option ticked.
"%PY%" -m PyInstaller --noconfirm --clean --windowed --onedir --noupx --name SoftglowBreak --version-file assets\version_info.txt %ICON_ARG% %DATA_ARG% %EXCLUDES% main.py
if errorlevel 1 exit /b 1

echo [*] Removing unused Qt files...
"%PY%" tools\slim_dist.py
echo [+] App folder: dist\SoftglowBreak\SoftglowBreak.exe

set "ISCC="
if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC goto no_inno

echo [*] Building installer...
set "SOUNDS_ARG="
if exist "sounds\*.wav" set "SOUNDS_ARG=/DHasSounds=1"
"%ISCC%" /DAppVersion=%APPVER% %SOUNDS_ARG% installer.iss
if errorlevel 1 exit /b 1
echo [+] Installer: installer\
rem Checksums for the release page: the in-app updater installs nothing it cannot verify.
powershell -NoProfile -Command "Get-ChildItem installer\*.exe | ForEach-Object { '{0}  {1}' -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name } | Set-Content -Encoding ascii installer\sha256sums.txt"
echo [+] Checksums: installer\sha256sums.txt (upload it to the release together with the installer)
goto done

:no_inno
echo [i] Inno Setup 7/6 not found - installer skipped.
echo     Either install it from jrsoftware.org and re-run, or zip dist\SoftglowBreak\ and share that.
echo     (For extra sounds in a zip, copy the "sounds" folder next to SoftglowBreak.exe.)

:done
endlocal
