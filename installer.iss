; Softglow Break — Inno Setup 6 script (compiled by build.bat)
; Per-user install: no administrator rights and no UAC prompt are needed.
;
; Updating: run a newer Setup over an existing install. The same AppId makes Inno Setup
; reuse the folder, Start-menu entry and the tasks chosen last time. Before copying,
; the running app (and its watchdog) is stopped and the old program files are removed,
; so no stale DLLs from the previous build remain. Settings in %APPDATA%\SoftglowBreak
; are never touched.

#define AppName "Softglow Break"
; The version comes from app/__init__.py via build.bat (/DAppVersion=...).
; The fallback is only used when this script is compiled by hand.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppExe "SoftglowBreak.exe"
#define AppGuid "B2F6F48B-DB3F-43E2-84EB-DD9B308934F8"

[Setup]
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
; Name without the version: the version has its own column in Settings → Apps,
; and an unchanged name lets Windows update the existing entry in place.
AppVerName={#AppName} {#AppVersion}
UninstallDisplayName={#AppName}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoProductVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer
OutputBaseFilename=SoftglowBreak-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}
; The app is stopped in PrepareToInstall below, so Restart Manager is not needed.
CloseApplications=no
RestartApplications=no
#if FileExists(SourcePath + "assets\app.ico")
SetupIconFile=assets\app.ico
#endif

[Tasks]
Name: "autostart"; Description: "Start {#AppName} when I sign in to Windows"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
#ifdef HasSounds
; Ticked by default. The built-in chimes are always available; these are the
; author's extra (fun / meme) sounds. Unticking it on an update removes them.
Name: "extrasounds"; Description: "Include extra sounds from the author (fun / meme sounds)"
#endif

[InstallDelete]
; Old program files from a previous version (PyInstaller puts everything except the
; exe into _internal). The exe itself is overwritten by [Files].
Type: filesandordirs; Name: "{app}\_internal"
; Extra sounds are re-copied below if the option is ticked, otherwise they go away.
Type: filesandordirs; Name: "{app}\sounds"

[Files]
Source: "dist\SoftglowBreak\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef HasSounds
Source: "sounds\*.wav"; DestDir: "{app}\sounds"; Flags: ignoreversion; Tasks: extrasounds
#endif

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Same value name the app uses (app/autostart.py), so the in-app checkbox stays in sync.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; \
    ValueName: "SoftglowBreak"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
; Used by the in-app auto-updater after /VERYSILENT /AUTORESTART.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: ShouldAutoRestart

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\sounds"
; Logs, generated sounds and arrow images. Settings (%APPDATA%) are kept on purpose.
Type: filesandordirs; Name: "{localappdata}\SoftglowBreak"

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#AppExe} /F"; Flags: runhidden; RunOnceId: "StopApp"
; Restore screen colors before [UninstallDelete] removes grayscale_active.flag.
Filename: "{app}\{#AppExe}"; Parameters: "--reset-colors --if-flagged --silent"; Flags: runhidden; RunOnceId: "ResetColors"
; Remove autostart even if it was enabled from inside the app.
Filename: "{sys}\reg.exe"; Parameters: "delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v SoftglowBreak /f"; \
    Flags: runhidden; RunOnceId: "RemoveAutostart"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppGuid}}_is1';

// Total size of a folder in bytes (recursive). Cardinal is plenty: the app is
// well under 4 GB, and it keeps the types simple for RegWriteDWordValue.
function DirSize(const Dir: String): Cardinal;
var
  Rec: TFindRec;
begin
  Result := 0;
  if FindFirst(Dir + '\*', Rec) then
  try
    repeat
      if (Rec.Name <> '.') and (Rec.Name <> '..') then
      begin
        if (Rec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          Result := Result + DirSize(Dir + '\' + Rec.Name)
        else
          Result := Result + Rec.SizeLow;
      end;
    until not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

// After every install or update, write the version and the REAL size of the
// installed folder into the uninstall entry shown in Settings → Apps, so an update
// over an older version never leaves stale values behind.
procedure CurStepChanged(CurStep: TSetupStep);
var
  SizeKB: Cardinal;
begin
  if CurStep = ssPostInstall then
  begin
    SizeKB := DirSize(ExpandConstant('{app}')) div 1024;
    RegWriteStringValue(HKCU, UninstallKey, 'DisplayVersion', '{#AppVersion}');
    RegWriteStringValue(HKCU, UninstallKey, 'DisplayName', '{#AppName}');
    RegWriteDWordValue(HKCU, UninstallKey, 'EstimatedSize', SizeKB);
  end;
end;

function ShouldAutoRestart: Boolean;
var
  i: Integer;
begin
  Result := False;
  for i := 1 to ParamCount do
    if CompareText(ParamStr(i), '/AUTORESTART') = 0 then
    begin
      Result := True;
      Exit;
    end;
end;

// Stop the running app (main process + watchdog share the exe name) before files are
// replaced, and restore screen colors immediately if a grayscale break was active.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM {#AppExe} /F', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Sleep(700);
  if FileExists(ExpandConstant('{app}\{#AppExe}')) and
     FileExists(ExpandConstant('{localappdata}\SoftglowBreak\grayscale_active.flag')) then
    Exec(ExpandConstant('{app}\{#AppExe}'), '--reset-colors --if-flagged --silent', '', SW_HIDE,
         ewWaitUntilTerminated, ResultCode);
  Result := '';
end;
