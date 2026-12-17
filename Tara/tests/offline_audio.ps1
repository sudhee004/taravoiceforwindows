$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$culture=[System.Globalization.CultureInfo]::GetCultureInfo('en-US')
$rec=[System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
$synth=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
$words=[System.Speech.Recognition.Choices]::new([string[]]@('hey tara','open notepad','stop','cancel'))
$builder=[System.Speech.Recognition.GrammarBuilder]::new($words)
$builder.Culture=$culture
$rec.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
$rec.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
foreach ($phrase in ('hey tara','open notepad','stop')){
 $mem=[System.IO.MemoryStream]::new()
 $synth.SetOutputToWaveStream($mem)
 $synth.Speak($phrase)
 $synth.SetOutputToNull()
 $mem.Position=0
 $rec.SetInputToWaveStream($mem)
 $result=$rec.Recognize([TimeSpan]::FromSeconds(4))
 if($null -ne $result) {Write-Output "$($result.Text) $([math]::Round($result.Confidence,3))"} else {Write-Output 'No recognition'}
 $rec.SetInputToNull()
 $mem.Dispose()
}
} finally { $rec.Dispose();$synth.Dispose() }
