; Inno Setup script: a per-user installer (no admin prompt) for the Skyhand Windows app.
; Build: iscc installer.iss  (build.ps1 does this after PyInstaller). Output: dist\SkyhandSetup-<version>.exe
#ifndef AppVersion
#define AppVersion "0.3.3"
#endif

[Setup]
AppId={{6F3A8C2E-5B1D-4E7A-9C40-2D8B7E1F5A63}
AppName=Skyhand
AppVersion={#AppVersion}
AppPublisher=Skyhand
DefaultDirName={localappdata}\Programs\Skyhand
DefaultGroupName=Skyhand
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=SkyhandSetup-{#AppVersion}
SetupIconFile=..\..\brand\skyhand-clear.ico
UninstallDisplayIcon={app}\Skyhand.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "startup"; Description: "Start Skyhand when I sign in"; GroupDescription: "Start-up:"

[Files]
Source: "..\..\build\windows\dist\Skyhand\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Skyhand"; Filename: "{app}\Skyhand.exe"
Name: "{userdesktop}\Skyhand"; Filename: "{app}\Skyhand.exe"; Comment: "Say ""Hey Sky"" and what to do"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Skyhand"; \
  ValueData: """{app}\Skyhand.exe"" --background"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Skyhand.exe"; Description: "Open Skyhand"; Flags: nowait postinstall skipifsilent
; An automatic update runs silently (desktop/update.py): start Skyhand again afterwards, in the tray.
Filename: "{app}\Skyhand.exe"; Parameters: "--background"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
Type: files; Name: "{app}\.updating"

[UninstallRun]
Filename: "{app}\Skyhand.exe"; Parameters: "--cleanup"; Flags: runhidden waituntilterminated; RunOnceId: "SkyhandCleanup"

[Code]
// A running Skyhand, or the helper Chrome starts for the extension
// (skyhand-native-host.exe), keeps its files locked: copying over them fails with
// "access denied". Close both before installing or uninstalling. Restart Manager
// (CloseApplications) can miss the helper, because Chrome owns it. The extension
// would start Skyhand again within a second or two, so first leave a marker the
// helper honours (nativehost.updating): no starting Skyhand while it is there.
procedure MarkUpdating();
begin
  ForceDirectories(ExpandConstant('{app}'));
  SaveStringToFile(ExpandConstant('{app}\.updating'), 'installing', False);
end;

procedure UnmarkUpdating();
begin
  try
    DeleteFile(ExpandConstant('{app}\.updating'));
  except
    // cancelled before the install folder was chosen: there is no marker
  end;
end;

procedure CloseSkyhand();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM Skyhand.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM skyhand-native-host.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(500); // let Windows release the files
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  MarkUpdating();
  CloseSkyhand();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then UnmarkUpdating(); // before "Open Skyhand" on the last page
end;

procedure DeinitializeSetup();
begin
  UnmarkUpdating(); // also when the install was cancelled
end;

procedure DeinitializeUninstall();
begin
  UnmarkUpdating(); // a cancelled uninstall must not keep the extension from starting Skyhand
end;

function InitializeUninstall(): Boolean;
begin
  MarkUpdating();
  CloseSkyhand();
  Result := True;
end;
