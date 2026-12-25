param(
    [string]$Document,
    [string]$Checkpoints,
    # Serve the MCP tools on a FoamCAD window (live-agent-recipes plan 2.6): the
    # running one's document, or a FoamCAD started here. Closing the MCP client
    # ends only this process; the window stays open.
    [switch]$Gui,
    # With several FoamCAD windows open, the one to attach to (BUG-072);
    # without it the launcher refuses rather than guessing.
    [int]$ProcessId,
    # BUG-2727, internal: the server started by -Gui runs this script again with -Gui -Resolve, after
    # it has answered the MCP handshake. It chooses or starts the FoamCAD window and prints the server
    # arguments that say which (one JSON array on stdout) instead of starting a server.
    [switch]$Resolve,
    # PLAN-023A: allow the input_pointer / input_keys / input_probe / ui_state tools (simulated GUI
    # input). Sets FOAMCAD_MCP_INPUT=1 for the server and a FoamCAD started here; a window already
    # running keeps the setting it was started with. Off by default.
    [switch]$AllowInput
)
$ErrorActionPreference = 'Stop'
$foamRepo = $PSScriptRoot
# BUG-4576: in a release folder (FoamCAD-<version>-win64.zip, unpacked) this script sits beside bin\ and
# Mod\ and runs the release's own Python; in a source checkout it uses the .pixi runtime and the build tree.
$foamPackaged = (Test-Path -LiteralPath (Join-Path $foamRepo 'bin\FoamCAD.exe')) -and
                (Test-Path -LiteralPath (Join-Path $foamRepo 'Mod\FoamCAD\Host\mcp_entry.py'))
if ($foamPackaged) {
    $foamPython = Join-Path $foamRepo 'bin\python.exe'
    $foamDlls = Join-Path $foamRepo 'bin'
    $foamBin = Join-Path $foamRepo 'bin'
    $foamModule = Join-Path $foamRepo 'Mod\FoamCAD'
} else {
    $foamPython = Join-Path $foamRepo '.pixi\envs\default\python.exe'
    $foamDlls = Join-Path $foamRepo '.pixi\envs\default\Library\bin'
    # BUG-239: a build outside <repo>\build\release (a clone's sibling build) is named
    # by FOAMCAD_BUILD_DIR, the build tree root that holds bin\ and Mod\.
    $foamBin = if ($env:FOAMCAD_BUILD_DIR) { Join-Path $env:FOAMCAD_BUILD_DIR 'bin' } else { Join-Path $foamRepo 'build\release\bin' }
    $foamModule = Join-Path $foamRepo 'src\Mod\FoamCAD'
}
$foamEntry = Join-Path $foamModule 'Host\mcp_entry.py'
foreach ($foamRequired in @($foamPython, $foamDlls, $foamBin, $foamEntry)) {
    if (-not (Test-Path -LiteralPath $foamRequired)) { throw "Missing FoamCAD runtime path: $foamRequired" }
}

function Start-FoamCADWindow([string]$SessionId, [string]$DocumentPath) {
    # The pixi runtime (CLAUDE.md section 4) and the one-time session id reach
    # the FoamCAD child only: set for Start-Process, restored straight after.
    $runtime = Join-Path $foamRepo '.pixi\envs\default'
    $plugins = Join-Path $runtime 'Library\lib\qt6\plugins'
    $names = @('PATH', 'PYTHONHOME', 'PYTHONPATH', 'PYTHONNOUSERSITE', 'QT_PLUGIN_PATH',
               'QT_QPA_PLATFORM_PLUGIN_PATH', 'FOAMCAD_AGENT_SESSION')
    $saved = @{}
    foreach ($name in $names) { $saved[$name] = [Environment]::GetEnvironmentVariable($name) }
    try {
        if ($foamPackaged) {
            # A release runs on its own files: nothing of a Python or Qt set up elsewhere may reach it.
            $env:PATH = "$foamBin;$foamOldPath"
            foreach ($name in @('PYTHONHOME', 'PYTHONPATH', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH')) {
                [Environment]::SetEnvironmentVariable($name, $null)
            }
        } else {
            $env:PATH = "$runtime;$runtime\Library\bin;$runtime\Scripts;$runtime\DLLs;$runtime\Library\mingw-w64\bin;$foamOldPath"
            $env:PYTHONHOME = $runtime
            $env:PYTHONPATH = $foamOldPythonPath
            $env:QT_PLUGIN_PATH = $plugins
            $env:QT_QPA_PLATFORM_PLUGIN_PATH = Join-Path $plugins 'platforms'
        }
        $env:PYTHONNOUSERSITE = '1'
        $env:FOAMCAD_AGENT_SESSION = $SessionId
        $exe = Join-Path $foamBin 'FoamCAD.exe'
        $commandLine = '"' + $exe + '"'
        if ($DocumentPath) { $commandLine += ' "' + $DocumentPath + '"' }
        # BUG-124: a child of a packaged app (Claude Desktop) shares its file-system
        # virtualization, so FoamCAD's profile, checkpoints and recovery files would
        # land in that app's private AppData copy. WMI starts it outside, as the
        # user's own FoamCAD; Start-Process only when WMI is unavailable.
        try {
            $environment = @(Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" })
            $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ EnvironmentVariables = [string[]]$environment }
            $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
                CommandLine = $commandLine; CurrentDirectory = $foamBin; ProcessStartupInformation = $startup }
            if ($created.ReturnValue -ne 0) { throw "Win32_Process.Create returned $($created.ReturnValue)" }
            return [int]$created.ProcessId
        } catch {
            [Console]::Error.WriteLine("[FoamCAD MCP] starting FoamCAD outside the client's container failed ($_); starting it directly")
            $start = @{ FilePath = $exe; WorkingDirectory = $foamBin; PassThru = $true }
            if ($DocumentPath) { $start.ArgumentList = '"' + $DocumentPath + '"' }
            return (Start-Process @start).Id
        }
    } finally {
        foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
    }
}

$foamOldPath = $env:PATH
$foamOldPythonPath = $env:PYTHONPATH
$foamOldNoUserSite = $env:PYTHONNOUSERSITE
$foamOldInput = $env:FOAMCAD_MCP_INPUT
try {
    if ($AllowInput) { $env:FOAMCAD_MCP_INPUT = '1' }
    $env:PATH = "$foamDlls;$(Split-Path -Parent $foamPython);$foamBin;$foamOldPath"
    $env:PYTHONPATH = $foamBin
    $env:PYTHONNOUSERSITE = '1'
    $foamArguments = @($foamEntry)
    # BUG-4804: name an argument the chosen route does not use (stderr: stdout belongs to the MCP protocol)
    if ($Gui -and $Checkpoints) {
        [Console]::Error.WriteLine('[FoamCAD MCP] -Checkpoints is not used with -Gui: the FoamCAD window keeps its own checkpoints')
    }
    if ($ProcessId -and -not $Gui) {
        [Console]::Error.WriteLine('[FoamCAD MCP] -ProcessId is only used with -Gui: add -Gui to attach to that window; this server works without one')
    }
    if ($Gui -and -not $Resolve) {
        # BUG-2727: nothing may run before the server that answers the MCP handshake (a client gives it
        # 30 s; on a cold machine the window chooser and the FoamCAD start below used it up). The server
        # runs them itself through -Resolve, with the environment this process started with.
        $env:FOAMCAD_LAUNCH_PATH = $foamOldPath
        $env:FOAMCAD_LAUNCH_PYTHONPATH = $foamOldPythonPath
        $foamArguments += @('--launcher', $PSCommandPath)
        if ($Document) { $foamArguments += @('--document', (Resolve-Path -LiteralPath $Document).Path) }
        if ($ProcessId) { $foamArguments += @('--launcher-pid', $ProcessId) }
    } elseif ($Gui) {
        # Stdout belongs to the MCP protocol: every message here goes to stderr.
        $foamDocumentPath = if ($Document) { (Resolve-Path -LiteralPath $Document).Path } else { '' }
        $foamChoiceArguments = @('-c', 'import sys; sys.path.insert(0, sys.argv.pop(1)); from foamcad.agent.app_endpoint import main; main()',
                                 $foamModule)
        if ($foamDocumentPath) { $foamChoiceArguments += @('--document', $foamDocumentPath) }
        if (Get-Process -Name 'FoamCAD' -ErrorAction SilentlyContinue) { $foamChoiceArguments += '--running' }
        if ($ProcessId) { $foamChoiceArguments += @('--pid', $ProcessId) }
        # BUG-830: a refusal, a helper failure or an empty answer must not end the process before the
        # MCP handshake ("Connection closed"); the server starts and every tool call names the cause.
        $foamChoice = $null
        try { $foamChoice = (& $foamPython @foamChoiceArguments) | ConvertFrom-Json } catch { $foamChoice = $null }
        $foamUnavailable = $null
        if (-not $foamChoice -or -not $foamChoice.action) {
            $foamUnavailable = 'the FoamCAD window chooser returned no answer'
        } elseif ($foamChoice.action -eq 'refuse') {
            $foamUnavailable = [string]$foamChoice.message
        }
        if ($foamUnavailable) {
            [Console]::Error.WriteLine("[FoamCAD MCP] $foamUnavailable")
            $foamArguments += @('--unavailable', $foamUnavailable)
        } elseif ($foamChoice.action -eq 'attach') {
            $foamSession = $foamChoice.session_id
        } elseif ($foamChoice.action -eq 'window') {
            # PLAN-032: no model is open in that window; the server opens none until a tool needs one
            [Console]::Error.WriteLine("[FoamCAD MCP] connected to FoamCAD window $($foamChoice.pid); no model is open in it")
            $foamArguments += @('--window-pid', $foamChoice.pid)
        } else {
            $foamSession = [guid]::NewGuid().ToString()
            $foamPid = Start-FoamCADWindow $foamSession $foamDocumentPath
            # BUG-125: the server answers the MCP handshake at once (a client gives
            # it seconds, a cold FoamCAD start can take minutes); its first tool
            # call waits for the session instead.
            $foamArguments += @('--session-wait', '600', '--session-pid', $foamPid)
        }
        if ($foamSession) {
            [Console]::Error.WriteLine("[FoamCAD MCP] attaching to live session $foamSession")
            $foamArguments += @('--session', $foamSession)
        }
        # PLAN-038 F-15-1: letters beyond ASCII as JSON escapes, whatever the code page of the console
        [regex]::Replace((ConvertTo-Json -Compress @($foamArguments | Select-Object -Skip 1 | ForEach-Object { [string]$_ })), '[^\x00-\x7F]', { '\u{0:x4}' -f [int][char]$args[0].Value })
        exit 0
    } else {
        if ($Document) {
            $foamDocumentPath = (Resolve-Path -LiteralPath $Document).Path
            $foamArguments += @('--document', $foamDocumentPath)
            if (-not $Checkpoints) { $Checkpoints = [IO.Path]::ChangeExtension($foamDocumentPath, '.workflow') + '\checkpoints' }
        }
        if ($Checkpoints) { $foamArguments += @('--checkpoints', [IO.Path]::GetFullPath($Checkpoints)) }
    }
    & $foamPython @foamArguments
    $foamExit = $LASTEXITCODE
} finally {
    $env:PATH = $foamOldPath
    $env:PYTHONPATH = $foamOldPythonPath
    $env:PYTHONNOUSERSITE = $foamOldNoUserSite
    $env:FOAMCAD_LAUNCH_PATH = $null
    $env:FOAMCAD_LAUNCH_PYTHONPATH = $null
    $env:FOAMCAD_MCP_INPUT = $foamOldInput
}
exit $foamExit
