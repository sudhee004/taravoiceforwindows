# Windows PowerShell 5.1. Listen is the only mode that opens an input device.
param([string]$Mode = 'SelfTest', [int]$ListenSeconds = 86400, [switch]$Direct, [switch]$Continuous, [switch]$SecondEar, [switch]$Boost)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$engine = $null
$clock = [Diagnostics.Stopwatch]::StartNew()
$script:until = 0.0
$script:finishUntil = 0.0
$script:active = $false
$script:general = $null
$script:combined = $null
$script:common = $null
$wakeWords = @('Hey Tara', 'Hey Terra', 'Hi Tara', 'Hi Terra', 'Okay Tara', 'Okay Terra', 'Hello Tara', 'Hello Terra', 'Hey Taara')
$commands = @('open Notepad', 'open Chrome', 'open Google Chrome', 'open File Explorer',
    'next tab', 'previous tab', 'new tab', 'switch tabs', 'switch to the next tab',
    'switch to the previous tab', 'take a screenshot', 'open Downloads', 'open Documents',
    'read draft', 'save draft', 'cancel email', 'stop', 'cancel', 'go to sleep', 'stop listening',
    'show activity', 'hide activity', 'show diagnostics', 'hide diagnostics',
    'open Gmail', 'open G mail', 'open Gmail in Chrome', 'open G mail in Chrome',
    'open Gmail on Chrome', 'open my Gmail in Chrome', 'open Gmail in Google Chrome',
    'open Chrome and in that open Gmail', 'open Chrome and in that open G mail',
    'open Chrome and open Gmail', 'open Chrome and then open Gmail', 'open Chrome then open Gmail',
    'open Google Chrome and open Gmail', 'open Chrome and go to Gmail',
    'open email in Chrome', 'open my email in Chrome',
    'open Brave', 'open Brave browser', 'open WhatsApp', 'open Whats App', 'open ChatGPT', 'open Chat G P T',
    'open Edge', 'open Calculator', 'open Paint', 'restore layout', 'undo layout', 'restore previous layout',
    'show layouts', 'show window layouts', 'open layouts', 'split screen', 'put them side by side',
    'open Chrome Brave WhatsApp and ChatGPT', 'open Chrome Brave Whats App and Chat G P T',
    'open Chrome Brave WhatsApp and ChatGPT in a grid')
# Give the speech engine whole layout phrases so a short prefix like "open
# Chrome" need not terminate a multi-app command. Dictation is still available.
$layoutApps = @('Chrome','Brave','WhatsApp','ChatGPT','Notepad','Edge','File Explorer')
$commands += @(foreach ($first in $layoutApps) {
    foreach ($second in $layoutApps) {
        if ($first -eq $second) { continue }
        "split screen $first on the left and $second on the right"
        "put $first on the left and $second on the right"
        "open $first and $second side by side"
        "open $first and $second"
    }
})

function Write-TaraLine($Data) {
    [Console]::Out.WriteLine(($Data | ConvertTo-Json -Compress -Depth 5))
    [Console]::Out.Flush()
}

function Add-TaraGrammar([string]$Label,[string[]]$First,[string[]]$Second=@(),[switch]$Free,$Target=$engine) {
    $builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture = $Target.RecognizerInfo.Culture
    $builder.Append([System.Speech.Recognition.Choices]::new($First))
    if ($Second.Count) { $builder.Append([System.Speech.Recognition.Choices]::new($Second)) }
    if ($Free) { $builder.AppendDictation() }
    $grammar = [System.Speech.Recognition.Grammar]::new($builder)
    $grammar.Name = $Label
    if (!$Free) { $grammar.Priority = 10 }
    if ($Label -eq 'halt') { $grammar.Priority = 45 }
    $Target.LoadGrammar($grammar)
    return $grammar
}


# A short replay against a closed command list avoids waiting for the large
# model when Windows dictation took priority over a common command. This
# recognizer reads only completed utterances, never a microphone or a file.
$script:quickEngine = $null
$script:quickDisabled = $false
function Find-TaraQuickCommand($Result,[bool]$BeganActive,[switch]$Rejected) {
    if (!$SecondEar -or $script:quickDisabled -or !$BeganActive -or !$script:active -or
        (Test-TaraExpired $clock.Elapsed.TotalSeconds) -or !$Result) { return }
    $wave = $null
    try {
        if (!$Rejected -and ($Result.Grammar.Name -ne 'dictation' -or $Result.Confidence -gt 0.65)) { return }
        $protected = '(?i)\b(?:allow|approve|approval|authori[sz]e|confirm|accept|password|passcode|cancel|stop|send|remove|delete|never|not|instead|except|without|no)\b'
        if ($Result.Text -match $protected) { return }
        foreach ($alt in $Result.Alternates) { if ($alt.Text -match $protected) { return } }
        $audio = $Result.Audio
        if (!$audio -or $audio.Duration.TotalSeconds -lt 0.23 -or $audio.Duration.TotalSeconds -gt 5.5) { return }
        if ($null -eq $script:quickEngine) {
            $script:quickEngine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($engine.RecognizerInfo)
            $script:quickEngine.SetInputToNull()
            $quick = @('next tab','previous tab','open Notepad','open WhatsApp','open Chrome',
                'open Chrome and in that open Gmail','open Gmail in Chrome','open Gmail',
                'open Chrome and open Gmail','take a screenshot','show activity','hide activity')
            $null = Add-TaraGrammar 'common' $quick -Target $script:quickEngine
            $null = Add-TaraGrammar 'wake-command' $wakeWords $quick -Target $script:quickEngine
            $null = Add-TaraGrammar 'wake' $wakeWords -Target $script:quickEngine
        }
        $wave = [IO.MemoryStream]::new()
        $audio.WriteToWaveStream($wave)
        $wave.Position=0
        $script:quickEngine.SetInputToWaveStream($wave)
        $match = $script:quickEngine.Recognize([TimeSpan]::FromSeconds(2))
        if (!$match -or $match.Confidence -lt 0.72 -or !$match.Audio) { return }
        # Reject a partial match to a longer command including trailing speech.
        $trailing = $audio.Duration - $match.Audio.AudioPosition - $match.Audio.Duration
        if ($match.Audio.AudioPosition.TotalSeconds -gt 0.45 -or $trailing.TotalSeconds -gt 0.45) { return }
        if ($Rejected -and $Result.Grammar.Name -in @('common','wake-command') -and $match.Text -ne $Result.Text) { return }
        return $match
    } catch {
        # A secondary recognizer failure must not stop the primary listener.
        if ($script:quickEngine) { $script:quickEngine.Dispose(); $script:quickEngine=$null }
        $script:quickDisabled=$true
    } finally {
        if ($script:quickEngine) { try { $script:quickEngine.SetInputToNull() } catch {} }
        if ($wave) { $wave.Dispose() }
    }
}

function Set-TaraFollowup([bool]$On) {
    # Keep fixed commands loaded across the wake boundary. SAPI may already
    # have buffered the following words when the wake event reaches this
    # thread. Get-TaraEvents drops ALL unprefixed requests while asleep.
    # Free dictation remains off during standby.
    if ($null -ne $script:general -and $script:general.Enabled -ne $On) { $script:general.Enabled = $On }
    $script:active = $On
    $script:finishUntil = 0.0
    if ($On) { $script:until = $clock.Elapsed.TotalSeconds + 30.0 }
}

# Only a phrase already in progress may finish past the inactivity deadline.
# A new utterance cannot renew this grace. Approvals use the original deadline.
function Start-TaraUtterance([double]$At) {
    $script:finishUntil = 0.0
    if ($Continuous) { return $script:active }
    if (!$script:active -or $At -ge $script:until) { return $false }
    $script:finishUntil = $script:until + 8.0
    return $true
}

function Test-TaraExpired([double]$At) {
    # With continuous listening the 30s deadline limits spoken consent only.
    return (!$Continuous -and $script:active -and $At -ge $script:until -and $At -ge $script:finishUntil)
}

function Get-TaraEvents([string]$Words,[double]$Confidence,[string]$Source) {
    $phrase = ($Words -replace '\s+', ' ').Trim()
    $prefix = [regex]::Match($phrase, '(?i)^(?:hey|hi|hello|ok(?:ay)?)[, ]+(?:taara|tara|terra)\b[\s,.:!\-]*')
    $woke = $prefix.Success
    # Stopping is the only unprefixed control allowed from standby. It
    # cannot enable dictation, issue an action, or approve a pending prompt.
    if (!$script:active -and !$woke -and $Source -in @('halt','common') -and
        $phrase -in @('stop','cancel','stop Tara','Tara stop')) {
        return @{event='stop';standby=$true}
    }
    if (Test-TaraExpired $clock.Elapsed.TotalSeconds) {
        Set-TaraFollowup $false
        if (!$woke) {
            if ($phrase -in @('stop','cancel')) { return @{event='stop'} }
            return @{event='sleep'}
        }
    }
    if (!$script:active -and !$woke) { return }
    if ($woke) { $phrase = $phrase.Substring($prefix.Length).Trim() }
    $command = $phrase.TrimEnd([char[]]'.!? ')
    if ($script:active -and $command -in @('stop','cancel','stop Tara','Tara stop')) {
        if (!$Continuous) { Set-TaraFollowup $false }
        return @{event='stop';standby=(!$script:active)}
    }
    # The controller accepts several acknowledgement aliases. Only an
    # explicit, high-confidence standalone grammar match may grant consent.
    if ($command -match '^(?:(?:yes|tara) )?(?:allow|approve) once$' -and
        ($woke -or !$script:active -or $clock.Elapsed.TotalSeconds -ge $script:until -or $Source -ne 'common' -or $Confidence -lt 0.80 -or $command -ne 'allow once' -or $phrase -ne $command)) {
        return @{event='retry';message='Use Allow once in the panel or say cancel.'}
    }
    $threshold = if ($woke) { 0.52 } elseif ($Source -eq 'common') { 0.38 } else { 0.48 }
    if ($Confidence -lt $threshold) {
        $hint = if ($script:active) { 'Please repeat that request.' } else { 'Please say Hey Tara again.' }
        return @{event='retry'; message=$hint}
    }
    if ($command -in @('stop','cancel','go to sleep','stop listening')) {
        Set-TaraFollowup $false
        if ($command -eq 'stop listening') { return @{event='mute'} }
        if ($command -in @('stop','cancel')) { return @{event='stop'} }
        return @{event='sleep'}
    }
    Set-TaraFollowup $true
    if ($woke) { @{event='wake'} }
    if ($command) {
        if ($Source -in @('common','wake-command')) {
            $phrase = $command -replace '\bChat G P T\b','ChatGPT' -replace '\bWhats App\b','WhatsApp' -replace '\bG mail\b','Gmail'
        }
        @{event='request'; text=$phrase; source=$Source}
    }
}

function Initialize-TaraGain {
    if (!('Tara.Audio.GainStream' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'input_gain.cs')
    }
}

function New-TaraAudioFormat {
    return [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
}

# Test-only input. Pass synthetic samples through the same gain calculation
# without a device, then return a normal PCM WAV for SetInputToWaveStream.
function New-TaraBoostTestWave([byte[]]$Samples) {
    Initialize-TaraGain
    $gain = [Tara.Audio.GainStream]::FromPcm($Samples)
    $pcm = [IO.MemoryStream]::new()
    $wave = [IO.MemoryStream]::new()
    try {
        $gain.CopyTo($pcm)
        if (!$pcm.Length) { throw 'No synthetic gain output.' }
        $writer = [IO.BinaryWriter]::new($wave,[Text.Encoding]::ASCII,$true)
        try {
            $writer.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
            $writer.Write([int](36+$pcm.Length))
            $writer.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
            $writer.Write([int]16)
            $writer.Write([int16]1)
            $writer.Write([int16]1)
            $writer.Write([int]16000)
            $writer.Write([int]32000)
            $writer.Write([int16]2)
            $writer.Write([int16]16)
            $writer.Write([Text.Encoding]::ASCII.GetBytes('data'))
            $writer.Write([int]$pcm.Length)
            $writer.Write($pcm.ToArray())
        } finally { $writer.Dispose() }
        return [IO.MemoryStream]::new($wave.ToArray(),$false)
    } finally {
        $gain.Dispose()
        $wave.Dispose()
        $pcm.Dispose()
    }
}

function New-TaraSyntheticStream([string[]]$Phrase, [bool]$FullVolume=$false) {
    # Set the output before speaking. Only an in-memory PCM WAV is produced.
    $wave = [IO.MemoryStream]::new()
    $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $boostTest = $Boost -and $Mode -eq 'StreamTest'
        if ($boostTest) {
            # Simulate a quiet voice for the optional input-gain path.
            if (!$FullVolume) { $synth.Volume = 25 }
            $synth.SetOutputToAudioStream($wave,(New-TaraAudioFormat))
        }
        else { $synth.SetOutputToWaveStream($wave) }
        $voices = @($synth.GetInstalledVoices($engine.RecognizerInfo.Culture) | Where-Object { $_.Enabled })
        if (!$voices.Count) { throw 'No local synthesis voice matches the recognizer language.' }
        $synth.SelectVoice($voices[0].VoiceInfo.Name)
        $prompt = [System.Speech.Synthesis.PromptBuilder]::new($engine.RecognizerInfo.Culture)
        $prompt.AppendBreak([TimeSpan]::FromMilliseconds(250))
        foreach ($part in $Phrase) {
            $prompt.AppendText($part)
            $prompt.AppendBreak([TimeSpan]::FromMilliseconds(1400))
        }
        # End the synthetic file after the ambiguous-phrase timeout and
        # noise gate have both settled, as a continuous input device would.
        if ($boostTest) { $prompt.AppendBreak([TimeSpan]::FromMilliseconds(1100)) }
        $synth.Speak($prompt)
        $synth.SetOutputToNull()
        if ($boostTest) { return New-TaraBoostTestWave $wave.ToArray() }
        return [IO.MemoryStream]::new($wave.ToArray(), $false)
    } finally {
        $synth.Dispose()
        $wave.Dispose()
    }
}

function Read-TaraSynthetic([string]$Phrase) {
    $source = New-TaraSyntheticStream $Phrase
    try {
        $engine.SetInputToWaveStream($source)
        return $engine.Recognize([TimeSpan]::FromSeconds(3))
    } finally {
        $engine.SetInputToNull()
        $source.Dispose()
    }
}

# Some SAPI sources (including in-memory WAV) omit AudioLevelUpdated.
# Measure only recognized 16-bit PCM in memory as an end-of-phrase fallback.
function Get-TaraPeak($Result) {
    $buffer = $null
    try {
        $audio = $Result.Audio
        if (!$audio -or $audio.Format.BitsPerSample -ne 16 -or [string]$audio.Format.EncodingFormat -ne 'Pcm') { return }
        $buffer = [IO.MemoryStream]::new()
        $audio.WriteToAudioStream($buffer)
        $bytes = $buffer.GetBuffer()
        $length = [int]$buffer.Length
        $step = 2 * [Math]::Max(1,[int]($length / 2048))
        $amplitude = 0
        for ($i=0; $i -lt $length-1; $i += $step) {
            $amplitude = [Math]::Max($amplitude,[Math]::Abs([int][BitConverter]::ToInt16($bytes,$i)))
        }
        return [int][Math]::Round(100 * $amplitude / 32768.0)
    } catch {
        # Some speech drivers supply a transcript without an audio buffer.
        return
    } finally {
        if ($null -ne $buffer) { $buffer.Dispose() }
    }
}

# IPC only. SAPI's speech-start marker and the active window must both
# cover this utterance. Never attach samples to a consent decision.
function Add-TaraPayload([hashtable]$Line, $Result, [string]$Source, [bool]$BeganActive) {
    if (!$SecondEar -or !$BeganActive -or !$script:active -or
        (Test-TaraExpired $clock.Elapsed.TotalSeconds) -or !$Result) { return }
    $retry = $Line.event -eq 'retry' -and $Line.reason -in @('confidence','rejected')
    $free = $Line.event -eq 'request' -and $Source -in @('dictation','wake-free')
    if (!$retry -and !$free) { return }
    $buffer = $null
    try {
        $protected = '(?i)\b(?:allow|approve|approval|authori[sz]e|confirm|accept|password|passcode|cancel|stop)\b'
        if ($Line.text -match $protected -or $Result.Text -match $protected) { return }
        foreach ($alt in $Result.Alternates) { if ($alt.Text -match $protected) { return } }
        $audio = $Result.Audio
        if (!$audio -or $audio.Format.BitsPerSample -ne 16 -or $audio.Format.ChannelCount -ne 1 -or
            [string]$audio.Format.EncodingFormat -ne 'Pcm') { return }
        $rate = [int]$audio.Format.SamplesPerSecond
        if ($rate -lt 8000 -or $rate -gt 48000 -or $audio.Duration.TotalSeconds -gt 20) { return }
        $buffer = [IO.MemoryStream]::new()
        $audio.WriteToAudioStream($buffer)
        $length = [int]$buffer.Length
        if ($length -lt (0.20 * $rate * 2) -or $length -gt ($rate * 40) -or $length % 2) { return }
        $bytes = $buffer.GetBuffer()
        $step = 2 * [Math]::Max(1, [int]($length / 2048))
        $voiced = 0
        for ($i = 0; $i -lt $length - 1 -and $voiced -lt 8; $i += $step) {
            if ([Math]::Abs([int][BitConverter]::ToInt16($bytes,$i)) -gt 64) { $voiced++ }
        }
        if ($voiced -lt 8) { return }
        $Line.pcm = [Convert]::ToBase64String($bytes,0,$length)
        $Line.rate = $rate
        $Line.source = $Source
    } catch {
        # Incomplete audio must not block the original speech event.
        return
    } finally {
        if ($null -ne $buffer) { $buffer.Dispose() }
    }
}

function Test-TaraPayload {
    # All bytes originate in synthetic speech. Only Boolean checks, count
    # and rate go to stdout. Never serialize the internal events themselves.
    $SecondEar = $true
    Set-TaraFollowup $true
    $hit = Read-TaraSynthetic 'open Notepad'
    $checks = @()
    $pcmBytes = 0
    $sampleRate = 0
    $source = [pscustomobject]@{Text='a request';Alternates=@();Audio=$hit.Audio}
    foreach ($kind in @('rejected','confidence','dictation','wake-free','common','wake-command',
                         'standby','asleep','approval','alternate','nospeech','quiet','disabled')) {
        $source.Text = 'a request'
        $source.Alternates = @()
        $line = @{event='retry';reason='confidence'}
        $grammar = 'dictation'
        if ($kind -in @('dictation','wake-free','common','wake-command')) {
            $line = @{event='request';text='a request'}
            $grammar = $kind
        }
        if ($kind -eq 'rejected') { $line.reason='rejected'; $grammar='rejected' }
        if ($kind -eq 'approval') { $source.Text='allow once' }
        if ($kind -eq 'alternate') { $source.Alternates=@([pscustomobject]@{Text='approve once'}) }
        if ($kind -eq 'quiet') { $line.reason='quiet' }
        if ($kind -eq 'asleep') { Set-TaraFollowup $false }
        if ($kind -eq 'disabled') { $SecondEar=$false }
        Add-TaraPayload $line $source $grammar ($kind -notin @('standby','nospeech'))
        $expected = $kind -in @('rejected','confidence','dictation','wake-free')
        $ok = $line.ContainsKey('pcm') -eq $expected -and $line.ContainsKey('rate') -eq $expected
        if ($expected -and $ok) {
            $pcmBytes = [Convert]::FromBase64String($line.pcm).Length
            $sampleRate = $line.rate
            $ok = $pcmBytes -gt 0 -and $pcmBytes % 2 -eq 0 -and $sampleRate -eq $hit.Audio.Format.SamplesPerSecond
        }
        $checks += @{name=$kind;ok=$ok}
        $line.Clear()
        Set-TaraFollowup $true
    }
    $ok = @($checks | Where-Object { !$_.ok }).Count -eq 0
    Write-TaraLine @{event='payloadtest';ok=$ok;checks=$checks;bytes=$pcmBytes;rate=$sampleRate}
    return $ok
}

# The same event loop is used for microphone input and in-memory test waves.
# Register without a script action so .NET callback threads never run PowerShell.
function Read-TaraStream([IO.Stream]$Wave, [bool]$BeginActive, [bool]$Continuation=$false) {
    $live = $null -eq $Wave
    if ($live -and $Mode -ne 'Listen') { throw 'Microphone input is disabled in test modes.' }
    if (!$Continuation) { Set-TaraFollowup $BeginActive }
    $registered = @()
    $gainInput = $null
    $fallback = $false
    $capture = if ($live) { 'standard' } else { 'synthetic' }
    $started = $false
    $finished = $false
    $eventTypes = @('AudioLevelUpdated','SpeechDetected','SpeechRecognitionRejected',
        'AudioSignalProblemOccurred','SpeechRecognized','RecognizeCompleted')
    try {
        if ($live) {
            if ($Boost) {
                try {
                    Initialize-TaraGain
                    $gainInput = [Tara.Audio.GainStream]::OpenDefault()
                    $engine.SetInputToAudioStream($gainInput,(New-TaraAudioFormat))
                    $capture = 'boost'
                } catch {
                    # Release the first input before attempting default capture.
                    if ($null -ne $gainInput) { $gainInput.Dispose(); $gainInput = $null }
                    $engine.SetInputToNull()
                    $fallback = $true
                }
            }
            if ($null -eq $gainInput) { $engine.SetInputToDefaultAudioDevice() }
        } else { $engine.SetInputToWaveStream($Wave) }
        foreach ($name in $eventTypes) {
            $key = 'TaraStream.' + $name
            Register-ObjectEvent -InputObject $engine -EventName $name -SourceIdentifier $key | Out-Null
            $registered += $key
        }
        $start = $clock.Elapsed.TotalSeconds
        if ($BeginActive) { $script:until = $start + 30.0 }
        $end = if ($live) { $start + $ListenSeconds } else { $start + 12.0 }
        $nextLevel = 0.0
        $nextHint = 0.0
        $lastSignal = -1.0
        $peak = 0
        $intervalPeak = 0
        $heard = $false
        $beganActive = $false
        $quietSignal = 'Unknown'
        $nextSignal = 0.0
        $reported = $false
        $engine.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
        $started = $true
        if (!$Continuation) {
            $message = if ($BeginActive) { 'Speak your request now. No wake phrase is needed.' }
                       elseif (!$script:combined) { 'Say Hey Tara, pause, then speak your request.' }
                       else { 'Listening for Hey Tara.' }
            if (!$script:general) { $message += ' Windows dictation is unavailable. Use a common command.' }
            if ($fallback) { $message += ' Input boost unavailable. Using standard Windows microphone input.' }
            @{event='ready'; direct=$BeginActive; message=$message; dictation=($null -ne $script:general);
              capture=$capture; boostFallback=$fallback}
            if ($BeginActive) { @{event='wake'} }
        }
        while (!$finished) {
            $now = $clock.Elapsed.TotalSeconds
            if ($now -ge $end) {
                if (!$live) { throw 'Synthetic speech stream timed out.' }
                # The front end renews the listener with the same active/sleep state.
                if (!$Continuous) { @{event='sleep'} }
                break
            }
            if (Test-TaraExpired $now) {
                Set-TaraFollowup $false
                @{event='sleep'}
                @{event='retry';reason='timeout';message='Listening timed out. Say Hey Tara to continue.'}
            }
            if ($live -and $script:active -and !$reported -and !$heard -and $now - $start -ge 9.0 -and
                ($peak -le 1 -or $quietSignal -eq 'TooSoft')) {
                $reported = $true
                $hint = if ($quietSignal -eq 'TooSoft') { 'Very little sound detected. Try speaking closer to your microphone.' }
                        else { 'No clear microphone signal yet. Check the default input if you are speaking.' }
                @{event='retry';reason='quiet';signal=$quietSignal;message=$hint}
            }
            if ($null -ne $gainInput) {
                if ($gainInput.Error) { throw 'Microphone input stopped. Check the selected recording device.' }
                if ($now -ge $nextLevel) {
                    $level = [Math]::Max(0,[Math]::Min(100,[int](100.0*$gainInput.OutputPeak)))
                    $raw = [Math]::Max(0,[Math]::Min(100,[int](100.0*$gainInput.InputPeak)))
                    $peak = [Math]::Max($peak,$level)
                    if ($level -gt 0) { $lastSignal = $now }
                    @{event='level';level=$level;inputLevel=$raw;gain=[Math]::Round([double]$gainInput.CurrentGain,2)}
                    $nextLevel = $now + 0.10
                }
                $item = Get-Event -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($null -eq $item) { Start-Sleep -Milliseconds 45; continue }
            } else {
                $item = Wait-Event -Timeout 1
                if ($null -eq $item) { continue }
            }
            $kind = $item.SourceIdentifier
            $data = $item.SourceEventArgs
            Remove-Event -EventIdentifier $item.EventIdentifier
            $now = $clock.Elapsed.TotalSeconds
            if ($kind -in @('TaraStream.SpeechRecognized','TaraStream.SpeechRecognitionRejected') -and
                $now - $lastSignal -gt 0.50) {
                $measured = Get-TaraPeak $data.Result
                if ($null -ne $measured) { @{event='level';level=$measured} }
            }
            switch ($kind) {
                'TaraStream.AudioLevelUpdated' {
                    if ($null -ne $gainInput) { continue }
                    $level = [Math]::Min(100,[Math]::Max(0,[int]$data.AudioLevel))
                    $intervalPeak = [Math]::Max($intervalPeak,$level)
                    $peak = [Math]::Max($peak,$level)
                    if ($level -gt 0) { $lastSignal = $now }
                    if ($now -ge $nextLevel) {
                        @{event='level';level=$intervalPeak}
                        $intervalPeak = 0
                        $nextLevel = $now + 0.10
                    }
                }
                'TaraStream.SpeechDetected' {
                    $heard = $true
                    $beganActive = Start-TaraUtterance $now
                    $message = if ($script:active) { 'Speech detected.' } else { 'Speech detected. Waiting for Hey Tara.' }
                    @{event='speech';message=$message}
                }
                'TaraStream.SpeechRecognitionRejected' {
                    $quickHit = Find-TaraQuickCommand $data.Result $beganActive -Rejected
                    if ($quickHit) {
                        Get-TaraEvents $quickHit.Text $quickHit.Confidence $quickHit.Grammar.Name
                        $quickHit=$null
                    } elseif ($now -ge $nextHint -or ($SecondEar -and $beganActive)) {
                        $message = if ($script:active) { 'I heard sound but could not understand. Please repeat your request.' }
                                   else { 'I heard sound. Say Hey Tara, then pause.' }
                        $line = @{event='retry';reason='rejected';message=$message}
                        Add-TaraPayload $line $data.Result 'rejected' $beganActive
                        $line
                        $line = $null
                        $nextHint = $now + 2.0
                    }
                    $beganActive = $false
                    $script:finishUntil = 0.0
                }
                'TaraStream.AudioSignalProblemOccurred' {
                    # File streams play faster than real time. Do not describe
                    # their delivery speed as a microphone hardware failure.
                    $signal = [string]$data.AudioSignalProblem
                    if ($signal -notin @('TooSoft','NoSignal','TooNoisy','TooLoud','TooFast','TooSlow')) { $signal = 'Unknown' }
                    if ($signal -in @('TooSoft','NoSignal')) {
                        # Silence between requests is normal. Show at most one
                        # delayed hint if no speech arrives after activation.
                        $quietSignal = $signal
                    } elseif ($live -and $script:active -and $now -ge $nextSignal -and $now - $start -ge 3.0) {
                        $message = switch ($signal) {
                            'TooLoud' { 'The microphone is clipping. Lower the input volume.' }
                            'TooNoisy' { 'Background noise is making speech hard to hear.' }
                            default { 'Windows reported an audio input problem. Check the selected microphone.' }
                        }
                        @{event='retry';reason='signal';signal=$signal;message=$message}
                        $nextSignal = $now + 15.0
                    }
                }
                'TaraStream.SpeechRecognized' {
                    $hit = $data.Result
                    if ($null -ne $hit) {
                        $quickHit = Find-TaraQuickCommand $hit $beganActive
                        if ($quickHit) { $hit=$quickHit; $quickHit=$null }
                        $lines = @(Get-TaraEvents $hit.Text $hit.Confidence $hit.Grammar.Name)
                        if (!$lines.Count -and !$script:active -and $now -ge $nextHint) {
                            @{event='retry';reason='standby';message='Say Hey Tara before your request.'}
                            $nextHint = $now + 2.0
                        }
                        foreach ($line in $lines) {
                            if ($line.event -eq 'retry') { $line.reason='confidence' }
                            Add-TaraPayload $line $hit $hit.Grammar.Name $beganActive
                            $line
                            if ($line.event -eq 'mute') { $finished = $true }
                        }
                    }
                    $line = $lines = $hit = $null
                    $beganActive = $false
                    $script:finishUntil = 0.0
                }
                'TaraStream.RecognizeCompleted' {
                    $finished = $true
                    $started = $false
                    if ($data.Error) { throw $data.Error }
                    if ($data.InitialSilenceTimeout -or $data.BabbleTimeout) {
                        @{event='retry';reason='timeout';message='Windows speech timed out. Try a short clear phrase.'}
                    }
                    if ($live -and !$data.Cancelled) { throw 'Windows stopped receiving audio. Check your default microphone and enable voice again.' }
                }
            }
        }
    } finally {
        foreach ($key in $registered) {
            Unregister-Event -SourceIdentifier $key -ErrorAction SilentlyContinue
            Remove-Event -SourceIdentifier $key -ErrorAction SilentlyContinue
        }
        if ($null -ne $gainInput) { $gainInput.Dispose() }
        if ($started) { try { $engine.RecognizeAsyncCancel() } catch {} }
        if (!$live) { $engine.SetInputToNull() }
    }
}

function Test-TaraContinuous {
    # Simulate long gaps by moving only the deadline. No microphone or actions.
    $checks = @()
    $Continuous = $true
    Set-TaraFollowup $true
    foreach ($phrase in @('open Notepad','next tab','previous tab','open Chrome and in that open Gmail')) {
        $script:until = $clock.Elapsed.TotalSeconds - 3600
        $at = $clock.Elapsed.TotalSeconds
        $started = Start-TaraUtterance $at
        $kept = !(Test-TaraExpired $at)
        $events = @(Get-TaraEvents $phrase 0.93 'common')
        $checks += @{name=$phrase;ok=($started -and $kept -and $events.Count -eq 1 -and
            $events[0].event -eq 'request' -and $events[0].text -eq $phrase -and $script:active)}
    }
    $script:until = $clock.Elapsed.TotalSeconds - 3600
    $events = @(Get-TaraEvents 'allow once' 1 'common')
    $checks += @{name='consent still expires';ok=($events[0].event -eq 'retry')}
    $events = @(Get-TaraEvents 'stop' 1 'halt')
    $checks += @{name='stay ready after stop';ok=($events[0].event -eq 'stop' -and $script:active)}
    $events = @(Get-TaraEvents 'go to sleep' 1 'common')
    $checks += @{name='explicit sleep';ok=($events[0].event -eq 'sleep' -and !$script:active)}
    $checks += @{name='asleep ignores commands';ok=(@(Get-TaraEvents 'next tab' 1 'common').Count -eq 0)}
    $events = @(Get-TaraEvents 'Hey Tara' 1 'wake')
    $checks += @{name='wake after explicit sleep';ok=($events[0].event -eq 'wake' -and $script:active)}
    # An unclear request after a long gap must still reach offline recognition.
    $hit = Read-TaraSynthetic 'open Notepad'
    $script:until = $clock.Elapsed.TotalSeconds - 600
    $SecondEar = $true
    $line = @{event='retry';reason='rejected'}
    Add-TaraPayload $line ([pscustomobject]@{Text='';Alternates=@();Audio=$hit.Audio}) 'rejected' $true
    $checks += @{name='fallback after idle';ok=$line.ContainsKey('pcm')}
    $line.Clear()
    $probe=[pscustomobject]@{Text='garbled';Alternates=@();Audio=$hit.Audio;Grammar=[pscustomobject]@{Name='dictation'};Confidence=0.13}
    $retry=Find-TaraQuickCommand $probe $true
    $checks += @{name='short command retry';ok=($retry.Text -eq 'open Notepad')}
    $checks += @{name='no replay before wake';ok=(!(Find-TaraQuickCommand $probe $false))}
    $probe.Text='do not open Notepad'
    $checks += @{name='no replay on negation';ok=(!(Find-TaraQuickCommand $probe $true))}
    $probe.Text='allow once'
    $checks += @{name='no replay on approval';ok=(!(Find-TaraQuickCommand $probe $true))}
    $events = @(Get-TaraEvents 'stop listening' 1 'common')
    $checks += @{name='mute wins';ok=($events[0].event -eq 'mute' -and !$script:active)}
    $ok = @($checks | Where-Object { !$_.ok }).Count -eq 0
    Write-TaraLine @{event='continuoustest';ok=$ok;checks=$checks}
    return $ok
}

function Test-TaraBoundary {
    $checks = @()
    # Move only the test deadlines, never the real clock. Do not wait 30 s.
    Set-TaraFollowup $true
    $null = Start-TaraUtterance ($script:until - 0.1)
    $grace = $script:finishUntil - $script:until
    $script:until = $clock.Elapsed.TotalSeconds - 1.0
    $script:finishUntil = $script:until + $grace
    $events = @(Get-TaraEvents 'open Chrome' 0.95 'common')
    $checks += @{name='in-flight';ok=($grace -eq 8.0 -and $events.Count -eq 1 -and $events[0].event -eq 'request')}
    Set-TaraFollowup $true
    $script:until = $clock.Elapsed.TotalSeconds - 1.0
    $script:finishUntil = $script:until + 8.0
    $events = @(Get-TaraEvents 'allow once' 1 'common')
    $checks += @{name='no extended consent';ok=($events.Count -eq 1 -and $events[0].event -eq 'retry')}
    $started = Start-TaraUtterance $clock.Elapsed.TotalSeconds
    $events = @(Get-TaraEvents 'open Gmail' 1 'common')
    $checks += @{name='late start';ok=(!$started -and $events.Count -eq 1 -and $events[0].event -eq 'sleep')}
    Set-TaraFollowup $true
    $script:until = $clock.Elapsed.TotalSeconds - 10.0
    $script:finishUntil = $script:until + 8.0
    $events = @(Get-TaraEvents 'open Chrome' 1 'common')
    $checks += @{name='grace ended';ok=($events.Count -eq 1 -and $events[0].event -eq 'sleep')}
    foreach ($phrase in @('stop','cancel')) {
        $events = @(Get-TaraEvents $phrase 0.90 'halt')
        $checks += @{name="standby $phrase";ok=($events.Count -eq 1 -and $events[0].event -eq 'stop' -and !$script:active)}
    }
    $checks += @{name='standby refuses approval';ok=(@(Get-TaraEvents 'allow once' 1 'common').Count -eq 0)}
    $checks += @{name='standby refuses command';ok=(@(Get-TaraEvents 'open Gmail in Chrome' 1 'common').Count -eq 0)}
    foreach ($phrase in @('open Chrome and in that open Gmail','open Gmail in Chrome','show activity','hide activity')) {
        Set-TaraFollowup $true
        $hit = Read-TaraSynthetic $phrase
        $events = @(Get-TaraEvents $hit.Text $hit.Confidence $hit.Grammar.Name)
        $passed = $events.Count -eq 1 -and $events[0].event -eq 'request' -and $events[0].text -eq $phrase
        $checks += @{name=$phrase;ok=$passed;heard=[string]$hit.Text}
    }
    $ok = @($checks | Where-Object { !$_.ok }).Count -eq 0
    Write-TaraLine @{event='boundarytest';ok=$ok;checks=$checks}
    return $ok
}

function Test-TaraStream {
    $checks = @()
    $runs = @(
        @{name='direct'; direct=$true; continuation=$false; phrase='open Notepad'; expected='open Notepad'}
        @{name='standby'; direct=$false; continuation=$false; phrase='open Notepad'; expected=''}
        @{name='wake'; direct=$false; continuation=$false; phrase='Hey Tara'; expected=''}
        @{name='followup'; direct=$false; continuation=$true; phrase='open Chrome'; expected='open Chrome'}
        @{name='stop'; direct=$false; continuation=$true; phrase='stop'; expected=''}
        @{name='combined'; direct=$false; continuation=$false; phrase='Hey Tara open Brave'; expected='open Brave'}
        @{name='continuous'; direct=$true; continuation=$false; phrase=@('open Notepad','stop'); expected='open Notepad'}
        @{name='wake-followup'; direct=$false; continuation=$false; phrase=@('Hey Tara','open Chrome'); expected='open Chrome'}
    )
    if ($Boost) {
        $runs += @(
            @{name='clear-request'; direct=$true; continuation=$false; phrase='open Chrome'; expected='open Chrome'; full=$true}
            @{name='clear-stop'; direct=$true; continuation=$false; phrase='stop'; expected=''; full=$true}
        )
    }
    foreach ($run in $runs) {
        $stream = New-TaraSyntheticStream $run.phrase ([bool]$run.full)
        try { $lines = @(Read-TaraStream $stream $run.direct $run.continuation) }
        finally { $stream.Dispose() }
        $requests = @($lines | Where-Object { $_.event -eq 'request' })
        $ready = @($lines | Where-Object { $_.event -eq 'ready' })
        $types = @($lines | ForEach-Object { $_.event } | Where-Object { $_ -ne 'level' })
        $levels = @($lines | Where-Object { $_.event -eq 'level' })
        $peak = 0
        foreach ($meter in $levels) { $peak = [Math]::Max([int]$meter.level, $peak) }
        $passed = if ($run.expected) { $requests.Count -eq 1 -and $requests[0].text -eq $run.expected }
                  else { $requests.Count -eq 0 }
        if (!$run.continuation) { $passed = $passed -and $ready.Count -eq 1 -and $ready[0].direct -eq $run.direct }
        if ($run.name -in @('wake','direct','combined','wake-followup')) { $passed = $passed -and $types -contains 'wake' }
        if ($run.name -eq 'standby') { $passed = $passed -and $types -notcontains 'wake' }
        if ($run.name -in @('stop','continuous','clear-stop')) { $passed = $passed -and $types -contains 'stop' }
        if ($run.name -eq 'direct') { $passed = $passed -and $peak -gt 0 -and $peak -le 100 }
        $reasons = @($lines | Where-Object { $_.reason } | ForEach-Object { $_.reason })
        $checks += @{name=$run.name; ok=$passed; events=$types; peak=$peak; levels=$levels.Count; reasons=$reasons}
    }
    $ok = @($checks | Where-Object { !$_.ok }).Count -eq 0
    Write-TaraLine @{event='streamtest'; ok=$ok; checks=$checks}
    return $ok
}

function Test-TaraRecognizer {
    $checks = @()
    $ok = $true
    $samples = @('Hey Tara','open Notepad','stop')
    if ($Mode -eq 'LayoutTest') {
        $samples = @('Hey Tara', 'split screen Chrome on the left and Brave on the right',
            'open Chrome Brave WhatsApp and ChatGPT', 'restore layout', 'open Brave', 'open WhatsApp',
            'open ChatGPT', 'show layouts', 'stop')
    }
    $expected = @('wake','request','stop')
    for ($i=0; $i -lt $samples.Count; $i++) {
        $sample = $samples[$i]
        if ($Mode -in @('AudioTest','LayoutTest')) { $hit = Read-TaraSynthetic $sample }
        else { $hit = $engine.EmulateRecognize($sample) }
        $events = @()
        if ($null -ne $hit) {
            $conf = if ($Mode -eq 'SelfTest') { 1.0 } else { [double]$hit.Confidence }
            $events = @(Get-TaraEvents $hit.Text $conf $hit.Grammar.Name)
        }
        $index = if ($i -eq 0) { 0 } elseif ($i -eq ($samples.Count-1)) { 2 } else { 1 }
        $passed = $events.Count -eq 1 -and $events[0].event -eq $expected[$index]
        if ($index -eq 1 -and $passed) { $passed = $events[0].text -eq $sample }
        if (!$passed) { $ok = $false }
        $checks += @{expected=$sample; heard=[string]$hit.Text; confidence=[Math]::Round([double]$hit.Confidence,3); ok=$passed}
    }
    if ($Mode -eq 'LayoutTest') {
        # Also exercise a one-breath wake + command while dictation is asleep.
        foreach ($sample in @($samples[1],$samples[2])) {
            Set-TaraFollowup $false
            $hit = Read-TaraSynthetic "Hey Tara $sample"
            $events = @()
            if ($hit) { $events = @(Get-TaraEvents $hit.Text $hit.Confidence $hit.Grammar.Name) }
            $passed = $events.Count -eq 2 -and $events[0].event -eq 'wake' -and
                $events[1].event -eq 'request' -and $events[1].text -eq $sample
            $checks += @{expected="Hey Tara $sample"; heard=[string]$hit.Text; confidence=[Math]::Round([double]$hit.Confidence,3); ok=$passed}
            if (!$passed) { $ok = $false }
        }
        # Deterministic policy checks. These events never reach an application.
        Set-TaraFollowup $true
        $guarded = @(
            @(Get-TaraEvents 'allow once' 0.79 'common')
            @(Get-TaraEvents 'allow once' 1.0 'dictation')
            @(Get-TaraEvents 'Hey Tara allow once' 1.0 'wake-free')
            @(Get-TaraEvents 'yes allow once' 1.0 'dictation')
            @(Get-TaraEvents 'tara allow once' 1.0 'dictation')
            @(Get-TaraEvents 'approve once' 1.0 'dictation')
        )
        $passed = $guarded.Count -eq 6 -and @($guarded | Where-Object { $_.event -ne 'retry' }).Count -eq 0
        $decision = @(Get-TaraEvents 'allow once' 0.95 'common')
        $passed = $passed -and $decision.Count -eq 1 -and $decision[0].event -eq 'request' -and $decision[0].text -eq 'allow once'
        Set-TaraFollowup $false
        $passed = $passed -and @(Get-TaraEvents 'allow once' 1.0 'common').Count -eq 0
        $checks += @{expected='Approval policy'; ok=$passed}
        if (!$passed) { $ok = $false }
    }
    $message = if ($ok) { 'Wake, follow-up and stop passed.' } else { 'One or more synthetic recognition checks failed.' }
    Write-TaraLine @{event=$Mode.ToLowerInvariant();ok=$ok;message=$message;checks=$checks;dictation=($null -ne $script:general)}
    return $ok
}

$exitCode = 0
try {
    if ($Mode -notin @('Listen','SelfTest','AudioTest','LayoutTest','StreamTest','PayloadTest','BoundaryTest','ContinuousTest')) { throw 'Expected SelfTest, AudioTest, LayoutTest, StreamTest, PayloadTest, BoundaryTest, ContinuousTest or Listen.' }
    if ($ListenSeconds -lt 1 -or $ListenSeconds -gt 86400) { throw 'ListenSeconds must be between 1 and 86400.' }
    Add-Type -AssemblyName System.Speech
    $english = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
        Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' } |
        Sort-Object { $_.Culture.Name -ne 'en-US' })
    if (!$english.Count) { throw 'No offline English Windows speech recognizer was found.' }
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($english[0])
    $engine.SetInputToNull()
    $engine.BabbleTimeout = [TimeSpan]::FromSeconds(10)
    $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(380)
    $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(1300)
    $null = Add-TaraGrammar 'wake' $wakeWords
    $null = Add-TaraGrammar 'halt' @('stop','cancel','stop Tara','Tara stop')
    $null = Add-TaraGrammar 'wake-command' $wakeWords $commands
    $script:common = Add-TaraGrammar 'common' ($commands + @('allow once'))
    try { $script:combined = Add-TaraGrammar 'wake-free' $wakeWords -Free } catch { $script:combined = $null }
    try {
        $dictation = [System.Speech.Recognition.DictationGrammar]::new()
        $dictation.Name = 'dictation'
        $engine.LoadGrammar($dictation)
        $script:general = $dictation
    } catch { $script:general = $null }
    Set-TaraFollowup $false
    if ($Mode -eq 'ContinuousTest') {
        if (!(Test-TaraContinuous)) { $exitCode=1 }
    } elseif ($Mode -eq 'BoundaryTest') {
        if (!(Test-TaraBoundary)) { $exitCode=1 }
    } elseif ($Mode -eq 'PayloadTest') {
        if (!(Test-TaraPayload)) { $exitCode=1 }
    } elseif ($Mode -eq 'StreamTest') {
        if (!(Test-TaraStream)) { $exitCode=1 }
    } elseif ($Mode -ne 'Listen') {
        if (!(Test-TaraRecognizer)) { $exitCode=1 }
    } else {
        Read-TaraStream $null ([bool]$Direct) | ForEach-Object { Write-TaraLine $_ }
    }
} catch {
    Write-TaraLine @{event='error';ok=$false;message=$_.Exception.GetBaseException().Message}
    $exitCode=1
} finally {
    if ($script:quickEngine) { $script:quickEngine.Dispose() }
    if ($null -ne $engine) { $engine.Dispose() }
}
exit $exitCode
