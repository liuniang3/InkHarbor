; One fixed, per-user, offline payload. Do not capture files from the build machine.
Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
Name "墨港 InkHarbor ${VERSION}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\InkHarbor"
RequestExecutionLevel user
SetCompressor zlib
ManifestDPIAware true
ShowInstDetails nevershow
ShowUninstDetails nevershow
!define ENTRY "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkHarbor"
!define LINK "墨港 InkHarbor.lnk"
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "墨港 InkHarbor"
VIAddVersionKey /LANG=2052 "FileDescription" "墨港 · 当前用户安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "InkHarbor contributors"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "此安装包需要 64 位 Windows。" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
FunctionEnd

Section "墨港"
  SetOutPath "$INSTDIR"
  ; Stage alongside the target. A locked app never gets truncated on upgrade.
  ClearErrors
  File /oname=InkHarbor-install.tmp "${PAYLOAD}"
  IfErrors failed
  IfFileExists "$INSTDIR\InkHarbor.exe" 0 replace
  ClearErrors
  Delete "$INSTDIR\InkHarbor-previous.tmp"
  Rename "$INSTDIR\InkHarbor.exe" "$INSTDIR\InkHarbor-previous.tmp"
  IfErrors failed
replace:
  ClearErrors
  Rename "$INSTDIR\InkHarbor-install.tmp" "$INSTDIR\InkHarbor.exe"
  IfErrors rollback
  Delete "$INSTDIR\InkHarbor-previous.tmp"
  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortCut "$DESKTOP\${LINK}" "$INSTDIR\InkHarbor.exe" "" "$INSTDIR\InkHarbor.exe" 0
  CreateShortCut "$SMPROGRAMS\${LINK}" "$INSTDIR\InkHarbor.exe" "" "$INSTDIR\InkHarbor.exe" 0
  WriteRegStr HKCU "${ENTRY}" "DisplayName" "墨港 InkHarbor"
  WriteRegStr HKCU "${ENTRY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ENTRY}" "DisplayIcon" "$INSTDIR\InkHarbor.exe,0"
  WriteRegStr HKCU "${ENTRY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ENTRY}" "Publisher" "InkHarbor contributors"
  WriteRegStr HKCU "${ENTRY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKCU "${ENTRY}" "NoModify" 1
  WriteRegDWORD HKCU "${ENTRY}" "NoRepair" 1
  IfErrors failed
  Goto done
rollback:
  Rename "$INSTDIR\InkHarbor-previous.tmp" "$INSTDIR\InkHarbor.exe"
failed:
  Delete "$INSTDIR\InkHarbor-install.tmp"
  MessageBox MB_ICONSTOP|MB_OK "未能完成安装。请从托盘退出墨港，检查当前用户目录是否可写，然后重试。" /SD IDOK
  SetErrorLevel 2
  Abort
done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  ClearErrors
  Delete "$INSTDIR\InkHarbor.exe"
  IfErrors 0 +4
    MessageBox MB_ICONSTOP|MB_OK "请从托盘彻底退出墨港，再卸载。" /SD IDOK
    SetErrorLevel 2
    Abort
  ; A stale uninstaller must not unregister a different installation.
  ReadRegStr $0 HKCU "${ENTRY}" "InstallLocation"
  ${If} $0 == $INSTDIR
    Delete "$DESKTOP\${LINK}"
    Delete "$SMPROGRAMS\${LINK}"
    DeleteRegKey HKCU "${ENTRY}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
