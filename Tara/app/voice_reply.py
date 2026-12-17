"""Short offline status cues. Never read task text or mail aloud.

The caller owns the returned process. Stop or reap it when changing jobs,
muting or closing the app. Suppress recognition of the speaker's own output.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess


_DONE = "Done."
_RESULT = "The result is on screen."
_REQUESTED = "The request went to Windows."
_REVIEW = "I need your review."
_FAILURE = "I couldn't complete that."
_ENDED = "That task ended."
_EXPIRED = "The request timed out."
_RETRY = "I didn't catch that."
_DRAFT = "Your draft is ready for review."
_RECIPIENT = "Who is the email for?"
_SUBJECT = "What is the subject?"
_BODY = "What should the message say?"
_FILE = "Which file did you mean?"
_ATTACH = "Would you like an attachment?"
_FILE_REVIEW = "Is this the right file?"
_SAVED = "The file was saved."
_LAYOUT = "The windows are in place."

# A second allowlist at the synthesis boundary protects callers that pass
# an arbitrary model reply, a clipboard value or an app title by mistake.
_SAFE = frozenset({
    _DONE, _RESULT, _REQUESTED, _REVIEW, _FAILURE, _ENDED, _EXPIRED,
    _RETRY, _DRAFT, _RECIPIENT, _SUBJECT, _BODY, _FILE, _ATTACH,
    _FILE_REVIEW, _SAVED, _LAYOUT,
})


def phrase(kind: str, message: str) -> str:
    """Map event types and known controller statuses to a closed vocabulary."""
    if type(kind) is not str:
        return ""
    kind = kind.strip().casefold()
    text = message.strip().casefold() if type(message) is str else ""
    if kind in {"confirm", "review", "awaiting_review"}:
        return _REVIEW
    if kind in {"error", "failure", "failed"}:
        return _FAILURE
    if kind == "expired":
        return _EXPIRED
    if kind == "retry":
        return _RETRY
    if kind in {"cancelled", "canceled", "stopped"} or (
        kind == "status" and text.startswith(("canceled.", "cancelled.", "stopped."))
    ):
        return _ENDED
    if kind in {"success", "done"}:
        return _DONE
    # finished follows both successful and failed jobs. Stay quiet here.
    if kind not in {"result", "reply"} or not text:
        return ""
    if text.startswith(("i couldn't ", "i cannot ", "i can't ", "no matching eligible file", "the file changed",
                        "attachments exceed ", "unable to ", "failed to ", "error:")):
        return _FAILURE
    if text.startswith(("draft cancelled.", "draft canceled.", "screen task stopped.")):
        return _ENDED
    if text.startswith(("requested ", "windows received the request")):
        return _REQUESTED
    if text.startswith(("unsent email saved locally in ", "saved to ")):
        return _SAVED
    if text.startswith("verified ") and "restore layout" in text:
        return _LAYOUT
    if text.startswith(("local draft", "review the draft in gmail.")) or "ready for review." in text:
        return _DRAFT
    if text == "what is the recipient's email address?":
        return _RECIPIENT
    if text.endswith("what is the subject?"):
        return _SUBJECT
    if text == "what should the email say?":
        return _BODY
    if text.startswith("any attachment?"):
        return _ATTACH
    if text.startswith(("which file", "several files match.", "too many matches.")):
        return _FILE
    if text.startswith("attach ") and text.endswith("say yes or no."):
        return _FILE_REVIEW
    return _RESULT


# Only two constant scripts are possible. Neither contains user-derived code.
# System.Speech's desktop SAPI voices work without a network or an audio file.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice.SetOutputToNull()
    $english = $voice.GetInstalledVoices() | Where-Object {
        $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'en' -and
        $_.VoiceInfo.Name.StartsWith('Microsoft ')
    } | Select-Object -First 1
    if (!$english) { throw 'No local Microsoft English voice is installed.' }
    $voice.SelectVoice($english.VoiceInfo.Name)
    # SELECT_OUTPUT
    $voice.Speak($env:TARA_FIXED_REPLY)
} finally {
    $voice.Dispose()
}
"""


def _start(text: str, *, silent: bool) -> subprocess.Popen | None:
    if type(text) is not str or text not in _SAFE:
        return None
    root = os.environ.get("SystemRoot")
    if not root:
        return None
    system = Path(root) / "System32"
    exe = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not exe.is_absolute():
        return None
    # Keep credentials and application data out of the helper environment.
    keep = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "USERPROFILE",
            "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMDATA", "PROCESSOR_ARCHITECTURE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env["PATH"] = os.pathsep.join((str(system), str(exe.parent)))
    env["TARA_FIXED_REPLY"] = text
    output = "$voice.SetOutputToNull()" if silent else "$voice.SetOutputToDefaultAudioDevice()"
    command = _SCRIPT.replace("# SELECT_OUTPUT", output)
    try:
        return subprocess.Popen(
            [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-Command", command],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=system, env=env, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return None


def speak(text: str) -> subprocess.Popen | None:
    """Play an approved phrase asynchronously or quietly return None."""
    return _start(text, silent=False)
