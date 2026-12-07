param(
    [int]$InputDevice = -1,
    [int]$OutputDevice = -1,
    [double]$Threshold = 450,
    [ValidateSet('christmas','halloween')][string]$Holiday = 'christmas',
    [switch]$Devices,
    [switch]$Log,
    [switch]$Log20Turns,
    [switch]$Check,
    [string]$CardRoot = ''
)
$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$demoPython = Join-Path $demoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) { throw 'Missing independent Python environment. See README.md.' }
$env:PYTHONUTF8 = '1'
if ($Check) {
    $checkOutput = Join-Path $demoRoot ('reports\en-prototype-001-' + [guid]::NewGuid().ToString('N'))
    & $demoPython -B -X utf8 (Join-Path $demoRoot '..\production_library\verify_prototype_001.py') --output-dir $checkOutput
    exit $LASTEXITCODE
}
if ($Devices) { & $demoPython -B -X utf8 (Join-Path $demoRoot 'demo.py') --devices; exit $LASTEXITCODE }
$demoArgs = @('-B','-X','utf8',(Join-Path $demoRoot 'holiday_app.py'),'--holiday',$Holiday)
if ($CardRoot) { $demoArgs += @('--card-root',$CardRoot) }
if ($InputDevice -ge 0) { $demoArgs += @('--input-device',"$InputDevice") }
if ($OutputDevice -ge 0) { $demoArgs += @('--output-device',"$OutputDevice") }
$demoArgs += @('--threshold',"$Threshold")
if ($Log -or $Log20Turns) { $demoArgs += @('--log',(Join-Path $demoRoot 'output\holiday-live-events.jsonl')) }
& $demoPython @demoArgs
exit $LASTEXITCODE
