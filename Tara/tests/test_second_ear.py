"""Speech fallback tests. Generated voice stays in RAM, with no audio device."""
from __future__ import annotations

from array import array
import base64
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tara/app"))
from second_ear import Ear, _prepare


def synthesized():
    # Fixed English examples never include user speech or application data.
    script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $s.SetOutputToNull()
    $voice = $s.GetInstalledVoices() | Where-Object {
        $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'en' -and
        $_.VoiceInfo.Name.StartsWith('Microsoft ')
    } | Select-Object -First 1
    if (!$voice) { throw 'No local English voice.' }
    $s.SelectVoice($voice.VoiceInfo.Name)
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    foreach ($sentence in ('Open Google Chrome.', 'Open Notepad.', 'Open the Downloads folder.',
                            'Open my Gmail account in Chrome.')) {
        $audio = [IO.MemoryStream]::new()
        try {
            $s.SetOutputToAudioStream($audio, $format)
            $s.Speak($sentence)
            $s.SetOutputToNull()
            [Console]::WriteLine([Convert]::ToBase64String($audio.ToArray()))
        } finally { $audio.Dispose() }
    }
} finally { $s.Dispose() }
"""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                             "-Command", script], stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError("Synthetic audio generation failed.")
    return [base64.b64decode(line, validate=True) for line in result.stdout.splitlines() if line]


class EarTests(unittest.TestCase):
    def test_short_silent_or_invalid(self):
        ear = Ear()
        self.addCleanup(ear.close)
        with patch.object(ear, "_launch") as launch:
            for data in (b"", b"\0" * 32000, b"\xe2\0" * 10):
                self.assertEqual(ear.transcribe(data, 16000), "")
            for data, rate in [(b"\0", 16000), (b"\0\0", 0), (b"\0\0", 999999), (b"x" * 500000, 8000)]:
                with self.assertRaises(ValueError):
                    ear.transcribe(data, rate)
            ear.close()
            self.assertEqual(ear.transcribe(b"x" * 16000, 16000), "")
            launch.assert_not_called()

    def test_quiet_gain_and_dc_rejection(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("Run unit check in the model environment for numpy")
        tone = np.sin(np.arange(16000) * .08) * 50
        tone[:5000] = 0
        self.assertEqual(_prepare(np.full(16000, 610, dtype="<i2").tobytes(), 16000), b"")
        click = np.zeros(16000, dtype="<i2")
        click[5000] = 30000
        self.assertEqual(_prepare(click.tobytes(), 16000), b"")
        processed = np.frombuffer(_prepare((tone + 350).astype("<i2").tobytes(), 16000), dtype="<i2")
        self.assertGreater(np.max(np.abs(processed)), 1000)
        self.assertLess(np.max(np.abs(processed)), 1800)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("TARA_TEST_WHISPER") == "1",
                         "opt-in installed speech model and in-memory Windows synthesis")
    def test_generated_speech(self):
        samples = synthesized()
        self.assertEqual(len(samples), 4)
        ear = Ear()
        self.addCleanup(ear.close)
        start = time.monotonic()
        ear.warm()
        print(f"Whisper preload {time.monotonic()-start:.2f}s", flush=True)
        worker = ear._proc
        commands = ["opengooglechrome", "opennotepad", "openthedownloadsfolder", "openmygmailaccountinchrome"]
        for i, (raw, expected) in enumerate(zip(samples, commands)):
            if i >= 2:
                # Simulate a weak signal at about -36 dB relative to the original.
                raw = array("h", (round(x / 64) for x in array("h", raw))).tobytes()
            started = time.monotonic()
            response = ear.transcribe(raw, 16000)
            text = re.sub("[^a-z]", "", response.casefold())
            print(f"Fixture {i+1} matched={text == expected}, quiet={i>=2}, "
                  f"decode={time.monotonic()-started:.2f}s", flush=True)
            with self.subTest(case=i+1):
                self.assertTrue(text == expected, "Synthetic words differ")
                self.assertIs(ear._proc, worker)
        self.assertEqual(ear.transcribe(b"\x10\0" * 16000, 16000), "")
        replies = []
        thread = threading.Thread(target=lambda: replies.append(ear.transcribe(samples[0], 16000)))
        thread.start()
        time.sleep(.07)
        ear.close()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(replies, [""])
        self.assertIsNotNone(worker.poll())


if __name__ == "__main__":
    unittest.main(verbosity=2)
