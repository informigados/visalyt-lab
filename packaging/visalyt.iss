#ifndef AppVersion
  #error AppVersion is required
#endif
#ifndef BundleDir
  #error BundleDir is required
#endif
#define AppUserModelId "INformigados.VisalytLab"

[Setup]
AppId={{7F34F132-8A6E-4579-9DFF-B7AC484D2AE9}
AppName=Visalyt Lab
AppVersion={#AppVersion}
AppPublisher=INformigados
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Visalyt Lab
VersionInfoCompany=INformigados
DefaultDirName={localappdata}\Programs\INformigados\Visalyt Lab
DefaultGroupName=Visalyt Lab
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
Compression=lzma2/fast
SolidCompression=yes
OutputBaseFilename=VisalytLab-Setup-{#AppVersion}-x64
UninstallDisplayIcon={app}\VisalytLab.exe
SetupIconFile=..\src\visalyt\assets\visalyt-icon.ico
CloseApplications=yes
RestartApplications=no
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Visalyt Lab"; Filename: "{app}\VisalytLab.exe"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelId}"
Name: "{autodesktop}\Visalyt Lab"; Filename: "{app}\VisalytLab.exe"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelId}"; Tasks: desktopicon

[Run]
Filename: "{app}\VisalytLab.exe"; Description: "{cm:LaunchProgram,Visalyt Lab}"; Flags: nowait postinstall skipifsilent
