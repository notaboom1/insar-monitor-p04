; Include this fragment from the parent application's Inno Setup installer.
; Before #include, define PSINSAR_WORKER_DIR as the absolute directory built
; by packaging/build_windows.ps1 (dist\psinsar-worker).
; The parent installer owns application metadata, elevation, upgrade policy,
; stopping active jobs, code signing, and its normal uninstall behavior.

#ifndef PSINSAR_WORKER_DIR
  #error Define PSINSAR_WORKER_DIR before including insar_engine.iss
#endif
#if !FileExists(PSINSAR_WORKER_DIR + "\psinsar-worker.exe")
  #error Build the Windows worker before compiling the parent installer
#endif

[Files]
Source: "{#PSINSAR_WORKER_DIR}\*"; DestDir: "{app}\engines\psinsar"; Flags: ignoreversion recursesubdirs createallsubdirs

; The host launches {app}\engines\psinsar\psinsar-worker.exe with argument
; "worker" and redirected UTF-8 streams. Processing data and cache belong in
; the user's writable project directory, never in this installation folder.
