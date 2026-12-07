param(
    [int]$InputDevice = -1,
    [int]$OutputDevice = -1,
    [double]$Threshold = 450,
    [double]$BargeInThreshold = 350,
    [ValidateRange(20,400)][int]$BargeInPrerollMs = 240,
    [ValidateSet('christmas','halloween','both')][string]$Holiday = 'both',
    [switch]$Devices,
    [switch]$Log,
    [switch]$Log20Turns,
    [switch]$Check,
    [switch]$SaveASRSamples,
    [string]$CardRoot = ''
)
$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$demoPython = Join-Path $demoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) { throw 'Missing independent Python environment. See README.md.' }
$env:PYTHONUTF8 = '1'
if ($Check) {
    $checkOutput = Join-Path $demoRoot ('reports\en-a1-038-' + [guid]::NewGuid().ToString('N'))
    $checkArgs = @('-B','-X','utf8',(Join-Path $demoRoot '..\transition-20261127\en-a1-038\verification-tools\verify_runtime_038.py'),'--output-dir',$checkOutput)
    if ($CardRoot) { $checkArgs += @('--card-root',$CardRoot) }
    Write-Output ('Check report: ' + $checkOutput)
    & $demoPython @checkArgs
    exit $LASTEXITCODE
}
if ($Devices) { & $demoPython -B -X utf8 (Join-Path $demoRoot 'demo.py') --devices; exit $LASTEXITCODE }
if (-not $CardRoot) {
    $activeCardPath = Join-Path $demoRoot 'ACTIVE_CARD.json'
    if (Test-Path -LiteralPath $activeCardPath) {
        $activeCard = Get-Content -LiteralPath $activeCardPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $knownCards = @{ 'EN-USER-TEST-010' = '../production_library/user-test-010'; 'EN-USER-TEST-011' = '../production_library/user-test-011' }
        if (-not $knownCards.ContainsKey($activeCard.content_version) -or $activeCard.ready_for_user_test -ne $true -or $activeCard.card_relative_to_english -ne $knownCards[$activeCard.content_version]) { throw 'Active card receipt invalid; use an explicitly verified -CardRoot.' }
        $CardRoot = Join-Path $demoRoot $activeCard.card_relative_to_english
    }
}
$demoArgs = @('-B','-X','utf8',(Join-Path $demoRoot 'holiday_app.py'),'--holiday',$Holiday)
if ($CardRoot) { $demoArgs += @('--card-root',$CardRoot) }
if ($InputDevice -ge 0) { $demoArgs += @('--input-device',"$InputDevice") }
if ($OutputDevice -ge 0) { $demoArgs += @('--output-device',"$OutputDevice") }
$demoArgs += @('--threshold',"$Threshold",'--bargein-threshold',"$BargeInThreshold",'--bargein-preroll-ms',"$BargeInPrerollMs")
if ($SaveASRSamples) { $demoArgs += @('--save-asr-samples') }
if ($Log -or $Log20Turns) { $demoArgs += @('--log',(Join-Path $demoRoot 'output\holiday-live-events.jsonl')) }
& $demoPython @demoArgs
exit $LASTEXITCODE
