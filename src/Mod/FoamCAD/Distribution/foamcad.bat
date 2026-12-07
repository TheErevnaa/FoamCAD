@echo off
rem SPDX-License-Identifier: LGPL-2.1-or-later
rem
rem FoamCAD launcher (Master Plan FC1: "Launcher", "Logging").
rem
rem Exists for one reason: logging is off unless the binary is started with
rem --write-log, and FC1 lists Logging as a deliverable. The flag cannot be set
rem from Init.py -- the core builds its file logger during startup, before any
rem module is exec'd -- so the only place a default can live is whatever starts
rem the process. That is this file, and the shortcut an installer creates from
rem it.
rem
rem The log lands in the user directory, which branding.xml has already made
rem FoamCAD's own: %APPDATA%\FoamCAD\FoamCAD.log. Crash reports land beside it,
rem in %APPDATA%\FoamCAD\Diagnostics\ (see foamcad/support/diagnostics.py); a
rem report names the log, so the two are read together.
rem
rem Every argument is forwarded, so this is a drop-in replacement for calling
rem the executable directly. Pass --no-log to opt out.

setlocal enabledelayedexpansion
set "HERE=%~dp0"

rem A developer build is not a self-contained distribution. Its DLLs and Qt
rem plugins belong to the pinned Pixi runtime, not the system PATH. Scope this
rem environment to the launcher; do not alter the user's machine settings.
set "FOAMCAD_RUNTIME=%HERE%..\..\..\.pixi\envs\default"
if exist "%FOAMCAD_RUNTIME%\Library\bin\Qt6Core.dll" (
    set "PATH=%FOAMCAD_RUNTIME%\Library\bin;%FOAMCAD_RUNTIME%;%PATH%"
    set "QT_PLUGIN_PATH=%FOAMCAD_RUNTIME%\Library\lib\qt6\plugins"
    set "QT_QPA_PLATFORM_PLUGIN_PATH=%FOAMCAD_RUNTIME%\Library\lib\qt6\plugins\platforms"
    set "PYTHONNOUSERSITE=1"
)

rem The packaged executable is FoamCAD.exe (branding.xml sets ExeName). A build
rem tree still has upstream's name, because renaming is a packaging step -- so
rem accept either rather than only working after packaging.
set "EXE="
if exist "%HERE%FoamCAD.exe" set "EXE=%HERE%FoamCAD.exe"
if not defined EXE if exist "%HERE%FoamCAD.exe" set "EXE=%HERE%FoamCAD.exe"
if not defined EXE if exist "%HERE%bin\FoamCAD.exe" set "EXE=%HERE%bin\FoamCAD.exe"
if not defined EXE if exist "%HERE%bin\FoamCAD.exe" set "EXE=%HERE%bin\FoamCAD.exe"

if not defined EXE (
    echo [FoamCAD] cannot find the FoamCAD executable next to this launcher.
    echo [FoamCAD] looked in "%HERE%" and "%HERE%bin\".
    exit /b 9009
)

rem --no-log is ours, not FoamCAD's: strip it before forwarding, or the binary
rem rejects an option it has never heard of.
set "LOGFLAG=--write-log"
set "ARGS="
for %%A in (%*) do (
    if /i "%%~A"=="--no-log" (
        set "LOGFLAG="
    ) else (
        set "ARGS=!ARGS! %%A"
    )
)

rem FOAMCAD_LAUNCH_DRYRUN prints the command instead of running it. This exists
rem so the launcher can be tested: the thing it launches is a GUI-subsystem
rem binary that writes nothing to a console and waits for a human to close a
rem window, so "run it and look" is not a check anything can automate. Printing
rem the command is.
if defined FOAMCAD_LAUNCH_DRYRUN (
    echo %EXE% %LOGFLAG%!ARGS!
    exit /b 0
)

"%EXE%" %LOGFLAG%!ARGS!
exit /b %ERRORLEVEL%
