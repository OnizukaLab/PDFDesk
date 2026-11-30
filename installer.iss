#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef AppBinary
  #define AppBinary "build\app\PDFDesk.exe"
#endif
#ifndef OutputFolder
  #define OutputFolder "dist"
#endif

[Setup]
AppId={{B44177CA-E11D-4C53-B4CC-0725539069FD}
AppName=PDFDesk
AppVersion={#AppVersion}
AppPublisher=OnizukaLab
AppPublisherURL=https://github.com/OnizukaLab/PDFDesk
AppUpdatesURL=https://github.com/OnizukaLab/PDFDesk/releases
DefaultDirName={localappdata}\Programs\PDFDesk
DefaultGroupName=PDFDesk
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.22000
UninstallDisplayIcon={app}\PDFDesk.exe
OutputDir={#OutputFolder}
OutputBaseFilename=PDFDesk-Setup-{#AppVersion}-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#AppBinary}"; DestDir: "{app}"; DestName: "PDFDesk.exe"; Flags: ignoreversion
Source: "THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\PDFDesk"; Filename: "{app}\PDFDesk.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\PDFDesk.exe"; Description: "PDFDesk"; Flags: nowait postinstall skipifsilent
