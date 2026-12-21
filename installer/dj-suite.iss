; DJ Suite's one-click setup for Windows (Inno Setup 6).
;
; Double-click DJ-Suite-Setup.exe: it installs DJ Suite for this Windows user (no admin password)
; into %LOCALAPPDATA%\Programs\DJ Suite and adds DJ Suite to the Start menu and the Desktop. DJ
; Suite is one app, DJ Suite.exe, with fxbox, Segue and QueSet inside it and the Python parts they
; need built in: nothing else has to be installed. Running it again over an installed DJ Suite
; updates it in place; DJ Suite's own Update button runs it silently that way.
;
; Live safety: this setup never closes a program. If fxbox, Segue or QueSet is running from DJ
; Suite's folder it waits for Max to close them (or, run silently, it stops without touching
; anything). DJ Suite's Update button closes them itself first, only with Serato closed. Settings the tools keep in their folders (fxbox's settings.json, say) are never
; shipped, so an update never overwrites them, and uninstalling leaves them.
;
; Built by .github/workflows (release and tests):
;   iscc /DAppVersion=0.4.0 "/DStage=C:\...\out\DJ Suite" installer\dj-suite.iss
; Stage is the finished DJ Suite folder (the same one that goes into DJ-Suite-windows.zip).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Stage
  #define Stage ".."
#endif

[Setup]
AppId={{429744D8-C326-494D-B1E2-36684F5FB448}
AppName=DJ Suite
AppVersion={#AppVersion}
AppVerName=DJ Suite {#AppVersion}
AppPublisher=DJ Suite
AppComments=Segue, fxbox and QueSet in one app
AppCopyright=Copyright (C) 2026 DJ Suite
AppPublisherURL=https://github.com/max0doerr-ship-it/DJ-Suite
AppSupportURL=https://github.com/max0doerr-ship-it/DJ-Suite
AppUpdatesURL=https://github.com/max0doerr-ship-it/DJ-Suite/releases/latest
VersionInfoVersion={#AppVersion}
VersionInfoCompany=DJ Suite
VersionInfoDescription=DJ Suite Setup
VersionInfoProductName=DJ Suite
VersionInfoProductVersion={#AppVersion}
VersionInfoCopyright=Copyright (C) 2026 DJ Suite
DefaultDirName={autopf}\DJ Suite
DefaultGroupName=DJ Suite
; Just for this Windows user: no admin password, and DJ Suite can update itself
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
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\DJ Suite.exe
UninstallDisplayName=DJ Suite
OutputDir=..\dist
OutputBaseFilename=DJ-Suite-Setup
Compression=lzma2
SolidCompression=yes
; The look: dark, like the app, with DJ Suite's pictures (installer\make_wizard_images.py draws
; them, one per display scaling). Needs Inno Setup 6.6 or later for dark and PNG pictures (the
; workflows install the latest); an older compiler still builds a plain light setup.
#if Ver >= EncodeVer(6,6,0)
WizardStyle=modern dark
WizardImageFile=wizard\wizard-164.png,wizard\wizard-192.png,wizard\wizard-246.png,wizard\wizard-273.png,wizard\wizard-328.png,wizard\wizard-355.png,wizard\wizard-410.png
WizardSmallImageFile=wizard\wizard-small-55.png,wizard\wizard-small-64.png,wizard\wizard-small-83.png,wizard\wizard-small-92.png,wizard\wizard-small-110.png,wizard\wizard-small-119.png,wizard\wizard-small-138.png
WizardImageBackColor=#0B0B0E
; Pages in DJ Suite's card color instead of Windows' gray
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
WelcomeLabel1=Welcome to DJ Suite
WelcomeLabel2=Segue, fxbox and QueSet in one app.%n%nDJ Suite installs just for you, in your user folder: no admin password needed, and nothing else to install. Your settings and libraries are kept.
ClickNext=Press Install to start, or Cancel to close Setup.
FinishedHeadingLabel=DJ Suite is ready
FinishedLabelNoIcons=DJ Suite is installed.
FinishedLabel=DJ Suite is installed. Open it from the Start menu or the Desktop.
ClickFinish=Press Finish to close Setup.
StatusExtractFiles=Installing DJ Suite...
InstallingLabel=Installing DJ Suite on this computer. This takes a minute.

[Files]
; Only the top folder's zips are left out: DJ Suite.exe's own _internal\base_library.zip (Python's
; standard library) and the compiled files in it must ship
Source: "{#Stage}\*"; DestDir: "{app}"; Excludes: "\.git,\.github,\installer,\dist,\out,__pycache__,\*.zip"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Launchers from before 0.5.0: only DJ Suite.exe starts things now
Type: files; Name: "{app}\DJ Suite.bat"
Type: files; Name: "{app}\fxbox\fxbox hub.bat"
Type: files; Name: "{app}\fxbox\fxbox hub (show errors).bat"
Type: files; Name: "{app}\fxbox\install.bat"
Type: files; Name: "{app}\fxbox\start-demo.bat"
Type: files; Name: "{app}\queset\run_queset.bat"
Type: files; Name: "{app}\queset\build_exe.bat"
Type: filesandordirs; Name: "{app}\queset\dist"
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
; AppUserModelID: the same id DJ Suite.exe gives its window, so it's one taskbar button with the logo
Name: "{autoprograms}\DJ Suite"; Filename: "{app}\DJ Suite.exe"; WorkingDir: "{app}"; AppUserModelID: "DJSuite.App"; Comment: "Segue, fxbox and QueSet in one app"
Name: "{autodesktop}\DJ Suite"; Filename: "{app}\DJ Suite.exe"; WorkingDir: "{app}"; AppUserModelID: "DJSuite.App"; Comment: "Segue, fxbox and QueSet in one app"

[Run]
Filename: "{app}\DJ Suite.exe"; WorkingDir: "{app}"; Description: "Open DJ Suite now"; Flags: postinstall nowait skipifsilent
; Updated from inside DJ Suite: open it again
Filename: "{app}\DJ Suite.exe"; Parameters: "--after-update"; WorkingDir: "{app}"; Flags: nowait; Check: RelaunchAfterUpdate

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
  // Just "Installing DJ Suite...", not every file's path going by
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

// A tool helper's command line: DJ Suite.exe running fxbox's hub.py, Segue (-m ai_dj), QueSet
// (main.py, and its analysis workers), or the same run by a Python of an older DJ Suite.
function IsTool(Cmd: String): Boolean;
begin
  Result := (Pos('hub.py', Cmd) > 0) or (Pos('ai_dj', Cmd) > 0) or (Pos('main.py', Cmd) > 0) or
            (Pos('multiprocessing', Cmd) > 0) or (Pos('queset', Cmd) > 0) or (Pos('fxbox', Cmd) > 0);
end;

// Which of the tools runs from DJ Suite's folder right now ('' if none). The suite's own
// window (DJ Suite.exe on its own, or djsuite.py) doesn't count: it isn't playing anything, and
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
      if ((Pos(Dir, Exe) > 0) or (Pos(Dir, Cmd) > 0) or (Pos(' -m ai_dj', Cmd) > 0))
         and (Pos('djsuite.py', Cmd) = 0) and (Pos('unins0', Cmd + Exe) = 0)
         and not ((ExtractFileName(Exe) = 'dj suite.exe') and not IsTool(Cmd))
         and (Pos('dj-suite-setup', Cmd + Exe) = 0) and (ExtractFileExt(Exe) <> '.tmp') then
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

// DJ Suite.exe itself (not a tool) still running from DJ Suite's folder: it is closing for its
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
    Procs := Service.ExecQuery('SELECT ExecutablePath FROM Win32_Process WHERE Name = ''DJ Suite.exe''');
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
      // DJ Suite.exe closes itself for its update within a second or two: give it up to 30
      for I := 1 to 30 do
      begin
        if not SuiteRunning(ExpandConstant('{app}')) then Exit;
        Sleep(1000);
      end;
      Result := 'DJ Suite is still open. Close it, then run Setup again.';
      if WizardSilent then Exit;
      if MsgBox('DJ Suite is open. Close its window (that closes fxbox, Segue and QueSet too), then press Retry.',
                mbInformation, MB_RETRYCANCEL) <> IDRETRY then Exit;
      Result := '';
      Continue;
    end;
    Log('Running from DJ Suite''s folder: ' + Running);
    Result := Running + ' is running from DJ Suite''s folder. Setup never closes your tools (they might be playing): ' +
              'close them, then run Setup again.';
    if WizardSilent then Exit;
    if MsgBox(Running + ' is running from DJ Suite''s folder.' + #13#10#13#10 +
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
    if MsgBox(Running + ' is running from DJ Suite''s folder. Close it first, then press Retry. ' +
              'Uninstalling never closes your tools.', mbInformation, MB_RETRYCANCEL) <> IDRETRY then Exit;
    Result := True;
  end;
end;
