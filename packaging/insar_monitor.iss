#define AppName "InSAR Monitor"
#define AppVersion "0.3.0"
#ifndef HOST_BUNDLE_DIR
  #error Define HOST_BUNDLE_DIR as the frozen InSAR-Monitor directory
#endif
#ifndef PSINSAR_WORKER_DIR
  #error Define PSINSAR_WORKER_DIR as the frozen psinsar-worker directory
#endif
#if !FileExists(HOST_BUNDLE_DIR + "\InSAR-Monitor.exe")
  #error Build the InSAR Monitor host bundle before compiling the installer
#endif
#if !FileExists(PSINSAR_WORKER_DIR + "\psinsar-worker.exe")
  #error Build the PS-InSAR worker before compiling the installer
#endif

[Setup]
AppId={{ECF36BB0-8716-44AD-A189-05176C63C227}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\InSAR Monitor
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=.
OutputBaseFilename=InSAR-Monitor-Setup-{#AppVersion}-x64
ArchitecturesInstallIn64BitMode=x64os
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\InSAR-Monitor.exe
CloseApplications=yes
RestartApplications=no

[Files]
Source: "{#HOST_BUNDLE_DIR}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#include "..\third_party\psinsar-engine-0.2.0\packaging\insar_engine.iss"

[Icons]
Name: "{group}\InSAR Monitor"; Filename: "{app}\InSAR-Monitor.exe"
Name: "{autodesktop}\InSAR Monitor"; Filename: "{app}\InSAR-Monitor.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Run]
Filename: "{app}\InSAR-Monitor.exe"; Description: "Launch InSAR Monitor"; Flags: postinstall nowait skipifsilent
