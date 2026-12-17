; DJ Suite's one-click setup for Windows (Inno Setup 6).
;
; Double-click DJ-Suite-Setup.exe: it installs DJ Suite for this Windows user (no admin password)
; into %LOCALAPPDATA%\Programs\DJ Suite, adds DJ Suite to the Start menu and the Desktop, and
; sets up the Python parts fxbox needs. Running it again over an installed DJ Suite updates it in
; place; DJ Suite's own Update button runs it silently that way.
;
; Live safety: this setup never closes a program. If fxbox, Segue or QueSet is running from DJ
; Suite's folder it waits for Max to close them (or, run silently, it stops without touching
; anything). Settings the tools keep in their folders (fxbox's settings.json, say) are never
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
AppComments=Segue, fxbox and QueSet in one window
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\DJ Suite
DefaultGroupName=DJ Suite
; Just for this Windows user: no admin password, and DJ Suite can update itself
PrivilegesRequired=lowest
UsePreviousAppDir=yes
; One click: no questions, straight to installing
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
; Never close or restart a program (fxbox or Segue may be playing)
CloseApplications=no
RestartApplications=no
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\icon.ico
UninstallDisplayName=DJ Suite
OutputDir=..\dist
OutputBaseFilename=DJ-Suite-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupLogging=yes

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Excludes: "\.git,\.github,\installer,\dist,\out,__pycache__,*.pyc,*.zip"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\DJ Suite"; Filename: "{code:LaunchExe}"; Parameters: "{code:LaunchArgs}"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Comment: "Segue, fxbox and QueSet in one window"
Name: "{autodesktop}\DJ Suite"; Filename: "{code:LaunchExe}"; Parameters: "{code:LaunchArgs}"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; Comment: "Segue, fxbox and QueSet in one window"

[Run]
; fxbox's audio and MIDI libraries, only if they aren't there yet (the same ones its install.bat sets up)
Filename: "{code:PythonExe}"; Parameters: "{code:PyPrefix}-m pip install --disable-pip-version-check --no-warn-script-location --retries 1 --timeout 20 -q -r ""{app}\fxbox\requirements.txt"""; WorkingDir: "{app}\fxbox"; StatusMsg: "Setting up fxbox's audio and MIDI parts (first time only, about a minute)..."; Flags: runhidden waituntilterminated; Check: NeedsFxboxParts
Filename: "{code:LaunchExe}"; Parameters: "{code:LaunchArgs}"; WorkingDir: "{app}"; Description: "Open DJ Suite"; Flags: postinstall nowait skipifsilent
; Updated from inside DJ Suite: open it again
Filename: "{code:LaunchExe}"; Parameters: "{code:LaunchArgs} --after-update"; WorkingDir: "{app}"; Flags: nowait; Check: RelaunchAfterUpdate

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\tests\__pycache__"
Type: filesandordirs; Name: "{app}\segue\ai_dj\__pycache__"
Type: filesandordirs; Name: "{app}\segue\tests\__pycache__"
Type: filesandordirs; Name: "{app}\fxbox\__pycache__"
Type: filesandordirs; Name: "{app}\queset\queset\__pycache__"
Type: filesandordirs; Name: "{app}\queset\tests\__pycache__"

[Code]
var
  PyW: String;  // pythonw.exe (or the pyw.exe launcher); '' when there's no Python

// "3.12" -> 121 (64-bit) or 120 ("3.12-32"); -1 for anything older than 3.10 or free-threaded
function VersionScore(Tag: String): Integer;
var
  Dot, Major, Minor, I: Integer;
  Rest: String;
begin
  Result := -1;
  Dot := Pos('.', Tag);
  if Dot = 0 then Exit;
  Major := StrToIntDef(Copy(Tag, 1, Dot - 1), -1);
  Rest := Copy(Tag, Dot + 1, Length(Tag));
  I := 1;
  while (I <= Length(Rest)) and (Rest[I] >= '0') and (Rest[I] <= '9') do
    I := I + 1;
  Minor := StrToIntDef(Copy(Rest, 1, I - 1), -1);
  if (Major <> 3) or (Minor < 10) then Exit;
  if (I <= Length(Rest)) and (Rest[I] = 't') then Exit;
  Result := Minor * 10;
  if Pos('-32', Rest) = 0 then
    Result := Result + 1;
end;

// The newest Python registered under one registry root (PEP 514)
procedure LookIn(Root: Integer; var Best: Integer; var BestPath: String);
var
  Names: TArrayOfString;
  I, Score: Integer;
  Key, Path: String;
begin
  if not RegGetSubkeyNames(Root, 'Software\Python\PythonCore', Names) then Exit;
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    Score := VersionScore(Names[I]);
    if Score > Best then
    begin
      Key := 'Software\Python\PythonCore\' + Names[I] + '\InstallPath';
      Path := '';
      if not RegQueryStringValue(Root, Key, 'WindowedExecutablePath', Path) then
        Path := '';
      if (Path = '') and RegQueryStringValue(Root, Key, '', Path) and (Path <> '') then
        Path := AddBackslash(Path) + 'pythonw.exe';
      if (Path <> '') and FileExists(Path) then
      begin
        Best := Score;
        BestPath := Path;
      end;
    end;
  end;
end;

function FindPython(): String;
var
  Best: Integer;
  P: String;
begin
  // DJ Suite's updater says which Python it runs on
  P := ExpandConstant('{param:PYTHONW|}');
  if (P <> '') and FileExists(P) then
  begin
    Result := P;
    Exit;
  end;
  Best := -1;
  Result := '';
  LookIn(HKCU, Best, Result);
  if IsWin64 then
    LookIn(HKLM64, Best, Result);
  LookIn(HKLM32, Best, Result);
  if Result <> '' then Exit;
  Result := FileSearch('pythonw.exe', GetEnv('PATH'));
  if Result <> '' then Exit;
  P := ExpandConstant('{localappdata}\Programs\Python\Launcher\pyw.exe');
  if FileExists(P) then
    Result := P
  else if FileExists(ExpandConstant('{win}\pyw.exe')) then
    Result := ExpandConstant('{win}\pyw.exe');
end;

function IsLauncher(): Boolean;
begin
  Result := Lowercase(ExtractFileName(PyW)) = 'pyw.exe';
end;

function PyPrefix(Param: String): String;
begin
  if IsLauncher() then Result := '-3 ' else Result := '';
end;

// The console Python next to pythonw (for pip); pythonw itself if there isn't one
function PythonExe(Param: String): String;
begin
  if IsLauncher() then
    Result := ExtractFilePath(PyW) + 'py.exe'
  else
    Result := ExtractFilePath(PyW) + 'python.exe';
  if not FileExists(Result) then
    Result := PyW;
end;

function LaunchExe(Param: String): String;
begin
  if PyW = '' then
    Result := ExpandConstant('{app}\DJ Suite.bat')
  else
    Result := PyW;
end;

function LaunchArgs(Param: String): String;
begin
  if PyW = '' then
    Result := ''
  else
    Result := PyPrefix('') + '"' + ExpandConstant('{app}') + '\djsuite.py"';
end;

function NeedsFxboxParts(): Boolean;
var
  Code: Integer;
begin
  Result := False;
  if PyW = '' then Exit;
  if Exec(PythonExe(''), PyPrefix('') + '-c "import numpy, scipy, sounddevice, mido, rtmidi, aalink"', '',
          SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := Code <> 0;
  Log(Format('fxbox parts missing: %d', [Ord(Result)]));
end;

function RelaunchAfterUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// Which of the tools runs from DJ Suite's folder right now ('' if none). The suite's own
// window (djsuite.py) doesn't count: it isn't playing anything, and it closes itself to update.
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
         and (Pos('dj-suite-setup', Cmd + Exe) = 0) and (ExtractFileExt(Exe) <> '.tmp') then
      begin
        if Pos('queset', Cmd + Exe) > 0 then Name := 'QueSet'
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

function InitializeSetup(): Boolean;
var
  Code: Integer;
begin
  Result := True;
  PyW := FindPython();
  Log('Python: ' + PyW);
  if (PyW = '') and not WizardSilent then
  begin
    if MsgBox('DJ Suite runs on Python (fxbox and Segue use it), and Python isn''t on this computer yet.' + #13#10#13#10 +
              'Install Python 3.12 now? It takes a minute or two.', mbConfirmation, MB_YESNO) = IDYES then
    begin
      Exec(ExpandConstant('{cmd}'), '/c winget install --id Python.Python.3.12 -e --scope user --silent ' +
           '--accept-package-agreements --accept-source-agreements', '', SW_SHOW, ewWaitUntilTerminated, Code);
      PyW := FindPython();
      Log('Python after winget: ' + PyW);
    end;
    if PyW = '' then
    begin
      MsgBox('Python couldn''t be set up automatically. Install Python 3.12 from python.org (the page opens now; ' +
             'tick "Add python.exe to PATH"), then run DJ Suite Setup again.', mbError, MB_OK);
      ShellExec('open', 'https://www.python.org/downloads/windows/', '', '', SW_SHOWNORMAL, ewNoWait, Code);
      Result := False;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Running: String;
begin
  Result := '';
  while True do
  begin
    Running := ToolsRunning(ExpandConstant('{app}'));
    if Running = '' then Exit;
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
