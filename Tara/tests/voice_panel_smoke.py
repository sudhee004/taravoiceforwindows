"""End-to-end widget tests. Only synthetic PCM. No mic, audio playback or desktop actions."""
from array import array
import base64
import os
import time
import sys
from pathlib import Path
from unittest.mock import Mock,patch
import threading
os.environ["QT_QPA_PLATFORM"]="offscreen"
sys.path.insert(0,str(Path.cwd().parent/"tests"))
from PySide6.QtWidgets import QApplication
import window,engine,desktop,tiles,speech_intent,voice_reply
from test_second_ear import synthesized

app=QApplication([])
app.setStyleSheet(window.CSS)
app.setStyle("Fusion")
with patch.object(window,"foreground",return_value=None),patch.object(window,"unlocked",return_value=True) as unlocked, \
     patch.object(desktop,"launch",return_value="Notepad is open.") as launch, \
     patch.object(voice_reply,"speak",return_value=None) as speak, \
     patch.object(tiles.Manager,"run",return_value="Verified test layout") as place:
    ui=window.Window()
    ui.engine.model.ask=Mock(side_effect=AssertionError("Unexpected model request"))
    ui.show_orb()
    def spin(condition,timeout=8):
        deadline=time.monotonic()+timeout
        while not condition():
            app.processEvents()
            ui.tick()
            if time.monotonic()>deadline:raise AssertionError("Timed out")
            time.sleep(.015)
        app.processEvents()
    def idle():spin(lambda:not ui.job and not ui.decoding)
    def request(text):ui.on_speech({"event":"request","text":text})
    app.processEvents()
    assert ui.orb.isVisible() and not ui.isVisible() and not ui.orb.review.isVisible()
    assert not ui.layoutbutton.isVisible() and not ui.modebar.isVisible()
    # Verify real launcher routing without opening a device or claiming the actual user's lock.
    with patch.object(ui,"voice") as voice:
        ui.begin_voice(["--muted"])
        ui.begin_voice(["--inspect-ui"])
        ui.begin_voice(["--sign-in","muted"])
        voice.assert_not_called()
        ui.begin_voice([])
        voice.assert_called_once_with(True,direct=True)
    class Dummy:
        def __init__(self):self.ended=False
        def poll(self):return 0 if self.ended else None
        def terminate(self):self.ended=True
    ui.proc=Dummy();ui.voice_wanted=True
    ui.listener_started=time.monotonic()
    ui.on_speech({"event":"ready","direct":True,"dictation":True})
    ui.on_speech({"event":"level","level":37})
    assert ui.card.state=="listening" and ui.card.level==37
    ui.orb.refresh()
    assert ui.orb._status=="listening"
    for bad in ["BO","as","will plan will put me as close","he got a new job","open","open the"]:
        request(bad)
        assert not ui.job and not ui.decoding
    assert not ui.engine.draft
    ui.engine.model.ask.assert_not_called()
    try:
        engine.validate_generated({"steps":[{"op":"draft","value":""}]},"will plan will put me as close")
        raise AssertionError("Unrequested draft")
    except ValueError:pass
    for bad in ("allow once","send now","yes","delete my draft","click Send","post this","open Chrome or Brave","BO"):
        assert not speech_intent.rescue_command(bad),bad
    request("open note pad")
    idle()
    launch.assert_called_once_with("Notepad")
    assert ui.orb.isVisible() and not ui.isVisible()
    assert speak.called

    # Successful voice requests must not deafen the next grammar command.
    def common_notepad():
        launch.reset_mock()
        ui.on_speech({"event":"request","source":"common","text":"open Notepad"})
        idle()
        launch.assert_called_once_with("Notepad")
        assert ui.card.state=="listening"

    ui.speaker=Dummy()
    ui.echo_until=0
    common_notepad()
    ui.silence_reply()
    assert ui.speaker is None

    # Late dictation can echo a status after synthesis finishes. Ignore the
    # cue without scheduling another audible retry or suppressing a real command.
    ui.last_cue="The result is on screen."
    ui.echo_until=time.monotonic()+.5
    launch.reset_mock()
    speak.reset_mock()
    with patch.object(ui,"repeat_request") as retry,patch.object(ui,"recover") as recover:
        ui.on_speech({"event":"request","source":"dictation","text":ui.last_cue})
        assert not ui.job and not ui.decoding
        retry.assert_not_called()
        recover.assert_not_called()
        speak.assert_not_called()
        launch.assert_not_called()
    ui.echo_until=time.monotonic()+.5
    common_notepad()
    ui.echo_until=0
    ui.last_cue=""

    # Stop cancels only the current job. Explicit sleep changes wake state.
    active=window.Job(spoken=True)
    ui.job=active
    listener=ui.proc
    ui.on_speech({"event":"stop"})
    assert active.cancel.is_set() and active.answer.is_set() and not ui.job
    assert ui.proc is listener and ui.card.state=="listening"
    common_notepad()
    ui.on_speech({"event":"sleep"})
    assert ui.card.state=="standby" and not ui.job
    with patch.object(ui,"stop") as stop_job:
        ui.on_speech({"event":"stop","standby":True})
        stop_job.assert_not_called()
    assert ui.proc is listener and ui.card.state=="standby"
    ui.on_speech({"event":"wake"})
    assert ui.card.state=="listening"
    common_notepad()
    ui.echo_until=0
    ui.last_cue=""

    request("split screen Chrome on the left and Brave on the right")
    idle()
    assert place.call_args.args[0]==tiles.Layout("halves",("Chrome","Brave"))
    request("open Chrome Brave WhatsApp and ChatGPT")
    idle()
    assert place.call_args.args[0]==tiles.Layout("grid",tiles.APPS[:4])
    assert not ui.isVisible() and not ui.picker
    request("open example dot org")
    spin(lambda:ui.job and ui.job.waiting)
    assert ui.orb.review.isVisible() and not ui.isVisible()
    ui.on_speech({"event":"request","text":"allow once","fallback":True})
    assert ui.job.waiting
    ui.decision(False)
    idle()
    assert not ui.orb.review.isVisible()
    if os.getenv("TARA_TEST_WHISPER")=="1":
        from second_ear import Ear
        data=array("h",synthesized()[1])
        pcm=array("h",(int(n/64) for n in data)).tobytes()
        launch.reset_mock()
        started=time.monotonic()
        ui.on_speech(dict(event="request",source="dictation",text="BO",pcm=base64.b64encode(pcm).decode("ascii"),rate=16000))
        assert ui.decoding
        spin(lambda: not ui.job and not ui.decoding,50)
        launch.assert_called_once_with("Notepad")
        print(f"Quiet synthetic command recovered by the local recognizer and routed to the simulated launcher in {time.monotonic()-started:.2f}s")
    ui.engine.model.ask.assert_not_called()
    # Stale actions cannot survive stop or an intervening request.
    launch.reset_mock()
    ui.rescue.close()
    ui.rescue.ear=Mock()
    pending=threading.Event()
    ui.rescue.ear.transcribe.side_effect=lambda raw,rate:pending.wait(1) and "Open Notepad"
    clipped=dict(event="retry",reason="confidence",pcm=base64.b64encode(b"\x01\0"*8000).decode("ascii"),rate=16000)
    ui.on_speech(clipped)
    assert ui.decoding
    ui.stop()
    pending.set()
    spin(lambda:not ui.rescue.running)
    ui.tick()
    launch.assert_not_called()
    # Stop on lock, resume only in standby. Explicit mute prevents restart.
    proc=ui.proc
    unlocked.return_value=False
    ui.tick()
    assert proc.ended and ui.suspended
    unlocked.return_value=True
    with patch.object(ui,"voice") as voice:
        ui.voice_health()
        voice.assert_called_once_with(True,direct=False)
    ui.voice(False)
    assert not ui.voice_wanted
    ui.tick()
    ui.close()
    assert not ui.orb.isVisible() and not ui.orb.review.isVisible()
print("OK: auto launch, orb-only UI, measured audio, unclear speech, voice splits, confirmation, stop, mute, screen lock and cleanup")
