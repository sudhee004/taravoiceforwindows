"""Run from Tara/app with the Qt runtime. No microphone, real app or live screen."""
import os
os.environ["QT_QPA_PLATFORM"]="offscreen"
from unittest.mock import patch,Mock
import time
import window,tiles,screen_task
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from layout_picker import Picker

app=QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(window.CSS)
with patch.object(window,"foreground",return_value=None),patch.object(window,"unlocked",return_value=True) as unlocked:
    ui=window.Window()
    ui.show()
    app.processEvents()
    def spin(test,seconds=6):
        start=time.monotonic()
        while not test():
            app.processEvents()
            ui.tick()
            time.sleep(.015)
            assert time.monotonic()-start<seconds,"UI timed out"
        app.processEvents()
    def idle():spin(lambda:ui.job is None)
    assert ui.card.state=="off"
    ui.expand()
    app.processEvents()
    assert ui.isMaximized()
    ui.expand()
    app.processEvents()
    assert not ui.isMaximized()
    selector=Picker(ui,ui.engine.layouts)
    assert selector.selected()==tiles.APPS[:4] and selector.kind=="grid"
    selector.select("halves")
    assert selector.selected()==tiles.APPS[:2]
    selector.inputs[1][1].setCurrentText("Chrome")
    assert not selector.apply.isEnabled()
    selector.inputs[1][1].setCurrentText("Brave")
    assert selector.apply.isEnabled()
    for kind in tiles.LAYOUTS:
        selector.select(kind)
        assert len(selector.selected())==len(tiles.LAYOUTS[kind][1])
    selector.reject()
    def pick_grid():
        widget=ui.picker
        if widget is None:
            QTimer.singleShot(20,pick_grid)
        else:
            widget.select("grid")
            widget.apply.click()
    with patch.object(tiles.Manager,"run",return_value="Verified placement") as layout:
        ui.on_speech({"event":"wake"})
        ui.on_speech({"event":"request","text":"split screen Chrome on the left and Brave on the right"})
        idle()
        assert layout.call_args.args[0]==tiles.Layout("halves",tiles.APPS[:2])
        QTimer.singleShot(25,pick_grid)
        ui.layoutbutton.click()
        idle()
        assert layout.call_args.args[0]==tiles.Layout("grid",tiles.APPS[:4])
        assert layout.call_count==2
        def pick_by_speech():
            if ui.picker:
                ui.on_speech({"event":"request","text":"Chrome left and Brave left"})
                assert ui.picker.isVisible()
                ui.on_speech({"event":"request","text":"Brave left and Chrome right"})
        QTimer.singleShot(100,pick_by_speech)
        QTimer.singleShot(2000,lambda:ui.picker.reject() if ui.picker else None)
        ui.layoutbutton.click()
        idle()
        assert layout.call_args.args[0]==tiles.Layout("halves",("Brave","Chrome"))
        assert layout.call_count==3
        ui.choose("guide")
        ui.request("split screen Chrome and Brave","guide")
        idle()
        assert layout.call_count==3
    ui.clear_history()
    calls=[]
    def stub(text,anchor,mode,stop,emit,confirm):
        assert mode=="guide"
        calls.append((text,anchor))
        if not confirm("Confirm synthetic capture?",timeout=2):return
        calls.append("approved")
        emit("status","Reading the approved app locally.")
        if not stop.wait(.15):emit("result","Synthetic guide answer")
    with patch.object(screen_task,"run",side_effect=stub):
        for how in ("reject","approve","stop","lock"):
            ui.screen_once.click()
            assert ui.screen_once.isChecked()
            ui.request("Find the blue control","guide")
            spin(lambda:ui.job and ui.job.waiting)
            assert not ui.screen_once.isChecked() and ui.confirmbox.isVisible()
            if how=="lock":
                unlocked.return_value=False
                ui.tick()
                unlocked.return_value=True
            elif how=="stop":ui.stop()
            elif how=="approve":
                ui.decision(True)
                spin(lambda:"Reading approved" in ui.modehint.text())
            else:ui.decision(False)
            idle()
            assert ui.screen_once.isEnabled() and not ui.confirmbox.isVisible()
        assert len(calls)==5 and calls.count("approved")==1
    ui.close()
print("OK: panel sizing, all layout choices, spoken request routing, duplicate prevention, one-shot access, approval, refusal, stop and lock")
