; Per-user installer: no administrator password needed.
#define Name "Video Downloader"

[Setup]
AppId={{8D1C2F0B-6E0A-4B0B-9C55-2B7D3C1E9A41}
AppName={#Name}
AppVersion={#Version}
AppPublisherURL=https://github.com/joemachen/videodownload
DefaultDirName={autopf}\{#Name}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\VideoDownloader.exe
OutputDir=..\release
OutputBaseFilename=VideoDownloader-Windows-Setup

[Tasks]
Name: desktopicon; Description: "Add a shortcut to the desktop"

; An update must not leave files of the old version behind.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\VideoDownloader\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\VideoDownloader.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\VideoDownloader.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoDownloader.exe"; Description: "Start {#Name}"; Flags: nowait postinstall skipifsilent

; Settings and the activity log (which lists downloaded links). Videos stay.
[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\VideoDownloader"
