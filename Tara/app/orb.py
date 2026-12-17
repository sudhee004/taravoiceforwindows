"""Minimal voice surface for Tara. The full desktop panel stays hidden unless requested."""
from math import sin, cos, pi
import time
from PySide6.QtCore import Qt, QRectF, QPointF, QTimer, QPoint
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient, QLinearGradient
from PySide6.QtWidgets import (QWidget, QFrame, QMenu, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QScrollArea, QSizePolicy, QApplication)

class Review(QFrame):
    def __init__(self, controller):
        super().__init__(None,Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.controller=controller
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setObjectName("approval")
        self.setStyleSheet("QFrame#approval{background:#172029;border:1px solid #52606e;}"
            "QLabel{background:transparent;color:#ebf6fe;font-size:14px;}")
        self.setWindowTitle("Tara · Review")
        layout=QVBoxLayout(self)
        layout.setContentsMargins(16,15,16,15)
        layout.setSpacing(12)
        title=QLabel("Review this action")
        title.setStyleSheet("font-size:16px;font-weight:600;color:#91edd7;")
        layout.addWidget(title)
        self.message=QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignTop)
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.scroll=QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.message)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll)
        buttons=QHBoxLayout()
        cancel=QPushButton("Cancel")
        cancel.clicked.connect(lambda:self.controller.decision(False))
        approve=QPushButton("Allow once")
        approve.setObjectName("focus")
        approve.clicked.connect(lambda:self.controller.decision(True))
        buttons.addWidget(cancel)
        buttons.addWidget(approve)
        layout.addLayout(buttons)

    def present(self,orb,text):
        area=orb.screen().availableGeometry()
        width=min(420,area.width()-24)
        self.message.setText(str(text))
        height=max(160,min(area.height()-20,370,self.message.heightForWidth(width-48)+125))
        self.resize(width,height)
        x=max(area.left(),min(area.right()-width,orb.geometry().center().x()-width//2))
        y=orb.geometry().bottom()+5
        if y+height>area.bottom():y=max(area.top(),orb.y()-height-5)
        self.move(x,y)
        self.scroll.verticalScrollBar().setValue(0)
        self.show()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:self.controller.decision(False)
        else:super().keyPressEvent(event)

    def closeEvent(self,event):
        if self.controller.job and self.controller.job.waiting:self.controller.decision(False)
        event.accept()


class Orb(QWidget):
    def __init__(self,controller):
        super().__init__(None, Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint|
                         Qt.WindowType.WindowDoesNotAcceptFocus|Qt.WindowType.Tool)
        self.controller=controller
        self.setWindowTitle("Tara")
        self.setAccessibleName("Tara voice")
        self.setWindowIcon(controller.windowIcon())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(60,60)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.review=Review(controller)
        self._phase=0.0
        self.clear_cue()
        self._amp=0.0
        self._status=None
        self._drag=None
        self._moved=False
        self._last_draw=None
        self._timer=QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(33)
        bounds=controller.screen().availableGeometry()
        self.move(bounds.center().x()-30,bounds.top()+6)
        self.refresh()

    def clear_cue(self):
        self._cue=None
        self._cue_until=0

    def flash(self,state):
        if state not in ("done","submitted","error"):return
        if self.controller.card.state not in ("listening","standby"):return
        self._cue=state
        self._cue_until=time.monotonic()+(1.7 if state=="error" else 1.15)
        self.refresh()

    def refresh(self):
        ui=self.controller
        if ui.stopped:return
        now=time.monotonic()
        if ui.card.state in ("off","starting","retry") or now>=self._cue_until:
            self.clear_cue()
        if ui.job and ui.job.waiting:state="review"
        elif ui.card.state in ("off","retry","starting"):state=ui.card.state
        elif ui.job:state="thinking" if ui.job.thinking else "working"
        elif getattr(ui,"decoding",False):state="thinking"
        elif self._cue:state=self._cue
        elif getattr(ui,"notice_until",0)>now:state="repeat"
        else:state=ui.card.state
        if self._status!=state:
            self._status=state
            self._since=now
            label={"standby":"Waiting for Hey Tara","listening":"Listening","off":"Muted",
                   "retry":"Reconnecting","starting":"Starting the microphone",
                   "thinking":"Understanding the request","working":"Working",
                   "review":"Paused for approval","repeat":"Please repeat that",
                   "error":"Could not complete the task","submitted":"Request passed to Windows",
                   "done":"Result verified"}.get(state,"Tara")
            self.setAccessibleDescription(label)
        target=min(1.0,(max(0,ui.card.level-1)/36)**.55) if state=="listening" else 0.0
        self._amp+=(target-self._amp)*(.5 if target>self._amp else .20)
        self._phase=now-self._since
        motion=state in ("working","starting","thinking","retry") or (
            state in ("error","repeat","submitted","done") and self._phase<.55) or self._amp>.02
        frame=(state,round(self._amp,2),self._phase if motion else 0)
        if frame!=self._last_draw:self.update()
        self._last_draw=frame

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        state=self._status
        t=self._phase
        if state in ("error","repeat") and t<.35:
            p.translate(2.6*sin(t*2*pi/.35)*(1-t/.35),0)
        center=QPointF(30,30)
        accent={"listening":"#60eed2","thinking":"#b6a0ff","working":"#7ec6ff",
                "submitted":"#80c6ff","done":"#56e5a1","review":"#ffbd55",
                "repeat":"#ffba68","error":"#ff7193","retry":"#ff8295","off":"#99a8ba"}
        color=QColor(accent.get(state,"#d4dfef"))
        def pen(col,width):
            stroke=QPen(QColor(col),width)
            stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(stroke)
        def circle(r):p.drawEllipse(center,r,r)
        def line(x,y,a,b):p.drawLine(QPointF(x,y),QPointF(a,b))
        p.setPen(Qt.PenStyle.NoPen)
        shadow=QRadialGradient(QPointF(30,32),28)
        shadow.setColorAt(0,QColor(6,15,31,210))
        shadow.setColorAt(.64,QColor(6,15,31,140))
        shadow.setColorAt(1,QColor(6,15,31,0))
        p.setBrush(shadow)
        p.drawEllipse(QPointF(30,32),28,28)
        radius=15.8 if state in ("standby","off") else 17.5
        if state=="listening":radius+=1.9*self._amp
        if state=="done" and t<.32:radius+=1.3*sin(pi*t/.32)
        ring=radius+3
        p.setBrush(Qt.BrushStyle.NoBrush)
        if state=="listening" and self._amp>.02:
            # Two outward pulses reflect real input. Silence produces no motion.
            for offset in (0,.5):
                phase=(t*1.45+offset)%1
                ripple=QColor(color)
                ripple.setAlphaF(min(1.,(1-phase)*self._amp*.96))
                pen(ripple,1.65)
                circle(ring+1.6+phase*5.2)
        if state in ("working","starting","retry","thinking"):
            track=QColor(color)
            track.setAlpha(75)
            pen(track,1.25)
            circle(ring)
            start=90-t*(310 if state=="working" else 190)
            for offset,length,width,alpha in ((0,68,2.6,255),(70,52,2.2,175),(124,43,1.7,100)):
                stroke=QColor(color)
                stroke.setAlpha(alpha)
                pen(stroke,width)
                p.drawArc(QRectF(30-ring,30-ring,ring*2,ring*2),int((start+offset)*16),length*16)
        else:
            pen(color,1.2 if state=="standby" else 2.1)
            circle(ring)
        disk=QLinearGradient(22,12,36,48)
        disk.setColorAt(0,QColor("#ffffff" if state!="off" else "#dae1eb"))
        disk.setColorAt(1,QColor("#eef4ff" if state!="off" else "#abbacc"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(disk)
        circle(radius)
        if state=="thinking":
            p.setBrush(QColor("#7556ca"))
            for i in range(3):
                q=(sin(t*6.6-i*1.1)+1)*.5
                p.drawEllipse(QPointF(23+7*i,31-2.6*q),1.7+.75*q,1.7+.75*q)
        elif state=="working":
            p.setBrush(QColor("#337bcc"))
            p.drawEllipse(QPointF(30+6*cos(t*5),30+6*sin(t*5)),2.7,2.7)
        elif state=="done":
            pen("#0b8961",3.2)
            first=min(1.,t/.10)
            second=max(0.,min(1.,(t-.10)/.16))
            line(22,30,22+5.5*first,30+5*first)
            if second>0:line(27.5,35,27.5+10.5*second,35-11*second)
        elif state=="submitted":
            pen("#286cb7",2.65)
            delta=max(0.,1-t/.28)**2*3
            p.translate(-delta,delta)
            line(24,36,36,24)
            line(25,24,36,24)
            line(36,24,36,35)
        elif state=="review":
            pen("#b46b0c",4)
            line(26,24,26,36)
            line(34,24,34,36)
        elif state in ("error","retry","repeat"):
            pen("#c43259" if state!="repeat" else "#b06511",3.5)
            line(30,22.5,30,31)
            p.drawPoint(QPointF(30,37))
        elif state=="off":
            pen("#465570",2.8)
            line(24,36,36,24)
        p.end()

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self._drag=event.globalPosition().toPoint()-self.pos()
            self._moved=False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self,event):
        if self._drag is None:return
        pos=event.globalPosition().toPoint()-self._drag
        if not self._moved and (pos-self.pos()).manhattanLength()<5:return
        self._moved=True
        screen=QApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
        r=screen.availableGeometry()
        self.move(max(r.left(),min(r.right()-59,pos.x())),max(r.top(),min(r.bottom()-59,pos.y())))

    def mouseReleaseEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton or self._drag is None:return
        self._drag=None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if not self._moved:
            ui=self.controller
            if ui.job or getattr(ui,"decoding",False):ui.stop()
            else:ui.voice(not ui.voice_wanted)

    def contextMenuEvent(self,event):
        ui=self.controller
        menu=QMenu(self)
        menu.addAction("Mute" if ui.voice_wanted else "Resume voice",lambda:ui.voice(not ui.voice_wanted))
        stop=menu.addAction("Stop task",ui.stop)
        stop.setEnabled(bool(ui.job or getattr(ui,"decoding",False)))
        menu.addSeparator()
        menu.addAction("Show activity",ui.reveal_activity)
        sound=menu.addAction("Spoken feedback")
        sound.setCheckable(True);sound.setChecked(ui.audible)
        sound.toggled.connect(ui.toggle_feedback)
        menu.addAction("Start at sign-in…",ui.sign_in)
        menu.addSeparator()
        menu.addAction("Quit Tara",ui.close)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def shutdown(self):
        self._timer.stop()
        self.review.hide()
        self.hide()
