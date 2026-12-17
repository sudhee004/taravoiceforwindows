"""Exercise the full panel/controller using in-memory events, no desktop or microphone."""
import os
os.environ["QT_QPA_PLATFORM"]="offscreen"
import time
from unittest.mock import patch, Mock
import window
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
import desktop
app=QApplication([])
app.setStyleSheet(window.CSS)
with patch.object(window,"foreground",return_value=None), patch.object(desktop.subprocess,"Popen") as launch:
    ui=window.Window()
    ui.show()
    app.processEvents()
    def settle():
        start=time.monotonic()
        while ui.job is not None:
            app.processEvents()
            ui.tick()
            time.sleep(.01)
            assert time.monotonic()-start<4,"Command did not finish"
    ui.on_speech({"event":"ready"})
    assert ui.card.state=="standby"
    ui.on_speech({"event":"wake"})
    assert ui.card.state=="listening"
    ui.on_speech({"event":"request","text":"open chrome and in that open gmail"})
    settle()
    assert launch.call_count==1 and launch.call_args.args[0][-1]=="https://mail.google.com/mail/"
    assert not ui.confirmbox.isVisible()
    ui.on_speech({"event":"stop"})
    assert ui.card.state=="listening"
    ui.on_speech({"event":"sleep"})
    assert ui.card.state=="standby"
    ui.field.setText("compose an email")
    ui.submit()
    settle()
    assert ui.engine.mail.active
    for s in ["test at example dot org","Review","Please review the file.","no"]:
        ui.request(s,"act")
        settle()
    assert ui.engine.mail.ready and ui.engine.mail.to=="test@example.org"
    ui.request("save draft","act")
    for _ in range(50):
        ui.tick()
        app.processEvents()
        if ui.confirmbox.isVisible():break
        time.sleep(.01)
    assert ui.confirmbox.isVisible()
    ui.decision(False)
    settle()
    assert not ui.confirmbox.isVisible()
    ui.clear_history()
    assert ui.engine.mail.active is False
    ui.close()
print("OK: voice state, current Gmail request only, local draft, approval cancellation, and close")
