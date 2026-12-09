; Inno Setup script: builds GucciClips-Setup.exe from dist\GucciClips
#define AppName "GucciClips"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6E1B7C52-4F7E-4B8E-9C1A-6A3D2B9C9F11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=GucciClips-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\GucciClips.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\GucciClips\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\GucciClips.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\GucciClips.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\GucciClips.exe"; Description: "Launch GucciClips"; Flags: nowait postinstall skipifsilent
; After an auto-update ("Restart to update") reopen the app automatically.
Filename: "{app}\GucciClips.exe"; Flags: nowait; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
