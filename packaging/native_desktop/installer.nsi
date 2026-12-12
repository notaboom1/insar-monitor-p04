; Per-user installer for an entirely private Windows x86-64 application.
; The builder supplies PAYLOAD, OUTPUT, VERSION and UNINSTALL_INCLUDE.
Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

!ifndef PAYLOAD
!error "PAYLOAD must identify a completed private-runtime payload"
!endif
!ifndef OUTPUT
!error "OUTPUT must identify a new installer file"
!endif
!ifndef VERSION
!define VERSION "0.3.0"
!endif

Name "SARVEX InSAR Desktop"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\InSARMonitorDesktop"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32
CRCCheck force
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "SARVEX InSAR Desktop"
VIAddVersionKey "FileDescription" "SARVEX InSAR Desktop per-user installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "See bundled source and third-party notices"

!define MUI_ABORTWARNING
!define MUI_ICON "${__FILEDIR__}\sarvex.ico"
!define MUI_UNICON "${__FILEDIR__}\sarvex.ico"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_BITMAP "${__FILEDIR__}\sarvex-installer-header.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${__FILEDIR__}\sarvex-installer-welcome.bmp"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\InSARMonitor.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open SARVEX InSAR Desktop"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; An interrupted install may not have written its manifest. Permit an existing
; destination only when it is this product's registered private installation;
; unknown content is never merged into the new runtime.
Function CheckInstallDirectory
  System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR") i .r0 ?e'
  Pop $2
  IntCmp $0 -1 install_directory_absent
  IntOp $1 $0 & 0x10
  IntCmp $1 0 install_directory_rejected
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\*"
  IfErrors install_directory_rejected
  install_directory_loop:
    StrCmp $1 "." install_directory_next
    StrCmp $1 ".." install_directory_next
    StrCmp $1 "" install_directory_empty
    FindClose $0
    ReadRegStr $2 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "InstallLocation"
    StrCmp $2 "$INSTDIR" install_directory_registered
    Goto install_directory_rejected
  install_directory_registered:
    IfFileExists "$INSTDIR\Uninstall.exe" 0 install_directory_rejected
    IfFileExists "$INSTDIR\payload-manifest.json" 0 install_directory_rejected
    Return
  install_directory_next:
    ClearErrors
    FindNext $0 $1
    IfErrors install_directory_empty
    Goto install_directory_loop
  install_directory_empty:
    FindClose $0
    Return
  install_directory_absent:
    IntCmp $2 2 install_directory_accepted
    IntCmp $2 3 install_directory_accepted
  install_directory_rejected:
    MessageBox MB_OK|MB_ICONSTOP "The installation directory already contains files or cannot be checked. Close the application and uninstall an existing build in Windows Apps, or choose a new empty directory. User jobs in LocalAppData\InSARMonitorDesktop are retained." /SD IDOK
    SetErrorLevel 1
    Abort
  install_directory_accepted:
FunctionEnd

; Upgrade only a complete installation registered at the exact private target.
; NSIS runs a copied uninstaller from %TEMP%, so wait for its registry entry
; to disappear, then verify that the install directory is absent or empty.
; User jobs live outside $INSTDIR and are retained by the uninstaller.
Function RemovePreviousInstallation
  ClearErrors
  ReadRegStr $R0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "InstallLocation"
  StrCmp $R0 "" update_no_previous
  StrCmp $R0 "$INSTDIR" update_registered
  Goto update_rejected

  update_registered:
    IfFileExists "$INSTDIR\Uninstall.exe" 0 update_rejected
    IfFileExists "$INSTDIR\payload-manifest.json" 0 update_rejected
    ExecWait '"$INSTDIR\Uninstall.exe" /S' $R1
    ClearErrors
    IntCmp $R1 0 update_wait update_rejected update_rejected
    StrCpy $R2 0
  update_wait:
    ReadRegStr $R0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "InstallLocation"
    StrCmp $R0 "" update_complete
    IntCmp $R2 240 update_timeout update_sleep update_timeout
  update_sleep:
    Sleep 250
    IntOp $R2 $R2 + 1
    Goto update_wait
  update_complete:
    ClearErrors
    Call CheckInstallDirectory
    Return

  update_no_previous:
    ClearErrors
    Call CheckInstallDirectory
    Return

  update_timeout:
    MessageBox MB_OK|MB_ICONSTOP "The existing installation did not finish uninstalling within 60 seconds. Inspect its remaining files and registration before retrying. User jobs under LocalAppData\InSARMonitorDesktop are retained." /SD IDOK
    SetErrorLevel 1
    Abort
  update_rejected:
    MessageBox MB_OK|MB_ICONSTOP "The existing installation is incomplete or is not registered at this product's private installation path. Uninstall it from Windows Apps or choose an empty directory. User jobs under LocalAppData\InSARMonitorDesktop are retained." /SD IDOK
    SetErrorLevel 1
    Abort
FunctionEnd

Function .onInit
  SetRegView 64
  SetShellVarContext current
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "This application requires 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "This private Python runtime requires Windows 10 or later." /SD IDOK
    Abort
  ${EndIf}
  ClearErrors
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "InstallLocation"
  StrCmp $0 "" install_default_directory
  StrCpy $INSTDIR $0
  install_default_directory:
  ClearErrors
  Call CheckInstallDirectory
FunctionEnd

Section "SARVEX InSAR Desktop" SEC_MAIN
  SetRegView 64
  SetShellVarContext current
  Call RemovePreviousInstallation
  Call CheckInstallDirectory
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  Delete "$SMPROGRAMS\InSAR Monitor\InSAR Monitor.lnk"
  Delete "$SMPROGRAMS\InSAR Monitor\Uninstall.lnk"
  RMDir "$SMPROGRAMS\InSAR Monitor"
  CreateDirectory "$SMPROGRAMS\SARVEX"
  CreateShortcut "$SMPROGRAMS\SARVEX\SARVEX InSAR Desktop.lnk" "$INSTDIR\InSARMonitor.exe"
  CreateShortcut "$SMPROGRAMS\SARVEX\Uninstall.lnk" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "DisplayName" "SARVEX InSAR Desktop"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "DisplayIcon" "$INSTDIR\InSARMonitor.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop" "NoRepair" 1
SectionEnd

; Stop at a locked/denied owned file. Keep the uninstaller and Windows Apps
; registration so users can close the process and retry instead of false success.
!macro DeleteOwnedFile FILE
  ClearErrors
  Delete "${FILE}"
  IfErrors uninstall_delete_failed
!macroend

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  ; Generated exact file list: do not recursively delete unrecognised user data.
  !include "${UNINSTALL_INCLUDE}"
  !insertmacro DeleteOwnedFile "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\SARVEX\SARVEX InSAR Desktop.lnk"
  Delete "$SMPROGRAMS\SARVEX\Uninstall.lnk"
  RMDir "$SMPROGRAMS\SARVEX"
  Delete "$SMPROGRAMS\InSAR Monitor\InSAR Monitor.lnk"
  Delete "$SMPROGRAMS\InSAR Monitor\Uninstall.lnk"
  RMDir "$SMPROGRAMS\InSAR Monitor"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InSARMonitorDesktop"
  Goto uninstall_complete
  uninstall_delete_failed:
    MessageBox MB_OK|MB_ICONSTOP "An application file could not be removed. Close SARVEX and its private Python processes, then run this uninstaller again. Windows Apps registration and the uninstaller have been retained. Your jobs were not removed." /SD IDOK
    SetErrorLevel 1
    Abort
  uninstall_complete:
SectionEnd
