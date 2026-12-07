param(
    [int]$InputDevice = -1,
    [int]$OutputDevice = -1,
    [double]$Threshold = 450,
    [switch]$Devices,
    [switch]$Log20Turns
)
$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$demoPython = Join-Path $demoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) { throw 'Missing independent Python environment. See README.md.' }
$env:PYTHONUTF8 = '1'
$demoArgs = @('-B','-X','utf8',(Join-Path $demoRoot 'demo.py'))
if ($Devices) { $demoArgs += '--devices' }
if ($InputDevice -ge 0) { $demoArgs += @('--input-device',"$InputDevice") }
if ($OutputDevice -ge 0) { $demoArgs += @('--output-device',"$OutputDevice") }
$demoArgs += @('--threshold',"$Threshold")
if ($Log20Turns) { $demoArgs += @('--log',(Join-Path $demoRoot 'output\live-user-turns.jsonl')) }
& $demoPython @demoArgs
exit $LASTEXITCODE
