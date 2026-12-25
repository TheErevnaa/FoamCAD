# Launch the local developer build with its pinned runtime. No machine-wide changes.
[CmdletBinding()]
param(
    # BUG-5085: every plain argument is a file or option for FoamCAD. Without this the second model of two
    # (two files dropped on Launch-FoamCAD.bat) was taken as -LogPath and had the launch log written into it.
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$FoamCADArguments = @('--write-log'),
    [switch]$NewInstance,
    [string]$LogPath
)
$ErrorActionPreference = 'Stop'
$foamRepository = $PSScriptRoot
$foamRuntime = Join-Path $foamRepository '.pixi/envs/default'
$foamExecutable = Join-Path $foamRepository 'build/release/bin/FoamCAD.exe'
$foamRuntimeBin = Join-Path $foamRuntime 'Library/bin'
$foamPlugins = Join-Path $foamRuntime 'Library/lib/qt6/plugins'
if (-not $LogPath) {
    $LogPath = Join-Path $foamRepository 'build/release/bin/launch.log'
}

function Write-LaunchLog([string]$message) {
    $timestamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss.fff")
    $entry = "[$timestamp] $message"
    Write-Output $entry
    try {
        Add-Content -LiteralPath $LogPath -Value $entry -ErrorAction SilentlyContinue
    } catch {}
}

Write-LaunchLog "Launch requested for FoamCAD. Arguments: $($FoamCADArguments -join ' ')"

# Check for existing instance (LIVE-004: focus existing instance instead of duplicate)
if (-not $NewInstance -and -not $env:EREVNAA_TAB_ID) {  # BUG-4907: a tab of Erevnaa.AI is always its own window
    $existing = Get-Process -Name 'FoamCAD' -ErrorAction SilentlyContinue | Where-Object {
        try {
            $_.MainModule.FileName -eq (Resolve-Path $foamExecutable).Path
        } catch {
            $true
        }
    } | Select-Object -First 1

    if ($existing) {
        Write-LaunchLog "Existing FoamCAD process found (PID: $($existing.Id)). Focusing window..."
        try {
            Add-Type -TypeDefinition @"
                using System;
                using System.Runtime.InteropServices;
                public class WindowFocus {
                    [DllImport("user32.dll")]
                    [return: MarshalAs(UnmanagedType.Bool)]
                    public static extern bool SetForegroundWindow(IntPtr hWnd);
                    [DllImport("user32.dll")]
                    [return: MarshalAs(UnmanagedType.Bool)]
                    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
                }
"@ -ErrorAction SilentlyContinue
            if ($existing.MainWindowHandle -ne [IntPtr]::Zero) {
                [WindowFocus]::ShowWindow($existing.MainWindowHandle, 9) | Out-Null
                [WindowFocus]::SetForegroundWindow($existing.MainWindowHandle) | Out-Null
            }
        } catch {
            Write-LaunchLog "Could not bring window to foreground: $_"
        }
        Write-LaunchLog "Focused existing instance PID $($existing.Id). Use -NewInstance to force a new instance."
        # BUG-3576: say it where the caller sees it, not only in the launch log
        Write-Host "FoamCAD is already running (PID $($existing.Id)); its window was brought to the front and no new window was started. Use -NewInstance for a separate window."
        return
    }
}

foreach ($foamRequired in @($foamExecutable, (Join-Path $foamRuntimeBin 'Qt6Widgets.dll'),
                            (Join-Path $foamPlugins 'platforms/qwindows.dll'))) {
    if (-not (Test-Path -LiteralPath $foamRequired)) {
        $msg = "Missing FoamCAD runtime dependency: $foamRequired. Restore the project's Pixi environment first."
        Write-LaunchLog "FATAL: $msg"
        throw $msg
    }
}

$foamBin = Split-Path $foamExecutable
$foamPreviousPath = $env:PATH
$foamPreviousPlugins = $env:QT_PLUGIN_PATH
$foamPreviousPlatform = $env:QT_QPA_PLATFORM_PLUGIN_PATH
$foamPreviousUserSite = $env:PYTHONNOUSERSITE
$foamPreviousPythonHome = $env:PYTHONHOME
$foamPreviousPythonPath = $env:PYTHONPATH

try {
    $env:PATH = "$foamBin;$foamRuntimeBin;$foamRuntime;$(Join-Path $foamRuntime 'Scripts');$foamPreviousPath"
    $env:PYTHONHOME = $foamRuntime
    $env:PYTHONPATH = "$foamBin;$(Join-Path $foamRepository 'src/Mod/FoamCAD');$(Join-Path $foamRuntime 'Lib/site-packages')"
    $env:QT_PLUGIN_PATH = $foamPlugins
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = Join-Path $foamPlugins 'platforms'
    $env:PYTHONNOUSERSITE = '1'

    # Start-Process joins its array without quoting, so preserve spaces in model paths.
    $foamQuotedArguments = foreach ($foamArgument in $FoamCADArguments) {
        $foamEscaped = $foamArgument -replace '(\\*)"', '$1$1\"'
        $foamEscaped = $foamEscaped -replace '(\\+)$', '$1$1'
        '"' + $foamEscaped + '"'
    }

    $foamProcess = Start-Process -FilePath $foamExecutable -ArgumentList ($foamQuotedArguments -join ' ') -WorkingDirectory $foamBin -PassThru
    Write-LaunchLog "FoamCAD started successfully as PID $($foamProcess.Id) using runtime $foamRuntime"
} catch {
    Write-LaunchLog "ERROR during launch: $_"
    throw
} finally {
    $env:PATH = $foamPreviousPath
    $env:PYTHONHOME = $foamPreviousPythonHome
    $env:PYTHONPATH = $foamPreviousPythonPath
    $env:QT_PLUGIN_PATH = $foamPreviousPlugins
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = $foamPreviousPlatform
    $env:PYTHONNOUSERSITE = $foamPreviousUserSite
}
