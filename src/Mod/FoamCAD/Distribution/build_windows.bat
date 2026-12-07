@echo off
REM SPDX-License-Identifier: LGPL-2.1-or-later
REM
REM FoamCAD Windows build (Master Plan FC1 exit criterion 1, WP-A1).
REM
REM Dependencies come from pixi, pinned by the checked-in pixi.lock, which is
REM what makes the build reproducible (3.2: pin production work to an approved
REM stable baseline). Toolchain comes from the local MSVC install.
REM
REM Four environment facts this script exists to encode, all learned the hard
REM way and none obvious from the error they produce:
REM
REM   1. vcvars64.bat is required. Without it LIB lacks the MSVC CRT paths and
REM      the link of even a trivial test program dies with
REM      "LNK1104: cannot open file 'MSVCRTD.lib'", which reads like a missing
REM      dependency rather than a missing environment.
REM
REM   2. The Windows SDK bin must be on PATH for rc.exe and mt.exe. Without it
REM      CMake reports "RC Pass 1 ... no such file or directory".
REM
REM   3. Every cache must be redirected off C:. pixi and ccache both default to
REM      %LOCALAPPDATA%, and this workstation's C: drive is full. ccache's
REM      failure mode is the cruel one: "No space left on device" on a single
REM      compile, while the build marches on and dies later somewhere else.
REM
REM   4. `pixi run` exits 0 even when the ninja it wraps fails, so this script
REM      must verify the build's actual outcome rather than its exit code.
REM
REM   5. The pixi env's Library\bin must be on PATH so Qt's build tools can
REM      resolve their own DLLs. Without it, CMake's AUTOMOC test run fails
REM      with "Test run of moc executable failed" -- and the reason is nearly
REM      invisible: moc.exe cannot find Qt6Core.dll, so it exits 0 having
REM      printed nothing, which even `moc --version` reproduces. The error
REM      names AUTOMOC and a target, so it reads like a source or Qt-version
REM      problem rather than a PATH one. PIXI_BIN below points at the Python
REM      distribution and does NOT supply these DLLs.
REM
REM Usage:  build_windows.bat [release|debug]

setlocal

set BUILD_TYPE=%1
if "%BUILD_TYPE%"=="" set BUILD_TYPE=release

REM %~dp0 ends with a separator, so four levels reach the repo root:
REM Distribution -> FoamCAD -> Mod -> src -> foamcad-src
set REPO_ROOT=%~dp0..\..\..\..
set SDK_VERSION=10.0.22621.0
set VCVARS=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat
set SDK_BIN=C:\Program Files (x86)\Windows Kits\10\bin\%SDK_VERSION%\x64
set PIXI_BIN=C:\Users\kiran\anaconda3\bin
REM Qt's moc/uic/rcc live here and need Qt6*.dll from the same tree (fact 5).
set QT_BIN=%REPO_ROOT%\.pixi\envs\default\Library\bin
REM Not %TEMP%: that is on C:, which is where this build keeps running out
REM of room in the first place.
set BUILD_LOG=N:\FoamCAD\foamcad_build_%BUILD_TYPE%.log
set BUILD_DIR=%REPO_ROOT%\build\%BUILD_TYPE%

REM Keep every multi-GB cache off C:. Both of these default to %LOCALAPPDATA%,
REM and this workstation's C: drive is full. ccache is the nastier of the two:
REM it fails a single compile with "No space left on device" while the build
REM keeps going, so the failure surfaces thousands of targets later as an
REM unrelated-looking link error.
set PIXI_CACHE_DIR=N:\FoamCAD\.pixi-cache
set RATTLER_CACHE_DIR=N:\FoamCAD\.pixi-cache
set CCACHE_DIR=N:\FoamCAD\.ccache

REM MSVC writes per-compile temporaries to %TEMP%, which is also on C:.
REM With C: nearly full those writes are the next thing to fail, and cl.exe
REM reports it as an unhelpful internal error rather than a disk problem.
set TMP=N:\FoamCAD\.buildtmp
set TEMP=N:\FoamCAD\.buildtmp
if not exist "N:\FoamCAD\.buildtmp" mkdir "N:\FoamCAD\.buildtmp"

if not exist "%VCVARS%" (
    echo ERROR: vcvars64.bat not found at "%VCVARS%"
    echo Install Visual Studio 2022 with the C++ workload, or edit VCVARS above.
    exit /b 1
)

echo === Setting up MSVC environment ===
call "%VCVARS%"
if errorlevel 1 (
    echo ERROR: vcvars64.bat failed
    exit /b 1
)

set PATH=%SDK_BIN%;%QT_BIN%;%PIXI_BIN%;%PATH%

where rc.exe >nul 2>&1
if errorlevel 1 (
    echo ERROR: rc.exe not on PATH. Check SDK_VERSION=%SDK_VERSION% is installed.
    exit /b 1
)

cd /d "%REPO_ROOT%"

echo === Installing pinned dependencies (pixi.lock) ===
call pixi install
if errorlevel 1 exit /b 1

echo === Configuring (%BUILD_TYPE%) ===
REM Same trap as the build step: `pixi run` exits 0 even when the cmake it
REM wraps fails, so verify CMake's own verdict and the generated build file.
call pixi run configure-%BUILD_TYPE% > "%BUILD_LOG%.configure" 2>&1
findstr /C:"Configuring incomplete" "%BUILD_LOG%.configure" >nul 2>&1
if not errorlevel 1 (
    echo ERROR: configure failed:
    findstr /C:"CMake Error" "%BUILD_LOG%.configure"
    exit /b 1
)
if not exist "%BUILD_DIR%\build.ninja" (
    echo ERROR: configure produced no build.ninja.
    exit /b 1
)

echo === Building (%BUILD_TYPE%) ===
REM `pixi run` exits 0 even when the wrapped ninja fails, so `if errorlevel 1`
REM here is worthless -- it previously reported BUILD OK for a build that
REM stopped at 4986/6753. Verify the outcome instead of trusting the exit code:
REM ninja's own failure marker in the log, and the binary actually existing.
call pixi run build-%BUILD_TYPE% > "%BUILD_LOG%" 2>&1
type "%BUILD_LOG%"

findstr /C:"ninja: build stopped" "%BUILD_LOG%" >nul 2>&1
if not errorlevel 1 (
    echo.
    echo ERROR: ninja stopped before completing. First failure:
    findstr /C:"FAILED:" "%BUILD_LOG%" 2>nul
    findstr /C:"No space left on device" "%BUILD_LOG%" >nul 2>&1
    if not errorlevel 1 (
        echo.
        echo   Cause: a cache ran out of disk. Check free space on the drive
        echo   holding CCACHE_DIR ^(%CCACHE_DIR%^) and PIXI_CACHE_DIR.
    )
    exit /b 1
)

if not exist "%BUILD_DIR%\bin\FoamCADCmd.exe" (
    echo ERROR: build reported no failure but FoamCADCmd.exe does not exist.
    exit /b 1
)

REM BUG-078: without these exports a hybrid-GPU laptop renders on the
REM integrated GPU even when a discrete one is present. The driver reads them
REM only from the executable (src/Main/MainGui.cpp); Test/test_gpu_selection.py
REM checks the export table itself.
for %%S in (NvOptimusEnablement AmdPowerXpressRequestHighPerformance) do (
    findstr /M /C:"%%S" "%BUILD_DIR%in\FoamCAD.exe" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: FoamCAD.exe does not export %%S; it would render on the integrated GPU.
        exit /b 1
    )
)

echo === BUILD OK ===
echo Binaries: %REPO_ROOT%\build\%BUILD_TYPE%\bin

REM A build tree is not a runnable FoamCAD: the modules (Part, Sketcher,
REM FoamCAD, ...) only land under Mod/ at install time, so an uninstalled
REM binary starts but cannot create a Part::Box. FC1 exit criterion 1 wants a
REM build that produces something usable, so install by default.
echo === Installing (%BUILD_TYPE%) ===
call pixi run install-%BUILD_TYPE% > "%BUILD_LOG%.install" 2>&1
findstr /C:"CMake Error" "%BUILD_LOG%.install" >nul 2>&1
if not errorlevel 1 (
    echo ERROR: install failed:
    findstr /C:"CMake Error" "%BUILD_LOG%.install"
    exit /b 1
)

echo === INSTALL OK ===
exit /b 0
