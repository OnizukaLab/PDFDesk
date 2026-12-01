#ifndef AppBinary
  #define AppBinary "build\app\PDFDesk.exe"
#endif
#ifndef OutputFolder
  #define OutputFolder "dist"
#endif
; Keep the original ProgID so existing PDF defaults still resolve after an update.
#define PdfProgId "OnizukaLab.PDFDesk.PDF.0.1.0"
#define AppDisplayName "PDFDesk " + AppVersion
#define AppCapabilities "Software\OnizukaLab\PDFDesk\Capabilities"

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
ChangesAssociations=yes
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

[CustomMessages]
japanese.ChoosePdfDefault=PDFDesk を PDF の既定のアプリに設定する（Windows の設定を開く）
english.ChoosePdfDefault=Set PDFDesk as the default app for PDFs (opens Windows Settings)

[Files]
Source: "{#AppBinary}"; DestDir: "{app}"; DestName: "PDFDesk.exe"; Flags: ignoreversion
Source: "THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\PDFDesk"; Filename: "{app}\PDFDesk.exe"; WorkingDir: "{app}"

[Registry]
Root: HKCU; Subkey: "Software\Classes\{#PdfProgId}"; ValueType: string; ValueData: "PDFDesk PDF Document"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\{#PdfProgId}"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppDisplayName}"
Root: HKCU; Subkey: "Software\Classes\{#PdfProgId}\DefaultIcon"; ValueType: string; ValueData: "{app}\PDFDesk.exe,0"
Root: HKCU; Subkey: "Software\Classes\{#PdfProgId}\shell\open\command"; ValueType: string; ValueData: """{app}\PDFDesk.exe"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "{#PdfProgId}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\Applications\PDFDesk.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#AppDisplayName}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\PDFDesk.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\PDFDesk.exe\shell\open\command"; ValueType: string; ValueData: """{app}\PDFDesk.exe"" ""%1"""
Root: HKCU; Subkey: "{#AppCapabilities}"; ValueType: string; ValueName: "ApplicationName"; ValueData: "PDFDesk"; Flags: uninsdeletekey
Root: HKCU; Subkey: "{#AppCapabilities}"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "View and edit PDF files"
Root: HKCU; Subkey: "{#AppCapabilities}\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "{#PdfProgId}"
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "PDFDesk"; ValueData: "{#AppCapabilities}"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: none; ValueName: "PDFDesk 0.1.0"; Flags: deletevalue

[Run]
Filename: "{app}\PDFDesk.exe"; Description: "PDFDesk"; Flags: nowait postinstall skipifsilent
Filename: "ms-settings:defaultapps?registeredAppUser=PDFDesk"; Description: "{cm:ChoosePdfDefault}"; Flags: shellexec postinstall skipifsilent
