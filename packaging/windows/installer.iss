; Built by build.py, which passes AppVersion, Source, Output, Name and Icon.
[Setup]
AppId={{6F0B6C1E-6B3B-4B0B-9C57-2D8E4F1B7A21}
AppName=Fleetslice
AppVersion={#AppVersion}
AppPublisher=Fleetslice
AppPublisherURL=https://github.com/VenceeM/fleetslice
DefaultDirName={autopf}\Fleetslice
DisableProgramGroupPage=yes
; Per user by default, so no administrator password is needed.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\fleetslice-gui.exe
InfoBeforeFile={#Source}\licenses\NOTICE.txt
OutputDir={#Output}
OutputBaseFilename={#Name}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Fleetslice"; Filename: "{app}\fleetslice-gui.exe"
Name: "{autodesktop}\Fleetslice"; Filename: "{app}\fleetslice-gui.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\fleetslice-gui.exe"; Description: "Start Fleetslice"; Flags: nowait postinstall skipifsilent
