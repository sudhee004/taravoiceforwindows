# In-memory tests only. No capture device, speakers, external services or file audio.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '..\app\input_gain.cs'
if (-not ('Tara.Audio.GainStream' -as [type])) { Add-Type -Path $source }
Add-Type -AssemblyName System.Speech
if (-not ('TaraGainFixture' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
public static class TaraGainFixture {
    public static int Peak(byte[] b) {
        int peak=0;
        for(int i=0;i<b.Length;i+=2) peak=Math.Max(peak,Math.Abs((int)BitConverter.ToInt16(b,i)));
        return peak;
    }
    public static double Rms(byte[] b) {
        double power=0;
        for(int i=0;i<b.Length;i+=2) {
            double x=BitConverter.ToInt16(b,i);
            power+=x*x;
        }
        return Math.Sqrt(power/(b.Length/2));
    }
    public static byte[] Quiet(byte[] src,int peak) {
        int p=Peak(src);
        if(p==0) throw new Exception("Synthetic speech was silent.");
        byte[] dst=new byte[src.Length];
        for(int i=0;i<src.Length;i+=2) {
            int v=BitConverter.ToInt16(src,i)*peak/p;
            dst[i]=(byte)v;
            dst[i+1]=(byte)(v>>8);
        }
        return dst;
    }
    public static byte[] Tone(int peak) {
        byte[] dst=new byte[32000];
        for(int i=0;i<dst.Length;i+=2) {
            int v=(i%4==0) ? peak : -peak;
            dst[i]=(byte)v;
            dst[i+1]=(byte)(v>>8);
        }
        return dst;
    }
}
'@
}

function Get-TaraGainSamples([byte[]]$Audio) {
    $stream=[Tara.Audio.GainStream]::FromPcm($Audio)
    $buffer=[IO.MemoryStream]::new()
    try {
        $stream.CopyTo($buffer,317) # intentionally odd read size
        if ($buffer.Length -ne $Audio.Length -or $stream.ReadByte() -ne -1) { throw 'Timing or EOF failure.' }
        if ($stream.CurrentGain -lt 1 -or $stream.CurrentGain -gt 12) { throw 'Unsafe gain level.' }
        if ($stream.Error) { throw 'Unexpected stream error.' }
        return ,$buffer.ToArray()
    } finally { $buffer.Dispose(); $stream.Dispose(); $stream.Dispose() }
}

$zero = Get-TaraGainSamples ([byte[]]::new(32000))
if ([TaraGainFixture]::Peak($zero) -ne 0) { throw 'Silence became audible.' }
$noise = Get-TaraGainSamples ([TaraGainFixture]::Tone(6))
if ([TaraGainFixture]::Peak($noise) -gt 6) { throw 'Low noise was amplified.' }
$loud = Get-TaraGainSamples ([TaraGainFixture]::Tone(32767))
$loudPeak = [TaraGainFixture]::Peak($loud)
if ($loudPeak -gt 31076 -or $loudPeak -lt 24576) { throw 'Soft limiter did not engage.' }
$refused = $false
try { $null = [Tara.Audio.GainStream]::FromPcm([byte[]]::new(3)) } catch { $refused = $true }
if (!$refused) { throw 'Partial PCM sample accepted.' }

# The private constructor has no device side effects. An empty queue allows a
# blocked reader test without ever starting the capture thread.
$empty = [Activator]::CreateInstance([Tara.Audio.GainStream], $true)
$pending = $empty.BeginRead([byte[]]::new(640),0,640,$null,$null)
Start-Sleep -Milliseconds 50
if ($pending.IsCompleted) { throw 'Empty input did not wait for samples.' }
$clock = [Diagnostics.Stopwatch]::StartNew()
$empty.Dispose()
if (!$pending.AsyncWaitHandle.WaitOne(900) -or $empty.EndRead($pending) -ne 0) {
    throw 'Pending stream read did not finish on disposal.'
}
$closeMs = $clock.ElapsedMilliseconds

$fmt = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,
    [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
    [System.Speech.AudioFormat.AudioChannel]::Mono)
$mem = [IO.MemoryStream]::new()
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $synth.SetOutputToAudioStream($mem,$fmt)
    $voice = @($synth.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'en-US' })
    if (!$voice.Count) { throw 'An English synthesis voice is needed for this fixture.' }
    $synth.SelectVoice($voice[0].VoiceInfo.Name)
    $prompt = [System.Speech.Synthesis.PromptBuilder]::new($voice[0].VoiceInfo.Culture)
    $prompt.AppendBreak([TimeSpan]::FromMilliseconds(180))
    $prompt.AppendText('open Notepad')
    $prompt.AppendBreak([TimeSpan]::FromMilliseconds(750))
    $synth.Speak($prompt)
    $synth.SetOutputToNull()
    $quiet = [TaraGainFixture]::Quiet($mem.ToArray(),320)
} finally { $synth.Dispose(); $mem.Dispose() }
$boosted = Get-TaraGainSamples $quiet
$before = [TaraGainFixture]::Peak($quiet)
$after = [TaraGainFixture]::Peak($boosted)
$factor = [TaraGainFixture]::Rms($boosted) / [TaraGainFixture]::Rms($quiet)
if ($before -ne 320 -or $factor -lt 3 -or $factor -gt 12.1 -or $after -gt 3840) {
    throw ('Unexpected quiet speech response. RMS multiplier = '+$factor)
}

$sourceStream = [Tara.Audio.GainStream]::FromPcm($quiet)
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new([Globalization.CultureInfo]::GetCultureInfo('en-US'))
try {
    $grammar = [System.Speech.Recognition.GrammarBuilder]::new()
    $grammar.Culture = $recognizer.RecognizerInfo.Culture
    $grammar.Append([System.Speech.Recognition.Choices]::new([string[]]@('open Notepad','open Chrome','stop')))
    $recognizer.LoadGrammar([System.Speech.Recognition.Grammar]::new($grammar))
    $recognizer.SetInputToAudioStream($sourceStream,$fmt)
    $hit = $recognizer.Recognize([TimeSpan]::FromSeconds(4))
    if (!$hit -or $hit.Text -ne 'open Notepad') { throw 'Synthetic quiet phrase was not recognized.' }
    $recognized=$hit.Text
} finally { $sourceStream.Dispose(); $recognizer.Dispose() }
[pscustomobject]@{
    ok=$true; fakeOnly=$true; sampleRate=16000; sourcePeak=$before; boostedPeak=$after
    rmsMultiplier=[Math]::Round($factor,2); recognized=$recognized; silencePeak=[TaraGainFixture]::Peak($zero)
    lowNoisePeak=[TaraGainFixture]::Peak($noise); limitedPeak=$loudPeak; blockedReadReleaseMs=$closeMs
} | ConvertTo-Json -Compress
