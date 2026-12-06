; W_Manager — Windows installer (NSIS 3, builds on Linux with makensis).
;
; Per-user install, no administrator rights:
;   %LOCALAPPDATA%\Programs\W_Manager   program files
;   %APPDATA%\w-manager\layouts.json      layouts and keys (kept on uninstall)
;   %LOCALAPPDATA%\w-manager\             state and daemon.log
;
; The program is Python (w_manager.py + wm_windows.py for the tray icon and the
; settings window), so the installer finds a Python 3 with pythonw.exe and
; offers to install one through winget when there is none. It also removes an
; "Arch_D W_manager" 1.x install; the program moves its settings over.
;
; Build: windows/build.sh  (passes VERSION and the output path)

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef OUTFILE
  !define OUTFILE "W_Manager-Setup-${VERSION}.exe"
!endif

!define APPNAME "W_Manager"
!define APPKEY "W_Manager"
!define SCRIPT "w_manager.py"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPKEY}"
!define SETTINGSKEY "Software\${APPKEY}"
!define PYTHON_WINGET_ID "Python.Python.3.13"
!define RUNKEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define OLD_UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ArchD-WManager"
!define OLD_SETTINGSKEY "Software\ArchD-WManager"
!define OLD_APPNAME "Arch_D W_manager"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APPNAME}"
InstallDirRegKey HKCU "${SETTINGSKEY}" "InstallDir"
BrandingText "${APPNAME} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=0 "ProductName" "${APPNAME}"
VIAddVersionKey /LANG=0 "FileDescription" "${APPNAME} installer"
VIAddVersionKey /LANG=0 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=0 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=0 "LegalCopyright" "MIT License"

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define MUI_ICON "icon.ico"
!define MUI_UNICON "icon.ico"
!define MUI_ABORTWARNING

!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "$(RunNow)"
!define MUI_FINISHPAGE_RUN_FUNCTION StartDaemon
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "$(OpenSettings)"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION OpenSettings
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\LICENSE"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "Romanian"

; ---------------------------------------------------------------- strings

LangString SecProgram ${LANG_ENGLISH} "${APPNAME} (required)"
LangString SecProgram ${LANG_ROMANIAN} "${APPNAME} (obligatoriu)"
LangString SecStartup ${LANG_ENGLISH} "Start with Windows"
LangString SecStartup ${LANG_ROMANIAN} "Pornește odată cu Windows"
LangString SecStartupDesc ${LANG_ENGLISH} "Start the hotkeys and the tray icon when you sign in (can be changed in the settings)."
LangString SecStartupDesc ${LANG_ROMANIAN} "Pornește scurtăturile și iconița din tray la autentificare (se poate schimba din setări)."
LangString SecProgramDesc ${LANG_ENGLISH} "The program, Start menu shortcuts and uninstaller."
LangString SecProgramDesc ${LANG_ROMANIAN} "Programul, scurtăturile din meniul Start și dezinstalarea."
LangString RunNow ${LANG_ENGLISH} "Start ${APPNAME} now"
LangString RunNow ${LANG_ROMANIAN} "Pornește ${APPNAME} acum"
LangString OpenSettings ${LANG_ENGLISH} "Open the ${APPNAME} settings"
LangString OpenSettings ${LANG_ROMANIAN} "Deschide setările ${APPNAME}"
LangString NoPython ${LANG_ENGLISH} "${APPNAME} needs Python 3, which was not found.$\r$\n$\r$\nInstall Python ${PYTHON_WINGET_ID} now with winget (just for you, no administrator rights)?"
LangString NoPython ${LANG_ROMANIAN} "${APPNAME} are nevoie de Python 3, care nu a fost găsit.$\r$\n$\r$\nInstalez acum Python ${PYTHON_WINGET_ID} cu winget (doar pentru tine, fără drepturi de administrator)?"
LangString InstallingPython ${LANG_ENGLISH} "Installing Python with winget, this can take a minute..."
LangString InstallingPython ${LANG_ROMANIAN} "Se instalează Python cu winget, poate dura un minut..."
LangString StillNoPython ${LANG_ENGLISH} "Python 3 could not be found or installed.$\r$\n$\r$\nInstall it from python.org (tick $\"Add python.exe to PATH$\"), then run this installer again."
LangString StillNoPython ${LANG_ROMANIAN} "Python 3 nu a putut fi găsit sau instalat.$\r$\n$\r$\nInstalează-l de pe python.org (bifează $\"Add python.exe to PATH$\"), apoi rulează din nou acest installer."
LangString FoundPython ${LANG_ENGLISH} "Using Python: "
LangString FoundPython ${LANG_ROMANIAN} "Se folosește Python: "
LangString LnkStart ${LANG_ENGLISH} "${APPNAME}"
LangString LnkStart ${LANG_ROMANIAN} "${APPNAME}"
LangString LnkStop ${LANG_ENGLISH} "Stop ${APPNAME}"
LangString LnkStop ${LANG_ROMANIAN} "Oprește ${APPNAME}"
LangString LnkSettings ${LANG_ENGLISH} "${APPNAME} settings"
LangString LnkSettings ${LANG_ROMANIAN} "Setări ${APPNAME}"
LangString LnkReadme ${LANG_ENGLISH} "Read me"
LangString LnkReadme ${LANG_ROMANIAN} "Citește-mă"
LangString LnkUninstall ${LANG_ENGLISH} "Uninstall ${APPNAME}"
LangString LnkUninstall ${LANG_ROMANIAN} "Dezinstalează ${APPNAME}"

Var PythonW
Var Python

; ---------------------------------------------------------------- Python

; Sets $Python to python.exe and $PythonW to pythonw.exe, or leaves them "".
!macro TryPythonCommand CMD
  ${If} $PythonW == ""
    nsExec::ExecToStack '"$SYSDIR\cmd.exe" /c ${CMD} -c "import sys; print(sys.executable)"'
    Pop $0
    Pop $1
    ${If} $0 == 0
      ; Keep the first line, without the line break.
      StrCpy $2 0
      ${Do}
        StrCpy $3 $1 1 $2
        ${If} $3 == "$\r"
        ${OrIf} $3 == "$\n"
        ${OrIf} $3 == ""
          ${ExitDo}
        ${EndIf}
        IntOp $2 $2 + 1
      ${Loop}
      StrCpy $1 $1 $2
      ${GetParent} $1 $3
      ${If} ${FileExists} "$3\pythonw.exe"
        StrCpy $Python $1
        StrCpy $PythonW "$3\pythonw.exe"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

Function FindPython
  StrCpy $PythonW ""
  StrCpy $Python ""
  !insertmacro TryPythonCommand "py -3"
  !insertmacro TryPythonCommand "python3"
  !insertmacro TryPythonCommand "python"
  ; A fresh per-user install is not on this process's PATH yet.
  ${If} $PythonW == ""
    FindFirst $0 $1 "$LOCALAPPDATA\Programs\Python\Python3*"
    ${DoWhile} $1 != ""
      ${If} ${FileExists} "$LOCALAPPDATA\Programs\Python\$1\pythonw.exe"
        StrCpy $Python "$LOCALAPPDATA\Programs\Python\$1\python.exe"
        StrCpy $PythonW "$LOCALAPPDATA\Programs\Python\$1\pythonw.exe"
      ${EndIf}
      FindNext $0 $1
    ${Loop}
    FindClose $0
  ${EndIf}
FunctionEnd

Function EnsurePython
  Call FindPython
  ${If} $PythonW == ""
    MessageBox MB_YESNO|MB_ICONQUESTION "$(NoPython)" IDNO nopython
    DetailPrint "$(InstallingPython)"
    nsExec::ExecToLog 'winget install -e --id ${PYTHON_WINGET_ID} --scope user --silent --accept-package-agreements --accept-source-agreements'
    Pop $0
    Call FindPython
  ${EndIf}
  ${If} $PythonW != ""
    DetailPrint "$(FoundPython)$PythonW"
    Return
  ${EndIf}
  nopython:
  MessageBox MB_OK|MB_ICONSTOP "$(StillNoPython)"
  ExecShell "open" "https://www.python.org/downloads/windows/"
  Abort
FunctionEnd

Function StopRunning
  ReadRegStr $0 HKCU "${SETTINGSKEY}" "PythonW"
  ${If} $0 != ""
  ${AndIf} ${FileExists} "$INSTDIR\${SCRIPT}"
    nsExec::Exec '"$0" "$INSTDIR\${SCRIPT}" stop'
    Pop $1
    Sleep 300
  ${EndIf}
FunctionEnd

Function StartDaemon
  Exec '"$PythonW" "$INSTDIR\${SCRIPT}" daemon'
FunctionEnd

Function OpenSettings
  Exec '"$PythonW" "$INSTDIR\${SCRIPT}" settings'
FunctionEnd

; Removes an "Arch_D W_manager" 1.x install (old names, same program).
Function RemoveOldInstall
  ReadRegStr $0 HKCU "${OLD_UNINSTKEY}" "InstallLocation"
  ReadRegStr $1 HKCU "${OLD_SETTINGSKEY}" "PythonW"
  ${If} $0 == ""
    Return
  ${EndIf}
  ${If} $1 != ""
  ${AndIf} ${FileExists} "$0\arch-d-wmanager.py"
    nsExec::Exec '"$1" "$0\arch-d-wmanager.py" stop'
    Pop $2
    Sleep 300
  ${EndIf}
  Delete "$0\arch-d-wmanager.py"
  Delete "$0\README.md"
  Delete "$0\LICENSE"
  Delete "$0\icon.ico"
  Delete "$0\Uninstall.exe"
  RMDir /r "$0\__pycache__"
  RMDir "$0"
  RMDir /r "$SMPROGRAMS\${OLD_APPNAME}"
  Delete "$SMSTARTUP\${OLD_APPNAME}.lnk"
  Delete "$SMSTARTUP\arch-d-wmanager.vbs"
  DeleteRegKey HKCU "${OLD_UNINSTKEY}"
  DeleteRegKey HKCU "${OLD_SETTINGSKEY}"
  DetailPrint "Removed ${OLD_APPNAME} 1.x (settings are kept)"
FunctionEnd

; ---------------------------------------------------------------- sections

Section "!$(SecProgram)" SecProgramId
  SectionIn RO
  Call EnsurePython
  Call RemoveOldInstall
  Call StopRunning

  SetOutPath "$INSTDIR"
  File "..\bin\${SCRIPT}"
  File "..\bin\wm_windows.py"
  File "..\bin\wm_monitors.py"
  File "..\README.md"
  File "..\LICENSE"
  File "icon.ico"

  ; Creates layouts.json with the default layouts on a first install and
  ; leaves an existing one alone.
  nsExec::Exec '"$Python" "$INSTDIR\${SCRIPT}" config'
  Pop $0

  WriteRegStr HKCU "${SETTINGSKEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${SETTINGSKEY}" "PythonW" "$PythonW"

  CreateDirectory "$SMPROGRAMS\${APPNAME}"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\$(LnkStart).lnk" "$PythonW" '"$INSTDIR\${SCRIPT}" daemon' "$INSTDIR\icon.ico"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\$(LnkSettings).lnk" "$PythonW" '"$INSTDIR\${SCRIPT}" settings' "$INSTDIR\icon.ico"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\$(LnkStop).lnk" "$PythonW" '"$INSTDIR\${SCRIPT}" stop' "$INSTDIR\icon.ico"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\$(LnkReadme).lnk" "$WINDIR\notepad.exe" '"$INSTDIR\README.md"'
  CreateShortcut "$SMPROGRAMS\${APPNAME}\$(LnkUninstall).lnk" "$INSTDIR\Uninstall.exe"

  ; Start with Windows is the Run value below (the settings switch it too);
  ; drop the startup shortcut older versions made.
  Delete "$SMSTARTUP\${APPNAME}.lnk"
  Delete "$SMSTARTUP\w-manager.vbs"
  DeleteRegValue HKCU "${RUNKEY}" "W_Manager"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "eudunitrwe"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINSTKEY}" "EstimatedSize" $0
SectionEnd

Section "$(SecStartup)" SecStartupId
  WriteRegStr HKCU "${RUNKEY}" "W_Manager" '"$PythonW" "$INSTDIR\${SCRIPT}" daemon'
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecProgramId} "$(SecProgramDesc)"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecStartupId} "$(SecStartupDesc)"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

; A silent update (from the settings) keeps "start with Windows" as it was.
Function .onInit
  ${If} ${Silent}
    ReadRegStr $0 HKCU "${UNINSTKEY}" "DisplayName"
    ClearErrors
    ReadRegStr $1 HKCU "${RUNKEY}" "W_Manager"
    ${If} $0 != ""
    ${AndIf} ${Errors}
      SectionSetFlags ${SecStartupId} 0
    ${EndIf}
  ${EndIf}
FunctionEnd

; In silent mode (/S) the finish page does not run, so start it here.
Function .onInstSuccess
  ${If} ${Silent}
    Call StartDaemon
  ${EndIf}
FunctionEnd

; ---------------------------------------------------------------- uninstall

Section "Uninstall"
  ReadRegStr $0 HKCU "${SETTINGSKEY}" "PythonW"
  ${If} $0 != ""
  ${AndIf} ${FileExists} "$INSTDIR\${SCRIPT}"
    nsExec::Exec '"$0" "$INSTDIR\${SCRIPT}" stop'
    Pop $1
    Sleep 300
  ${EndIf}

  Delete "$SMSTARTUP\${APPNAME}.lnk"
  Delete "$SMSTARTUP\w-manager.vbs"
  DeleteRegValue HKCU "${RUNKEY}" "W_Manager"
  RMDir /r "$SMPROGRAMS\${APPNAME}"

  Delete "$INSTDIR\${SCRIPT}"
  Delete "$INSTDIR\wm_windows.py"
  Delete "$INSTDIR\wm_monitors.py"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\icon.ico"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\__pycache__"
  RMDir "$INSTDIR"

  ; State and log go; the layouts in %APPDATA%\w-manager stay so a
  ; reinstall keeps them.
  RMDir /r "$LOCALAPPDATA\w-manager"

  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "${SETTINGSKEY}"
SectionEnd
