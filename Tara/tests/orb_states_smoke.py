"""Offscreen widget regression. No microphone, model, desktop controls or sound."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
if "__file__" in globals():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from PySide6.QtWidgets import QApplication
import window
import voice_reply

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(window.CSS)
with patch.object(window, "foreground", return_value=None), \
     patch.object(window, "unlocked", return_value=True), \
     patch.object(voice_reply, "speak") as speech:
    ui = window.Window()
    ui.timer.stop()
    ui.show_orb()

    def expect(state):
        ui.orb.refresh()
        assert ui.orb._status == state, (state, ui.orb._status)
        app.processEvents()

    try:
        for state in ("off", "standby", "listening", "retry", "listening"):
            ui.card.set_state(state)
            expect(state)
        ui.rescue.busy = True
        expect("thinking")
        ui.rescue.busy = False
        ui.job = window.Job()
        expect("working")
        ui.job.thinking = True
        expect("thinking")
        ui.job.waiting = True
        expect("review")
        ui.job = None
        for cue in ("done", "error", "submitted"):
            ui.orb.flash(cue)
            expect(cue)
            ui.orb.clear_cue()
            expect("listening")
        # Route actual controller events using fake Windows responses.
        import desktop
        import time
        def run(text, expected):
            ui.request(text, "act")
            until=time.monotonic()+5
            while ui.job:
                ui.tick()
                assert time.monotonic()<until, "stuck controller"
                time.sleep(.005)
            expect(expected)
        with patch.object(desktop,"launch",return_value="Notepad is open."):
            run("open Notepad","done")
        with patch.object(desktop,"open_website",return_value="Requested Gmail in Chrome."):
            run("open Gmail","submitted")
        with patch.object(desktop,"launch",side_effect=ValueError("Example test error")):
            run("open Notepad","error")
        ui.orb.flash("done")
        ui.card.set_state("off")
        expect("off")
        speech.assert_not_called()
    finally:
        ui.rescue.busy = False
        ui.job = None
        ui.close()
print("OK: orb listening states, thinking, working, approval, transient cues and mute")
