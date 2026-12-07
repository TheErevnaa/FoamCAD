# Build with the same pinned runtime used by Launch-FoamCAD.ps1.
[CmdletBinding()]
param(
    [string[]]$Targets = @('FoamCADMain', 'FoamCAD'),
    [ValidateRange(1, 64)][int]$Jobs = 4,
    [string]$BuildDirectory = (Join-Path $PSScriptRoot 'build/release'),
    [switch]$Configure,
    [switch]$Fresh,
    [string]$InstallPrefix = ''
)
$ErrorActionPreference = 'Stop'
$foamVsWhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
if (-not (Test-Path -LiteralPath $foamVsWhere)) { throw 'Visual Studio Build Tools are required.' }
$foamVsRoot = & $foamVsWhere -latest -prerelease -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $foamVsRoot) { throw 'No Visual Studio C++ toolchain was found.' }
& (Join-Path $foamVsRoot 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
$foamRuntime = Join-Path $PSScriptRoot '.pixi/envs/default'
$env:PATH = "$foamRuntime/Library/bin;$foamRuntime;$env:PATH"
$env:PYTHONNOUSERSITE = '1'
$env:CONDA_PREFIX = $foamRuntime
# Avoid an inherited CC=clang combined with the VS C++ compiler. The pinned
# Windows dependencies and this developer build use the MSVC ABI/toolchain.
$env:CC = 'cl.exe'
$env:CXX = 'cl.exe'
$foamCmake = Join-Path $foamRuntime 'Library/bin/cmake.exe'
$foamBuildPath = [IO.Path]::GetFullPath($BuildDirectory)
if ($Fresh -and (Test-Path -LiteralPath $foamBuildPath)) {
    if (Get-ChildItem -LiteralPath $foamBuildPath -Force | Select-Object -First 1) {
        throw "Fresh qualification requires an empty output directory: $foamBuildPath. Existing outputs are never deleted."
    }
}
if ($Configure -or $Fresh -or -not (Test-Path -LiteralPath (Join-Path $foamBuildPath 'CMakeCache.txt'))) {
    $foamConfigureArgs = @('--preset', 'conda-windows-release', '-S', $PSScriptRoot, '-B', $foamBuildPath,
        '-DCMAKE_GENERATOR_PLATFORM=', '-DCMAKE_GENERATOR_TOOLSET=', '-DBUILD_FOAMCAD=ON',
        '-DFOAMCAD_PROFILE=standard', '-DFOAMCAD_DEVELOPER_BUILD=ON',
        "-DCMAKE_JOB_POOLS=compile_jobs=$Jobs;link_jobs=2")
    if ($Fresh) {
        $env:CCACHE_DISABLE = '1'
        $foamConfigureArgs += '-DFOAMCAD_USE_CCACHE=OFF'
    }
    if ($InstallPrefix) { $foamConfigureArgs += "-DCMAKE_INSTALL_PREFIX=$([IO.Path]::GetFullPath($InstallPrefix))" }
    Push-Location -LiteralPath $PSScriptRoot
    try { & $foamCmake @foamConfigureArgs } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
& $foamCmake --build $foamBuildPath --target @Targets --parallel $Jobs
exit $LASTEXITCODE

