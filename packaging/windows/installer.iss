; Inno Setup script: a per-user installer (no admin prompt) for the Skyhand Windows app.
; Build: iscc installer.iss  (build.ps1 does this after PyInstaller). Output: dist\SkyhandSetup-<version>.exe
#ifndef AppVersion
#define AppVersion "0.2.0"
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
SetupIconFile=..\..\brand\skyhand.ico
UninstallDisplayIcon={app}\Skyhand.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "startup"; Description: "Start Skyhand when I sign in"; GroupDescription: "Start-up:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "..\..\build\windows\dist\Skyhand\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Skyhand"; Filename: "{app}\Skyhand.exe"
Name: "{userdesktop}\Skyhand"; Filename: "{app}\Skyhand.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Skyhand"; \
  ValueData: """{app}\Skyhand.exe"" --background"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Skyhand.exe"; Description: "Open Skyhand"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Skyhand.exe"; Parameters: "--cleanup"; Flags: runhidden waituntilterminated; RunOnceId: "SkyhandCleanup"
