param(
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [switch]$Models
)
$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$outputPath = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $outputPath) { throw 'Choose a new output directory to preserve earlier evidence.' }
New-Item -ItemType Directory -Path $outputPath | Out-Null
$savedEnvironment = @{}
foreach ($key in @('PATH','PYTHONPATH','PYTHONNOUSERSITE','QT_QPA_PLATFORM','QT_PLUGIN_PATH','QT_QPA_PLATFORM_PLUGIN_PATH')) {
    $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
try {
    $env:PATH = "$repoRoot/build/release/bin;$repoRoot/.pixi/envs/default/Library/bin;$env:PATH"
    $env:PYTHONPATH = "$repoRoot/build/release/bin;$repoRoot/src/Mod/FoamCAD"
    $env:PYTHONNOUSERSITE = '1'
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:QT_PLUGIN_PATH = "$repoRoot/.pixi/envs/default/Library/lib/qt6/plugins"
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = "$env:QT_PLUGIN_PATH/platforms"
    $pythonPath = "$repoRoot/.pixi/envs/default/python.exe"
    $suites = @('test_execution_native','test_workflow_native','test_workflow_harness',
        'options_offscreen_check','test_discard_empty_native','test_primitive_placement_native',
        'test_geometry_preview','test_history_observer_native','test_history_observer',
        'test_layout_context','test_recovery_store_saved_source','test_gui_shell',
        'test_input_context','test_sketch_on_face','test_agent',
        'test_pull_result_native','test_manipulator_offscreen','test_direct_gui_commands','test_drag')
    $records = @()
    foreach ($suite in $suites) {
        $started = Get-Date
        $log = Join-Path $outputPath "$suite.log"
        & $pythonPath "$repoRoot/src/Mod/FoamCAD/Test/$suite.py" *> $log
        $exitCode = $LASTEXITCODE
        $testOutput = Get-Content -LiteralPath $log -Raw
        if ($exitCode -eq 0 -and $testOutput -notmatch 'Ran [1-9][0-9]* tests?') {
            $exitCode = 2
            Add-Content -LiteralPath $log -Value 'QA runner: no executed unittest cases were reported.'
        }
        $records += [pscustomobject]@{ suite=$suite; exit_code=$exitCode; seconds=((Get-Date)-$started).TotalSeconds; log=$log }
        $records | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $outputPath 'tests.json')
        Write-Output "$suite : exit $exitCode"
    }
    if ($Models) {
        & $pythonPath "$repoRoot/src/Mod/FoamCAD/Test/run_plan_qualification.py" (Join-Path $outputPath 'models') *> (Join-Path $outputPath 'models.log')
        $records += [pscustomobject]@{ suite='models'; exit_code=$LASTEXITCODE }
        & $pythonPath "$repoRoot/src/Mod/FoamCAD/Test/mcp_plan_check.py" (Join-Path $outputPath 'mcp-six-models') *> (Join-Path $outputPath 'mcp-models.log')
        $records += [pscustomobject]@{ suite='mcp-models'; exit_code=$LASTEXITCODE }
        & $pythonPath "$repoRoot/src/Mod/FoamCAD/Test/human_edit_plan_check.py" $outputPath *> (Join-Path $outputPath 'human-edit-models.log')
        $records += [pscustomobject]@{ suite='human-edit-models'; exit_code=$LASTEXITCODE }
        $records | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $outputPath 'tests.json')
    }
    if ($records | Where-Object exit_code -ne 0) { exit 1 }
}
finally {
    foreach ($key in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
}
