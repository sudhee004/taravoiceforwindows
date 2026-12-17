# No live media, account, browser or user windows. Opt-in vision checks use generated data.
[CmdletBinding()]
param([switch]$Vision,[switch]$Speech)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$gui = Join-Path $root '.tara-runtime\Scripts\python.exe'
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$settings = @{
    TMP=(Join-Path $root '.tmp')
    TEMP=(Join-Path $root '.tmp')
    QT_QPA_PLATFORM='offscreen'
    TARA_TEST_WHISPER=[int]$Speech.IsPresent
    TARA_TEST_NATIVE_FAKE='1'
    TARA_TEST_VISION=[int]$Vision.IsPresent
    TARA_TEST_VISION_HUB=[int]$Vision.IsPresent
    TARA_TEST_SYNTHETIC_VISION=[int]$Vision.IsPresent
}
$saved = @{}
Push-Location -LiteralPath (Join-Path $root 'Tara\app')
try {
    foreach ($key in $settings.Keys) {
        $saved[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
        [Environment]::SetEnvironmentVariable($key,$settings[$key],'Process')
    }
    & $python -E -B -m unittest discover -s ..\tests -p 'test_*.py' -v
    if ($LASTEXITCODE -ne 0) { throw 'Unit and integration checks failed.' }
    foreach ($script in @('panel_smoke.py','check_fragments.py','layout_panel_smoke.py','voice_panel_smoke.py','orb_states_smoke.py')) {
        & $gui -E -B -c "exec(open('../tests/$script',encoding='utf8').read())"
        if ($LASTEXITCODE -ne 0){throw "Offscreen check failed for $script"}
    }
    & $python -I -B ..\tests\check_calendar.py
    if ($LASTEXITCODE -ne 0){throw 'Calendar fixture failed.'}
    foreach ($script in @('controls.ps1','inspect_window.ps1')) {
        & $ps -NoProfile -NonInteractive -File ".\$script" -Action SelfTest
        if ($LASTEXITCODE -ne 0) {throw "Adapter checks failed for $script"}
    }
    foreach ($mode in @('SelfTest','AudioTest','LayoutTest','StreamTest','PayloadTest','BoundaryTest','ContinuousTest')) {
        & $ps -NoProfile -NonInteractive -File .\recognize.ps1 -Mode $mode
        if ($LASTEXITCODE -ne 0){throw "Speech check failed in $mode"}
    }
    & $ps -NoProfile -NonInteractive -File ..\tests\gain_test.ps1
    if ($LASTEXITCODE -ne 0){throw 'Offline software gain check failed.'}
    & $ps -NoProfile -NonInteractive -File .\recognize.ps1 -Mode StreamTest -Boost -SecondEar
    if ($LASTEXITCODE -ne 0){throw 'Boosted speech checks failed.'}
    & $ps -NoProfile -NonInteractive -File .\recognize.ps1 -Mode StreamTest -Direct -Continuous -Boost -SecondEar
    if ($LASTEXITCODE -ne 0){throw 'Continuous stream checks failed.'}
    Write-Output 'Tara checks complete. No live microphone, screen input or account operation.'
} finally {
    Pop-Location
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key,$saved[$key],'Process')
    }
}
