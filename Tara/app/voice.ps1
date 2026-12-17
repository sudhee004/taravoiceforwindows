# Windows PowerShell 5.1. JSON Lines on stdout. No desktop actions or audio files.
param(
    [ValidateSet('SelfTest', 'Listen')][string]$Mode = 'SelfTest',
    [ValidateRange(1, 86400)][int]$ListenSeconds = 3600
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$engine = $null
$subscribed = $false
$code = 0

function Write-TaraEvent([hashtable]$Fields) {
    [Console]::WriteLine(($Fields | ConvertTo-Json -Compress))
    [Console]::Out.Flush()
}

function New-TaraGrammar([string[]]$Phrases, [bool]$WithRequest = $false) {
    $builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture = $engine.RecognizerInfo.Culture
    $builder.Append([System.Speech.Recognition.Choices]::new($Phrases))
    if ($WithRequest) { $builder.AppendDictation() }
    return [System.Speech.Recognition.Grammar]::new($builder)
}

try {
    Add-Type -AssemblyName System.Speech
    $english = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
        Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' } |
        Select-Object -First 1
    if (!$english) { throw 'An offline English desktop speech recognizer is required.' }
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($english)
    $engine.SetInputToNull()
    $wake = New-TaraGrammar @('hey tara')
    $engine.LoadGrammar($wake)

    if ($Mode -eq 'SelfTest') {
        # Text emulation verifies the installed recognizer and grammar, not audio quality.
        $match = $engine.EmulateRecognize('hey tara')
        if (!$match -or $match.Text -ne 'hey tara') { throw 'Wake grammar test failed.' }
        Write-TaraEvent @{event='selftest'; ok=$true; method='text-emulation'}
    } else {
        $controls = New-TaraGrammar @('stop', 'cancel', 'go to sleep', 'stop listening')
        $dictation = [System.Speech.Recognition.DictationGrammar]::new()
        $engine.LoadGrammar($controls)
        $engine.LoadGrammar($dictation)
        # Support a single utterance as well as a separate wake phrase, where available.
        $combined = $false
        try {
            $engine.LoadGrammar((New-TaraGrammar @('hey tara') $true))
            $combined = $true
        } catch { $combined = $false }
        $engine.InitialSilenceTimeout = [TimeSpan]::FromSeconds(2)
        $engine.BabbleTimeout = [TimeSpan]::FromSeconds(4)
        $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(400)
        $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(750)
        Register-ObjectEvent -InputObject $engine -EventName RecognizeCompleted -SourceIdentifier TaraSpeechDone | Out-Null
        $subscribed = $true
        $engine.SetInputToDefaultAudioDevice()
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $activeUntil = 0
        Write-TaraEvent @{event='ready'; language=$english.Culture.Name; combined=$combined}
        while ($clock.Elapsed.TotalSeconds -lt $ListenSeconds) {
            if ($activeUntil -gt 0 -and $clock.Elapsed.TotalSeconds -ge $activeUntil) {
                $activeUntil = 0
                Write-TaraEvent @{event='sleep'}
            }
            $active = $activeUntil -gt 0
            $dictation.Enabled = $active
            $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Single)
            $remaining = $ListenSeconds - $clock.Elapsed.TotalSeconds
            $limit = [int][Math]::Ceiling([Math]::Min(20.0, $remaining))
            if ($limit -lt 1) { break }
            $done = Wait-Event -SourceIdentifier TaraSpeechDone -Timeout $limit
            if (!$done) {
                $engine.RecognizeAsyncCancel()
                if ($clock.Elapsed.TotalSeconds -ge $ListenSeconds) { break }
                throw 'Speech recognition timed out. Please restart listening.'
            }
            $result = $done.SourceEventArgs
            Remove-Event -EventIdentifier $done.EventIdentifier
            if ($result.Error) { throw $result.Error }
            $heard = $result.Result
            if (!$heard -or $result.Cancelled) { continue }
            $text = $heard.Text.Trim()
            if ($text -match '^hey\s+tara\b[,.:!?\s-]*') {
                if ($heard.Confidence -lt 0.65) { continue }
                $text = $text.Substring($Matches[0].Length).Trim()
                $activeUntil = $clock.Elapsed.TotalSeconds + 30
                Write-TaraEvent @{event='wake'}
                if (!$text) { continue }
            } elseif ($heard.Grammar -ne $controls -and (!$active -or $clock.Elapsed.TotalSeconds -ge $activeUntil)) {
                continue
            }
            if ($text -match '^(stop|cancel|go to sleep|stop listening)[.!?]*$') {
                $activeUntil = 0
                Write-TaraEvent @{event='stop'}
                Write-TaraEvent @{event='sleep'}
                if ($text -match '^stop listening') { break }
            } elseif ($heard.Confidence -ge 0.55 -and $text) {
                $activeUntil = $clock.Elapsed.TotalSeconds + 30
                Write-TaraEvent @{event='request'; text=$text}
            }
        }
    }
} catch {
    $code = 1
    if ($Mode -eq 'SelfTest') {
        $reason = $_.Exception.Message -replace '[^ -~]', '?'
        Write-TaraEvent @{event='selftest'; ok=$false; message=$reason}
    } else {
        Write-TaraEvent @{event='error'; message=$_.Exception.Message}
    }
} finally {
    if ($subscribed) { Unregister-Event -SourceIdentifier TaraSpeechDone -ErrorAction SilentlyContinue }
    if ($engine) {
        try { $engine.RecognizeAsyncCancel() } catch {}
        $engine.Dispose()
    }
}
exit $code
