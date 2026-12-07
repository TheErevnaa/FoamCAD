; SPDX-License-Identifier: LGPL-2.1-or-later
; FoamCAD WP-A5 installer prototype. package_windows.py supplies STAGE_DIR.
Unicode True
SetCompressor /SOLID lzma

!ifndef STAGE_DIR
  !error "Pass /DSTAGE_DIR=<relocatable bundle directory>"
!endif
!ifndef OUTPUT_DIR
  !define OUTPUT_DIR "."
!endif
!ifndef PRODUCT_VERSION
  !define PRODUCT_VERSION "1.1.0"
!endif

!define PRODUCT "FoamCAD"
; The FoamCAD mark, staged by CMakeLists.txt from Resources/branding. The
; executable's own embedded icon is FoamCAD core (src/Main/icon.ico) and is
; not patched, so this is what gives shortcuts and Add/Remove Programs a
; FoamCAD identity. It matters most for the shortcuts: they target a .bat,
; which Windows would otherwise draw with the generic batch-file icon.
!define APP_ICON "$INSTDIR\Mod\FoamCAD\Resources\branding\foamcad.ico"
!define VERSION "${PRODUCT_VERSION}"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\FoamCAD"
Name "${PRODUCT} ${VERSION}"
OutFile "${OUTPUT_DIR}\FoamCAD-${VERSION}-Windows-x86_64.exe"

; UX-8 / BUG-761: a per-user install that never needs administrator rights:
; %LOCALAPPDATA%\Programs\FoamCAD, HKCU and the user's own Start menu and
; desktop. MultiUser.nsh in Standard mode points SHCTX at HKCU, so nothing
; below names a hive. BUG-1203: the earlier "Highest" level made the exe ask
; for highestAvailable, so Windows raised UAC for every administrator account,
; even for a silent per-user install; Standard asks for asInvoker.
!define MULTIUSER_EXECUTIONLEVEL Standard
!define MULTIUSER_MUI
!define MULTIUSER_INSTALLMODE_64_BIT 1
!define MULTIUSER_INSTALLMODE_INSTDIR "FoamCAD"
!define MULTIUSER_INSTALLMODE_INSTDIR_REGISTRY_KEY "Software\FoamCAD"
!define MULTIUSER_INSTALLMODE_INSTDIR_REGISTRY_VALUENAME "InstallDir"
!include "MUI2.nsh"
!include "MultiUser.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

; SetRegView is an instruction, valid only inside a function or section
; (makensis 3.12 rejects it at top level, BUG-1201), so both init functions
; select the 64-bit registry view before MultiUser reads the install mode.

; NSIS provides /S silent install/uninstall mode. The same staged bundle is
; used in interactive and silent runs; no network access happens at install.
; User data lives under $APPDATA\FoamCAD and is preserved by default. This
; installer removes only $INSTDIR. User-data purge is a separate explicitly
; confirmed lifecycle operation, never an uninstall side effect.
;
; Add/Remove Programs offers Modify and Repair. Both start a copy of this
; installer kept in $INSTDIR: /MODIFY opens the component list to add or drop
; the .foamcad/.FCStd associations and the update-check option, /REPAIR reinstalls the
; bundle over the existing folder without asking anything.

Var InstallerMode
Var CmdLineInstDir

!insertmacro MUI_PAGE_LICENSE "${STAGE_DIR}\LICENSES\LGPL-2.1.txt"
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenRepairing
!insertmacro MUI_PAGE_COMPONENTS
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenMaintaining
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  SetRegView 64
  ; BUG-1202: MULTIUSER_INIT overwrites $INSTDIR with the per-mode default, which
  ; silently ignored /D=<dir>. Keep the command-line folder and put it back.
  StrCpy $CmdLineInstDir $INSTDIR
  !insertmacro MULTIUSER_INIT
  StrCmp $CmdLineInstDir "" +2
    StrCpy $INSTDIR $CmdLineInstDir
  StrCpy $InstallerMode ""
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/MODIFY" $1
  ${IfNot} ${Errors}
    StrCpy $InstallerMode "modify"
  ${EndIf}
  ClearErrors
  ${GetOptions} $0 "/REPAIR" $1
  ${IfNot} ${Errors}
    StrCpy $InstallerMode "repair"
  ${EndIf}
FunctionEnd

Function un.onInit
  SetRegView 64
  ; MULTIUSER_UNINIT also sets $INSTDIR from the InstallDir registry value,
  ; which names the most recent install, not necessarily this one. An
  ; uninstaller removes only the folder it was started from.
  StrCpy $CmdLineInstDir $INSTDIR
  !insertmacro MULTIUSER_UNINIT
  StrCpy $INSTDIR $CmdLineInstDir
FunctionEnd

Function SkipWhenRepairing
  StrCmp $InstallerMode "repair" 0 +2
    Abort
FunctionEnd

Function SkipWhenMaintaining
  StrCmp $InstallerMode "" +2
    Abort
FunctionEnd

Section "FoamCAD" SEC_MAIN
  SectionIn RO
  SetOverwrite on
  SetOutPath "$INSTDIR"
  ; STAGE_DIR includes bundle-manifest.json. Runtime verification and the
  ; lifecycle service reject mutation when its recorded hashes do not match.
  File /r "${STAGE_DIR}\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CopyFiles /SILENT "$EXEPATH" "$INSTDIR\FoamCAD-Setup.exe"
  WriteRegStr SHCTX "Software\FoamCAD" "InstallDir" "$INSTDIR"
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "DisplayName" "FoamCAD"
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "Publisher" "FoamCAD contributors"
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "DisplayIcon" "${APP_ICON}"
  WriteRegDWORD SHCTX "${UNINSTALL_KEY}" "NoModify" 0
  WriteRegDWORD SHCTX "${UNINSTALL_KEY}" "NoRepair" 0
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "ModifyPath" '"$INSTDIR\FoamCAD-Setup.exe" /MODIFY'
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "RepairPath" '"$INSTDIR\FoamCAD-Setup.exe" /REPAIR'
  WriteRegStr SHCTX "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  CreateDirectory "$SMPROGRAMS\FoamCAD"
  CreateShortcut "$SMPROGRAMS\FoamCAD\FoamCAD.lnk" "$INSTDIR\bin\foamcad.bat" "" "${APP_ICON}" 0
  CreateShortcut "$DESKTOP\FoamCAD.lnk" "$INSTDIR\bin\foamcad.bat" "" "${APP_ICON}" 0
SectionEnd

Section "Open .foamcad and .FCStd files with FoamCAD" SEC_ASSOC
  ; BUG-4469: remember another program's default for the extension (a per-user
  ; FreeCAD association of .FCStd) so the uninstall can put it back. A Repair or
  ; Modify finds FoamCAD's own default and keeps the value remembered first.
  ReadRegStr $0 SHCTX "Software\Classes\.FCStd" ""
  ${If} $0 != ""
  ${AndIf} $0 != "FoamCAD.Document"
    WriteRegStr SHCTX "Software\FoamCAD" "PreviousFCStdClass" $0
  ${EndIf}
  ReadRegStr $0 SHCTX "Software\Classes\.foamcad" ""
  ${If} $0 != ""
  ${AndIf} $0 != "FoamCAD.Document"
    WriteRegStr SHCTX "Software\FoamCAD" "PreviousFoamcadClass" $0
  ${EndIf}
  WriteRegStr SHCTX "Software\Classes\.foamcad" "" "FoamCAD.Document"
  WriteRegStr SHCTX "Software\Classes\.FCStd" "" "FoamCAD.Document"
  ; Windows 10/11 keep the user's chosen default for an extension another
  ; program already handles (a FreeCAD install owns .FCStd machine-wide), and
  ; only the user can change it. OpenWithProgids lists FoamCAD under Open with.
  WriteRegStr SHCTX "Software\Classes\.foamcad\OpenWithProgids" "FoamCAD.Document" ""
  WriteRegStr SHCTX "Software\Classes\.FCStd\OpenWithProgids" "FoamCAD.Document" ""
  WriteRegStr SHCTX "Software\Classes\FoamCAD.Document" "" "FoamCAD document"
  WriteRegStr SHCTX "Software\Classes\FoamCAD.Document\DefaultIcon" "" "${APP_ICON}"
  WriteRegStr SHCTX "Software\Classes\FoamCAD.Document\shell\open\command" "" '"$INSTDIR\bin\foamcad.bat" "%1"'
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
SectionEnd

; Off unless ticked. It only records the choice (UpdateCheck); FoamCAD itself
; contacts a server only when the user also gives an update feed address and
; picks Help > Check for Updates. Nothing is downloaded by this installer.
Section /o "Allow Help > Check for Updates (off by default)" SEC_UPDATE
  WriteRegDWORD SHCTX "Software\FoamCAD" "UpdateCheck" 1
SectionEnd

Section "Uninstall"
  Delete "$DESKTOP\FoamCAD.lnk"
  Delete "$SMPROGRAMS\FoamCAD\FoamCAD.lnk"
  RMDir "$SMPROGRAMS\FoamCAD"
  ; The associations go only if they are still ours.
  DeleteRegValue SHCTX "Software\Classes\.foamcad\OpenWithProgids" "FoamCAD.Document"
  DeleteRegKey /ifempty SHCTX "Software\Classes\.foamcad\OpenWithProgids"
  DeleteRegValue SHCTX "Software\Classes\.FCStd\OpenWithProgids" "FoamCAD.Document"
  DeleteRegKey /ifempty SHCTX "Software\Classes\.FCStd\OpenWithProgids"
  ; BUG-4469: a default that is still FoamCAD's goes back to the one the install
  ; replaced; with none, only FoamCAD's default goes and the key only if empty,
  ; so another program's OpenWithProgids entries under it stay.
  ReadRegStr $0 SHCTX "Software\Classes\.foamcad" ""
  ${If} $0 == "FoamCAD.Document"
    ReadRegStr $1 SHCTX "Software\FoamCAD" "PreviousFoamcadClass"
    ${If} $1 != ""
      WriteRegStr SHCTX "Software\Classes\.foamcad" "" $1
    ${Else}
      DeleteRegValue SHCTX "Software\Classes\.foamcad" ""
      DeleteRegKey /ifempty SHCTX "Software\Classes\.foamcad"
    ${EndIf}
  ${EndIf}
  ReadRegStr $0 SHCTX "Software\Classes\.FCStd" ""
  ${If} $0 == "FoamCAD.Document"
    ReadRegStr $1 SHCTX "Software\FoamCAD" "PreviousFCStdClass"
    ${If} $1 != ""
      WriteRegStr SHCTX "Software\Classes\.FCStd" "" $1
    ${Else}
      DeleteRegValue SHCTX "Software\Classes\.FCStd" ""
      DeleteRegKey /ifempty SHCTX "Software\Classes\.FCStd"
    ${EndIf}
  ${EndIf}
  DeleteRegKey SHCTX "Software\Classes\FoamCAD.Document"
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
  DeleteRegKey SHCTX "${UNINSTALL_KEY}"
  ; BUG-1200: Software\FoamCAD is shared with the application's own QSettings
  ; (HKCU\Software\FoamCAD\FoamCAD holds user preferences), so remove only the
  ; values this installer wrote and the key only if nothing else is left.
  DeleteRegValue SHCTX "Software\FoamCAD" "InstallDir"
  DeleteRegValue SHCTX "Software\FoamCAD" "InstallMode"
  DeleteRegValue SHCTX "Software\FoamCAD" "UpdateCheck"
  DeleteRegValue SHCTX "Software\FoamCAD" "PreviousFCStdClass"
  DeleteRegValue SHCTX "Software\FoamCAD" "PreviousFoamcadClass"
  DeleteRegKey /ifempty SHCTX "Software\FoamCAD"
  ; Deliberately preserve $APPDATA\FoamCAD, documents, recovery checkpoints,
  ; preferences, logs, and user extensions. See the lifecycle manager in
  ; lifecycle_windows.py for the separately confirmed purge operation.
  RMDir /r "$INSTDIR"
SectionEnd
