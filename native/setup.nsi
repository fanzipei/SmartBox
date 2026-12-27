Unicode True
!include MUI2.nsh
!include LogicLib.nsh
Name "SmartBox"
OutFile "..\dist\SmartBox-Setup-1.1.0-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\SmartBoxNative"
RequestExecutionLevel user
SetCompressor zlib
!define MUI_ICON "..\desktop\smartbox.ico"
!define MUI_UNICON "..\desktop\smartbox.ico"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\SmartBox.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SmartBoxNative"
!macro idle
  IfFileExists "$APPDATA\SmartBox\desktop.lock" 0 ready
  ClearErrors
  FileOpen $0 "$APPDATA\SmartBox\desktop.lock" a
  IfErrors running
  FileClose $0
  Goto ready
  running:
    MessageBox MB_OK "请先在系统托盘退出 SmartBox。" /SD IDOK
    Abort
  ready:
!macroend
Section
  !insertmacro idle
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "..\build\native-package\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "SmartBox"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\SmartBox.exe,0"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "1.1.0"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  CreateShortCut "$DESKTOP\SmartBox.lnk" "$INSTDIR\SmartBox.exe"
  CreateShortCut "$SMPROGRAMS\SmartBox.lnk" "$INSTDIR\SmartBox.exe"
  CreateShortCut "$SMSTARTUP\SmartBox.lnk" "$INSTDIR\SmartBox.exe" "--background"
SectionEnd
Section "Uninstall"
  !insertmacro idle
  SetShellVarContext current
  Delete "$DESKTOP\SmartBox.lnk"
  Delete "$SMPROGRAMS\SmartBox.lnk"
  Delete "$SMSTARTUP\SmartBox.lnk"
  !include "..\build\native-remove.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${KEY}"
SectionEnd
