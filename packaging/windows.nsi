; Fixed per-user installer and a small embedded shell-only bridge. Neither touches app data.
Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
Name "CC Frontstage ${VERSION}"
OutFile "${OUTPUT}"
!ifndef SCOPE
!define SCOPE "Software\Microsoft\Windows\CurrentVersion\Uninstall"
!endif
!ifndef RUN_KEY
!define RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"
!endif
!define ENTRY "${SCOPE}\CCFrontstage"
!define OLD_ENTRY "${SCOPE}\InkHarbor"
!define LINK "CC Frontstage.lnk"
!define OLD_LINK "墨港 InkHarbor.lnk"
!define EXE "CCFrontstage.exe"
!define OLD_EXE "InkHarbor.exe"
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!ifdef LEGACY_BRIDGE
  InstallDir "$LOCALAPPDATA\Programs\InkHarbor"
  SilentInstall silent
!else
  InstallDir "$LOCALAPPDATA\Programs\CCFrontstage"
!endif
RequestExecutionLevel user
SetCompressor zlib
ManifestDPIAware true
ShowInstDetails nevershow
ShowUninstDetails nevershow
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "CC Frontstage"
VIAddVersionKey /LANG=2052 "FileDescription" "CC Frontstage · 当前用户安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "CC Frontstage contributors"
!ifndef LEGACY_BRIDGE
  !insertmacro MUI_PAGE_WELCOME
  !insertmacro MUI_PAGE_INSTFILES
  !insertmacro MUI_PAGE_FINISH
!endif
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Var app
Var oldDir
Var oldUninstaller
Var oldFile
!ifndef LEGACY_BRIDGE
Var previous
Var regularPrevious
!endif
Var retainStartup
Var linksDesktop
Var linksMenu
Var linksStartup

!macro LinkPaths
  SetShellVarContext current
  SetRegView 64
  !ifdef TEST_LINK_ROOT
    StrCpy $linksDesktop "${TEST_LINK_ROOT}\Desktop"
    StrCpy $linksMenu "${TEST_LINK_ROOT}\Programs"
    StrCpy $linksStartup "${TEST_LINK_ROOT}\Startup"
  !else
    StrCpy $linksDesktop "$DESKTOP"
    StrCpy $linksMenu "$SMPROGRAMS"
    StrCpy $linksStartup "$SMSTARTUP"
  !endif
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    SetErrorLevel 2
    Abort
  ${EndIf}
  !insertmacro LinkPaths
  ReadRegStr $oldDir HKCU "${OLD_ENTRY}" "InstallLocation"
  ReadRegStr $oldUninstaller HKCU "${OLD_ENTRY}" "UninstallString"
  ${If} $oldDir != ""
    StrCpy $oldFile "$oldDir\${OLD_EXE}"
  ${Else}
    ReadRegStr $0 HKCU "${ENTRY}" "InstallLocation"
    ReadRegStr $1 HKCU "${ENTRY}" "ApplicationExe"
    ${If} $0 != ""
    ${AndIf} $1 == "${OLD_EXE}"
      StrCpy $oldDir $0
      StrCpy $oldFile "$oldDir\${OLD_EXE}"
      ReadRegStr $oldUninstaller HKCU "${ENTRY}" "UninstallString"
    ${EndIf}
  ${EndIf}
  !ifdef LEGACY_BRIDGE
    ${If} $oldDir != $INSTDIR
      SetErrorLevel 2
      Abort
    ${EndIf}
    IfFileExists "$oldFile" +3 0
      SetErrorLevel 2
      Abort
    StrCpy $app "${OLD_EXE}"
  !else
    StrCpy $app "${EXE}"
    ; Keep an existing canonical custom install unless the user supplied /D.
    ${If} $INSTDIR == "$LOCALAPPDATA\Programs\CCFrontstage"
      ReadRegStr $0 HKCU "${ENTRY}" "InstallLocation"
      ReadRegStr $1 HKCU "${ENTRY}" "ApplicationExe"
      ${If} $0 != ""
      ${AndIf} $1 == "${EXE}"
        StrCpy $INSTDIR $0
      ${EndIf}
    ${EndIf}
  !endif
FunctionEnd

Function Register
  ClearErrors
  File /oname=${ICON_NAME} "${ICON}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortCut "$linksDesktop\${LINK}" "$INSTDIR\$app" "" "$INSTDIR\${ICON_NAME}" 0
  CreateShortCut "$linksMenu\${LINK}" "$INSTDIR\$app" "" "$INSTDIR\${ICON_NAME}" 0
  WriteRegStr HKCU "${ENTRY}" "DisplayName" "CC Frontstage"
  WriteRegStr HKCU "${ENTRY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ENTRY}" "DisplayIcon" "$INSTDIR\${ICON_NAME},0"
  WriteRegStr HKCU "${ENTRY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ENTRY}" "ApplicationExe" "$app"
  WriteRegStr HKCU "${ENTRY}" "Publisher" "CC Frontstage contributors"
  WriteRegStr HKCU "${ENTRY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKCU "${ENTRY}" "NoModify" 1
  WriteRegDWORD HKCU "${ENTRY}" "NoRepair" 1
FunctionEnd

; Transfer a previously enabled Startup link or an app-owned Run value; do not
; enable autostart for anyone else or touch any other application's settings.
Function AdoptLegacyShell
  ${If} $oldFile == ""
    Return
  ${EndIf}
  ReadRegStr $0 HKCU "${RUN_KEY}" "CCFrontstage"
  ${If} $0 == ""
    ReadRegStr $0 HKCU "${RUN_KEY}" "InkHarbor"
  ${EndIf}
  ${If} $0 != ""
    StrLen $1 $oldFile
    IntOp $2 $1 + 2
    StrCpy $3 $0 $2
    ${If} $3 == '$\"$oldFile$\"'
      StrCpy $4 $0 "" $2
      StrCpy $5 $4 1
      ${If} $5 == " "
      ${OrIf} $5 == ""
        StrCpy $retainStartup '$\"$INSTDIR\$app$\"$4'
      ${EndIf}
    ${ElseIf} $0 == $oldFile
      StrCpy $retainStartup '$\"$INSTDIR\$app$\"'
    ${EndIf}
    ${If} $retainStartup != ""
      ClearErrors
      WriteRegStr HKCU "${RUN_KEY}" "CCFrontstage" $retainStartup
      ${IfNot} ${Errors}
        ReadRegStr $6 HKCU "${RUN_KEY}" "InkHarbor"
        ${If} $6 == $0
          DeleteRegValue HKCU "${RUN_KEY}" "InkHarbor"
        ${EndIf}
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ${If} ${FileExists} "$linksStartup\${OLD_LINK}"
  ${OrIf} ${FileExists} "$linksStartup\${LINK}"
    ClearErrors
    CreateShortCut "$linksStartup\${LINK}" "$INSTDIR\$app" "" "$INSTDIR\${ICON_NAME}" 0
    ${IfNot} ${Errors}
      Delete "$linksStartup\${OLD_LINK}"
    ${EndIf}
  ${EndIf}
  Delete "$linksDesktop\${OLD_LINK}"
  Delete "$linksMenu\${OLD_LINK}"
  DeleteRegKey HKCU "${OLD_ENTRY}"
FunctionEnd

Section "CC Frontstage"
  SetOutPath "$INSTDIR"
  !ifdef LEGACY_BRIDGE
    Call Register
    IfErrors failed
    Call AdoptLegacyShell
    Goto done
  !else
    ; Rename only recognized application files on the same volume, and keep a
    ; rollback copy until the new executable and visible registrations exist.
    ClearErrors
    File /oname=CCFrontstage-install.tmp "${PAYLOAD}"
    IfErrors failed
    IfFileExists "$INSTDIR\${EXE}" 0 stageLegacy
    StrCpy $regularPrevious "$INSTDIR\CCFrontstage-previous.tmp"
    IfFileExists "$regularPrevious" failed 0
    ClearErrors
    Rename "$INSTDIR\${EXE}" "$regularPrevious"
    IfErrors failed
stageLegacy:
    ${If} $oldFile != ""
      IfFileExists "$oldFile" 0 replace
      StrCpy $previous "$oldDir\InkHarbor-frontstage-previous.tmp"
      IfFileExists "$previous" restoreCurrent 0
      ClearErrors
      Rename "$oldFile" "$previous"
      IfErrors restoreCurrent
    ${EndIf}
replace:
    ClearErrors
    Rename "$INSTDIR\CCFrontstage-install.tmp" "$INSTDIR\${EXE}"
    IfErrors restoreLegacy
    ClearErrors
    Call Register
    IfErrors restoreNew
    Call AdoptLegacyShell
    ${If} $previous != ""
      Delete "$previous"
    ${EndIf}
    ${If} $regularPrevious != ""
      Delete "$regularPrevious"
    ${EndIf}
    ${If} $oldDir != ""
    ${AndIf} $oldDir != $INSTDIR
    ${AndIf} $oldUninstaller == '$\"$oldDir\Uninstall.exe$\"'
      Delete "$oldDir\Uninstall.exe"
      RMDir "$oldDir" ; non-recursive: keep user files
    ${EndIf}
    Goto done
restoreNew:
    Delete "$INSTDIR\${EXE}"
restoreLegacy:
    ${If} $previous != ""
      Rename "$previous" "$oldFile"
    ${EndIf}
restoreCurrent:
    ${If} $regularPrevious != ""
      Rename "$regularPrevious" "$INSTDIR\${EXE}"
    ${EndIf}
  !endif
failed:
  !ifndef LEGACY_BRIDGE
    Delete "$INSTDIR\CCFrontstage-install.tmp"
  !endif
  MessageBox MB_ICONSTOP|MB_OK "未能完成安装。请从托盘退出工作台，再重试。" /SD IDOK
  SetErrorLevel 2
  Abort
done:
SectionEnd

Section "Uninstall"
  !insertmacro LinkPaths
  ReadRegStr $0 HKCU "${ENTRY}" "InstallLocation"
  ReadRegStr $app HKCU "${ENTRY}" "ApplicationExe"
  ${If} $0 == $INSTDIR
    ${If} $app == "${EXE}"
    ${OrIf} $app == "${OLD_EXE}"
      ClearErrors
      IfFileExists "$INSTDIR\$app" 0 +2
        Delete "$INSTDIR\$app"
      ${If} ${Errors}
        MessageBox MB_ICONSTOP|MB_OK "请先从托盘退出 CC Frontstage。" /SD IDOK
        SetErrorLevel 2
        Abort
      ${EndIf}
      Delete "$linksDesktop\${LINK}"
      Delete "$linksMenu\${LINK}"
      Delete "$linksStartup\${LINK}"
      ReadRegStr $1 HKCU "${RUN_KEY}" "CCFrontstage"
      StrCpy $2 '$\"$INSTDIR\$app$\"'
      StrLen $3 $2
      StrCpy $4 $1 $3
      ${If} $4 == $2
        DeleteRegValue HKCU "${RUN_KEY}" "CCFrontstage"
      ${EndIf}
      DeleteRegKey HKCU "${ENTRY}"
    ${EndIf}
  ${EndIf}
  Delete "$INSTDIR\${ICON_NAME}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
