; Setwing's one-click setup for Windows (Inno Setup 6).
;
; Two builds, two setups (see edition.py): Setwing-Dev-Setup.exe and Setwing-Beta-Setup.exe. Each
; has its own AppId, folder, shortcuts and icon, so they install side by side and neither ever
; touches the other, nor the plain "DJ Suite" from 0.5.4 and before.
;
; Double-click it: it installs Setwing for this Windows user (no admin password)
; into %LOCALAPPDATA%\Programs\Setwing Dev (or Beta) and adds Setwing to the Start menu and the Desktop.
; Setwing is one app, Setwing.exe, with fxbox, Segue and QueSet inside it and the Python parts they
; need built in: nothing else has to be installed. Running it again over an installed Setwing
; updates it in place; Setwing's own Update button runs it silently that way.
;
; Live safety: this setup never closes a program. If fxbox, Segue or QueSet is running from
; Setwing's folder it waits for Max to close them (or, run silently, it stops without touching
; anything). Setwing's Update button closes them itself first, only with Serato closed. Settings the tools keep in their folders (fxbox's settings.json, say) are never
; shipped, so an update never overwrites them, and uninstalling leaves them.
;
; Built by .github/workflows (release and tests):
;   iscc /DEdition=Dev /DAppVersion=0.6.0 "/DStage=C:\...\out\Setwing" installer\dj-suite.iss
; Stage is the finished Setwing folder (the same one that goes into the zip).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Stage
  #define Stage ".."
#endif
; "Dev" or "Beta": the stage has to be the same build (its edition.txt says which)
#ifndef Edition
  #error Say which build: /DEdition=Dev or /DEdition=Beta
#endif
#if Edition == "Dev"
  #define Guid "C1D6E7B2-5A0B-4E0C-9A3E-7D1B0F3C62D1"
  #define Icon "icon-dev.ico"
  #define Pictures "wizard\dev"
  #define About "Live, Sets, FX and Cues for Serato. The development build."
#elif Edition == "Beta"
  #define Guid "8E2F4A90-3C7D-4B61-B5F8-2A9C4D7E1B06"
  #define Icon "icon.ico"
  #define Pictures "wizard\beta"
  #define About "Live, Sets and Cues for Serato"
#else
  #error Edition is Dev or Beta
#endif
#define StageEdition FileOpen(Stage + "\edition.txt")
#if Trim(FileRead(StageEdition)) != Lowercase(Edition)
  #error The stage folder is the other build
#endif
#expr FileClose(StageEdition)
#define Name "Setwing " + Edition
#define SetupName "Setwing-" + Edition + "-Setup"
; The app was called DJ Suite Dev up to 0.6.0. The AppId is the same, so this setup updates that copy in
; the folder it has; what still carried the old name goes (InstallDelete)
#define OldName "DJ Suite " + Edition
#define OldSetupName "DJ-Suite-" + Edition + "-Setup"

[Setup]
AppId={{{#Guid}}
AppName={#Name}
AppVersion={#AppVersion}
AppVerName={#Name} {#AppVersion}
AppPublisher=Setwing
AppComments={#About}
AppCopyright=Copyright (C) 2026 Setwing
AppPublisherURL=https://github.com/setwingg/DJ-Suite
AppSupportURL=https://github.com/setwingg/DJ-Suite
AppUpdatesURL=https://github.com/setwingg/DJ-Suite/releases
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Setwing
VersionInfoDescription={#Name} Setup
VersionInfoProductName={#Name}
VersionInfoProductVersion={#AppVersion}
VersionInfoCopyright=Copyright (C) 2026 Setwing
DefaultDirName={autopf}\{#Name}
DefaultGroupName={#Name}
; Just for this Windows user: no admin password, and Setwing can update itself
PrivilegesRequired=lowest
UsePreviousAppDir=yes
; Two clicks: a Welcome page with an Install button, then Finish. No other questions. Silent
; updates (the Update button) skip every page.
DisableWelcomePage=no
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
; Never close or restart a program (fxbox or Segue may be playing)
CloseApplications=no
RestartApplications=no
SetupIconFile=..\{#Icon}
UninstallDisplayIcon={app}\Setwing.exe
UninstallDisplayName={#Name}
OutputDir=..\dist
OutputBaseFilename={#SetupName}
Compression=lzma2
SolidCompression=yes
; The look: dark, like the app, with Setwing's pictures (installer\make_wizard_images.py draws
; them, one per display scaling). Needs Inno Setup 6.6 or later for dark and PNG pictures (the
; workflows install the latest); an older compiler still builds a plain light setup.
#if Ver >= EncodeVer(6,6,0)
WizardStyle=modern dark
WizardImageFile={#Pictures}\wizard-164.png,{#Pictures}\wizard-192.png,{#Pictures}\wizard-246.png,{#Pictures}\wizard-273.png,{#Pictures}\wizard-328.png,{#Pictures}\wizard-355.png,{#Pictures}\wizard-410.png
WizardSmallImageFile={#Pictures}\wizard-small-55.png,{#Pictures}\wizard-small-64.png,{#Pictures}\wizard-small-83.png,{#Pictures}\wizard-small-92.png,{#Pictures}\wizard-small-110.png,{#Pictures}\wizard-small-119.png,{#Pictures}\wizard-small-138.png
WizardImageBackColor=#0B0B0E
; Pages in Setwing's card color instead of Windows' gray
WizardBackColor=#131317
WizardSmallImageBackColor=#131317
#else
WizardStyle=modern
#endif
WizardSizePercent=110
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupLogging=yes

[Messages]
SetupWindowTitle=%1 Setup
UninstallAppFullTitle=Uninstall %1
WelcomeLabel1=Welcome to {#Name}
WelcomeLabel2={#About}%n%nIt installs just for you, in your user folder: no admin password needed, and nothing else to install. Your settings and libraries are kept.
ClickNext=Press Install to start, or Cancel to close Setup.
FinishedHeadingLabel={#Name} is ready
FinishedLabelNoIcons={#Name} is installed.
FinishedLabel={#Name} is installed. Open it from the Start menu or the Desktop.
ClickFinish=Press Finish to close Setup.
StatusExtractFiles=Installing {#Name}...
InstallingLabel=Installing {#Name} on this computer. This takes a minute.

[Files]
; Only the top folder's zips are left out: Setwing.exe's own _internal\base_library.zip (Python's
; standard library) and the compiled files in it must ship
Source: "{#Stage}\*"; DestDir: "{app}"; Excludes: "\.git,\.github,\installer,\dist,\out,__pycache__,\*.zip"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; The libraries of the version before
Type: filesandordirs; Name: "{app}\_internal"
; The old name's program and shortcuts
Type: files; Name: "{app}\DJ Suite.exe"
Type: files; Name: "{autoprograms}\{#OldName}.lnk"
Type: files; Name: "{autodesktop}\{#OldName}.lnk"

[Icons]
; AppUserModelID: the same id Setwing.exe gives its window, so it's one taskbar button with the logo
Name: "{autoprograms}\{#Name}"; Filename: "{app}\Setwing.exe"; WorkingDir: "{app}"; AppUserModelID: "Setwing.{#Edition}"; Comment: "{#About}"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\Setwing.exe"; WorkingDir: "{app}"; AppUserModelID: "Setwing.{#Edition}"; Comment: "{#About}"

[Run]
Filename: "{app}\Setwing.exe"; WorkingDir: "{app}"; Description: "Open {#Name} now"; Flags: postinstall nowait skipifsilent
; Updated from inside Setwing: open it again
Filename: "{app}\Setwing.exe"; Parameters: "--after-update"; WorkingDir: "{app}"; Flags: nowait; Check: RelaunchAfterUpdate

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\tests\__pycache__"
Type: filesandordirs; Name: "{app}\segue\ai_dj\__pycache__"
Type: filesandordirs; Name: "{app}\segue\tests\__pycache__"
Type: filesandordirs; Name: "{app}\fxbox\__pycache__"
Type: filesandordirs; Name: "{app}\queset\queset\__pycache__"
Type: filesandordirs; Name: "{app}\queset\tests\__pycache__"

[Code]
procedure InitializeWizard();
begin
  // Just "Installing Setwing...", not every file's path going by
  WizardForm.FilenameLabel.Visible := False;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  // The Welcome page is the last one before installing (no other questions): its button installs
  if CurPageID = wpWelcome then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
end;

function RelaunchAfterUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// A tool helper's command line: Setwing.exe running fxbox's hub.py, Segue (-m ai_dj), QueSet
// (main.py, and its analysis workers), or the same run by a Python of an older DJ Suite.
function IsTool(Cmd: String): Boolean;
begin
  Result := (Pos('hub.py', Cmd) > 0) or (Pos('ai_dj', Cmd) > 0) or (Pos('main.py', Cmd) > 0) or
            (Pos('multiprocessing', Cmd) > 0) or (Pos('queset', Cmd) > 0) or (Pos('fxbox', Cmd) > 0);
end;

// Which of the tools runs from Setwing's folder right now ('' if none). The suite's own
// window (Setwing.exe on its own, or djsuite.py) doesn't count: it isn't playing anything, and
// it closes itself to update (PrepareToInstall waits for that).
function ToolsRunning(Dir: String): String;
var
  Locator, Service, Procs, P: Variant;
  I: Integer;
  Cmd, Exe, Name: String;
begin
  Result := '';
  Dir := Lowercase(RemoveBackslashUnlessRoot(Dir)) + '\';
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Procs := Service.ExecQuery('SELECT CommandLine, ExecutablePath FROM Win32_Process');
    for I := 0 to Procs.Count - 1 do
    begin
      P := Procs.ItemIndex(I);
      Cmd := '';
      Exe := '';
      if not VarIsNull(P.CommandLine) then Cmd := P.CommandLine;
      if not VarIsNull(P.ExecutablePath) then Exe := P.ExecutablePath;
      Cmd := Lowercase(Cmd);
      Exe := Lowercase(Exe);
      // Only this build's own folder counts: the other build may be playing, and isn't touched
      if ((Pos(Dir, Exe) > 0) or (Pos(Dir, Cmd) > 0))
         and (Pos('djsuite.py', Cmd) = 0) and (Pos('unins0', Cmd + Exe) = 0)
         and not (((ExtractFileName(Exe) = 'setwing.exe') or (ExtractFileName(Exe) = 'dj suite.exe')) and not IsTool(Cmd))
         and (Pos(Lowercase('{#SetupName}'), Cmd + Exe) = 0) and (Pos(Lowercase('{#OldSetupName}'), Cmd + Exe) = 0) and (ExtractFileExt(Exe) <> '.tmp') then
      begin
        if (Pos('queset', Cmd + Exe) > 0) or (Pos('main.py', Cmd) > 0) or (Pos('multiprocessing', Cmd) > 0) then Name := 'QueSet'
        else if (Pos('hub.py', Cmd) > 0) or (Pos('fxbox', Cmd) > 0) then Name := 'fxbox'
        else if Pos('ai_dj', Cmd) > 0 then Name := 'Segue'
        else Name := ExtractFileName(Exe);
        if Pos(Name, Result) = 0 then
        begin
          if Result <> '' then Result := Result + ', ';
          Result := Result + Name;
        end;
      end;
    end;
  except
    Log('Couldn''t list running programs: ' + GetExceptionMessage);
  end;
end;

// Setwing.exe itself (not a tool) still running from Setwing's folder: it is closing for its
// update, or Max left it open while running the setup by hand.
function SuiteRunning(Dir: String): Boolean;
var
  Locator, Service, Procs, P: Variant;
  I: Integer;
  Exe: String;
begin
  Result := False;
  Dir := Lowercase(RemoveBackslashUnlessRoot(Dir)) + '\';
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Procs := Service.ExecQuery('SELECT ExecutablePath FROM Win32_Process WHERE Name = ''Setwing.exe'' OR Name = ''DJ Suite.exe''');
    for I := 0 to Procs.Count - 1 do
    begin
      P := Procs.ItemIndex(I);
      Exe := '';
      if not VarIsNull(P.ExecutablePath) then Exe := P.ExecutablePath;
      Exe := Lowercase(Exe);
      if Pos(Dir, Exe) > 0 then Result := True;
    end;
  except
    Log('Couldn''t list running programs: ' + GetExceptionMessage);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Running: String;
  I: Integer;
begin
  Result := '';
  while True do
  begin
    Running := ToolsRunning(ExpandConstant('{app}'));
    if Running = '' then
    begin
      // Setwing.exe closes itself for its update within a second or two: give it up to 30
      for I := 1 to 30 do
      begin
        if not SuiteRunning(ExpandConstant('{app}')) then Exit;
        Sleep(1000);
      end;
      Result := '{#Name} is still open. Close it, then run Setup again.';
      if WizardSilent then Exit;
      if MsgBox('{#Name} is open. Close its window, then press Retry.',
                mbInformation, MB_RETRYCANCEL) <> IDRETRY then Exit;
      Result := '';
      Continue;
    end;
    Log('Running from {#Name}''s folder: ' + Running);
    Result := Running + ' is running from {#Name}''s folder. Setup never closes your tools (they might be playing): ' +
              'close them, then run Setup again.';
    if WizardSilent then Exit;
    if MsgBox(Running + ' is running from {#Name}''s folder.' + #13#10#13#10 +
              'Setup never closes your tools, since they might be playing. Close ' + Running +
              ', then press Retry.', mbInformation, MB_RETRYCANCEL) <> IDRETRY then Exit;
  end;
end;

function InitializeUninstall(): Boolean;
var
  Running: String;
begin
  Result := True;
  while True do
  begin
    Running := ToolsRunning(ExpandConstant('{app}'));
    if Running = '' then Exit;
    Result := False;
    if UninstallSilent then Exit;
    if MsgBox(Running + ' is running from {#Name}''s folder. Close it first, then press Retry. ' +
              'Uninstalling never closes your tools.', mbInformation, MB_RETRYCANCEL) <> IDRETRY then Exit;
    Result := True;
  end;
end;
