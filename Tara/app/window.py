"""Tara desktop. All UI operations run on the Qt main thread."""
from __future__ import annotations
import ctypes
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from math import sin,cos,pi,exp
from pathlib import Path
import sys,os,time
import subprocess,threading,queue,json
from PySide6.QtCore import QLockFile,Qt,QRectF,QPointF,QTimer,QSize,QEvent
from PySide6.QtGui import (QColor,QPainter,QPainterPath,QIcon,QPixmap,QPen,QBrush,QLinearGradient,
    QRadialGradient,QFont,QKeySequence,QShortcut,QGuiApplication,QAction)
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QHBoxLayout,QVBoxLayout,
    QLabel,QLineEdit,QPushButton,QToolButton,QScrollArea,QSizePolicy,QMenu,QMessageBox,QButtonGroup,
    QCheckBox,QDialog,QDialogButtonBox,QSizeGrip)
from engine import Engine,SECRET
import speech_intent
from desktop import powershell,foreground
from local_model import ROOT,HERE,QUIET

Q=Qt
CENTER=Qt.AlignmentFlag.AlignCenter
MINT="#77edce"
SKY="#75b4ff"
MUTED="#a4adbf"
INK="#f0f5fa"
BG="#11141b"
CSS="""
QMainWindow,QDialog,QMenu{background:#11141b;color:#eef3fc}
QWidget{background:transparent;color:#eef3fc;font-family:'Segoe UI';font-size:14px;}
QPushButton,QToolButton{background:transparent;border:0;border-radius:9px;padding:5px 10px;font-weight:600;}
QPushButton:hover,QToolButton:hover{background:#29303c;}
QPushButton:pressed{background:#30374a}
QPushButton:focus,QToolButton:focus{border:1px solid #75b4ff}
QPushButton#focus{color:#0a2523;background:#82f1d2;border-radius:12px;padding:8px 15px;}
QPushButton#focus:hover{background:#a5ffe4}
QPushButton#standby{background:#26354a;color:#cfebff;padding:8px 13px;border-radius:12px}
QPushButton#danger{color:#ffbabb;background:#3a252e;border-radius:9px;padding:6px 12px;}
QPushButton#danger:hover{background:#543240}
QPushButton#danger:disabled{background:#1e232e;color:#979fb0;}
QPushButton#mode{font-size:14px;color:#a7b1c3;padding:7px 14px;}
QPushButton#mode:checked{background:#323b4c;color:#f6fbff;}
QFrame#bar {background:#1d232e;border-radius:12px;}
QFrame#prompt{background:#1b202a;border:1px solid #384354;border-radius:16px}
QFrame#prompt[editing=true]{border:1px solid #78e5cb;}
QLineEdit{background:transparent;border:none;padding:1px 4px;font-size:15px;selection-background-color:#356c82;}
QScrollArea{border:none}
QScrollBar:vertical{background:transparent;width:6px;margin:1px;}
QScrollBar::handle:vertical{background:#414c60;min-height:25px;border-radius:3px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent}
QMenu{padding:6px;border:1px solid #3d4657;border-radius:10px}
QMenu::item{padding:8px 24px 8px 16px;border-radius:6px}
QMenu::item:selected{background:#344050}
QMenu::separator{height:1px;background:#384150;margin:6px 0}
QToolTip{background:#2e3947;color:white;border:none;padding:5px;}
QFrame#review{background:#282722;border:1px solid #5b513a;border-radius:12px;}
QCheckBox{spacing:10px;padding:6px;}
"""
def icon(name,color=INK,size=24):
    pix=QPixmap(size*3,size*3)
    pix.fill(Q.GlobalColor.transparent)
    p=QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size/8,size/8)
    pen=QPen(QColor(color),1.85,Q.PenStyle.SolidLine,Q.PenCapStyle.RoundCap,Q.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    line=lambda x,y,z,w:p.drawLine(QPointF(x,y),QPointF(z,w))
    if name=="logo":
        grad=QLinearGradient(3,3,20,21)
        grad.setColorAt(0,QColor("#a0ffdb"));grad.setColorAt(.55,QColor("#5ce1cc"));grad.setColorAt(1,QColor("#6596ff"))
        p.setBrush(grad);p.setPen(Q.PenStyle.NoPen)
        for x,y,r in ((10.5,13.4,10.1),(19.4,4.8,4.2)):
            path=QPainterPath();path.moveTo(x,y-r)
            for a in (0,pi/2,pi,3*pi/2):
                def v(i,j):return QPointF(x+r*(i*cos(a)-j*sin(a)),y+r*(j*cos(a)+i*sin(a)))
                path.cubicTo(v(.14,-.29),v(.29,-.14),v(1,0))
            p.drawPath(path)
    elif name=="layouts":
        for x in (3,14):
            for y in (3,14):
                p.drawRoundedRect(QRectF(x,y,7,7),1.3,1.3)
    elif name=="mic":
        p.drawRoundedRect(QRectF(9,2,6,12),3,3)
        path=QPainterPath(QPointF(5,10));path.cubicTo(5,20,19,20,19,10);p.drawPath(path)
        line(12,18,12,22);line(9,22,15,22)
    elif name=="send":
        line(12,20,12,4);line(5,11,12,4);line(12,4,19,11)
    elif name=="stop":
        p.setBrush(QColor(color));p.drawRoundedRect(QRectF(6,6,12,12),2,2)
    elif name=="settings":
        for x,y in ((8,6),(16,12),(10,18)):
            line(3,y,x-3,y);line(x+3,y,21,y);p.drawEllipse(QPointF(x,y),2.3,2.3)
    elif name=="expand":
        p.drawRoundedRect(QRectF(5,5,14,14),2,2)
    elif name=="min":line(5,12,19,12)
    elif name=="close":line(6,6,18,18);line(6,18,18,6)
    elif name=="tick":line(5,12,10,17);line(10,17,20,7)
    elif name=="arrow":line(4,12,20,12);line(14,6,20,12);line(14,18,20,12)
    elif name=="sound":
        for x,h in [(4,3),(9,7),(14,5),(19,2)]:line(x,12-h,x,12+h)
    elif name=="pin":
        path=QPainterPath();path.moveTo(8,4)
        for x,y in [(17,4),(16,11),(19,14),(5,14),(8,11),(8,4)]:path.lineTo(x,y)
        p.drawPath(path);line(12,14,12,21)
    p.end();pix.setDevicePixelRatio(3)
    return QIcon(pix)


def layout(parent,row=False,margin=0,gap=0):
    lay=(QHBoxLayout if row else QVBoxLayout)(parent)
    lay.setContentsMargins(*((margin,)*4 if isinstance(margin,int) else margin));lay.setSpacing(gap)
    return lay

def label(value,size=14,color=INK,weight=400,wrap=False):
    l=QLabel()
    l.setTextFormat(Qt.TextFormat.PlainText);l.setText(value)
    l.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{weight};")
    l.setWordWrap(wrap)
    return l

def button(text,func,key="",glyph=None,color=INK,sz=17):
    b=QPushButton(text)
    b.setCursor(Q.CursorShape.PointingHandCursor)
    if key:b.setObjectName(key)
    if glyph:
        b.setIcon(icon(glyph,color,sz));b.setIconSize(QSize(sz,sz))
    b.clicked.connect(lambda checked=False:func())
    return b


class VoiceCard(QFrame):
    def __init__(self,toggle):
        super().__init__()
        self.phase=0
        self.level=0
        self.last_sample=0
        self.state="off"
        self.setFixedHeight(161)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        area=layout(self,False,(19,15,19,15))
        top=QHBoxLayout();top.setSpacing(8)
        self.dot=label("●",11,"#91a2b8")
        self.stateTitle=label("",14,INK,600)
        top.addWidget(self.dot);top.addWidget(self.stateTitle);top.addStretch(1)
        self.local=label("ON DEVICE",10,"#99b2cc",650)
        top.addWidget(self.local)
        area.addLayout(top);area.addStretch()
        bottom=QHBoxLayout();bottom.setSpacing(10)
        self.hint=label("",13,"#c2cfe0",450,True)
        bottom.addWidget(self.hint,1)
        self.action=button("",toggle,"focus","mic","#0b2d28",17)
        self.action.setMinimumHeight(37);bottom.addWidget(self.action)
        area.addLayout(bottom)
        self.timer=QTimer(self);self.timer.timeout.connect(self.animate)
        self.set_state("off")

    def set_state(self,state):
        self.state=state
        title,hint,caption,col={
          "off":("Microphone off","Voice is paused for this session.","Resume voice","#92a6bb"),
          "retry":("Reconnecting","Waiting for Windows speech…","Mute",SKY),
          "starting":("Starting microphone","Connecting to Windows speech…","Cancel",SKY),
          "standby":("Listening for “Hey Tara”","Say my name, then your request.","Mute",MINT),
          "listening":("Listening","Speak now. Say “stop” to cancel.","Mute",MINT)}[state]
        self.stateTitle.setText(title);self.hint.setText(hint)
        self.dot.setStyleSheet(f"color:{col};font-size:12px")
        self.action.setText(" "+caption)
        self.action.setObjectName("focus" if state=="off" else "standby")
        self.action.setIcon(icon("mic" if state=="off" else "sound","#0b2d28" if state=="off" else MINT,17))
        self.action.style().unpolish(self.action);self.action.style().polish(self.action)
        if state not in ("standby","listening"):
            self.level=0
            self.last_sample=0
            self.local.setText("ON DEVICE")
        if state!="off":self.timer.start(65 if state=="listening" else 120)
        else:self.timer.stop();self.phase=0
        self.update()

    def signal_level(self,value):
        if self.state not in ("standby","listening"):return
        if type(value) not in (int,float) or not 0<=value<=100:return
        self.level=int(value)
        self.last_sample=time.monotonic()
        self.local.setText(f"MIC  {self.level}%   ·   ON DEVICE")
        self.update()

    def animate(self):
        if self.last_sample and time.monotonic()-self.last_sample>1.2:
            self.level=0
            self.local.setText("MIC  —   ·   ON DEVICE")
        if self.level:self.phase+=.09+.13*self.level/100
        self.update()
    def paintEvent(self,e):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w,h=self.width(),self.height()
        box=QRectF(.8,.8,w-1.6,h-1.6)
        g=QLinearGradient(0,0,w,h);g.setColorAt(0,QColor("#182e33"));g.setColorAt(.52,QColor("#172535"));g.setColorAt(1,QColor("#22243e"))
        p.setPen(QPen(QColor("#334455"),1));p.setBrush(g);p.drawRoundedRect(box,20,20)
        fade=QRadialGradient(w*.47,72,w*.47);fade.setColorAt(0,QColor(61,136,208,34));fade.setColorAt(1,QColor(60,83,140,0))
        p.setPen(Q.PenStyle.NoPen);p.setBrush(fade);p.drawRoundedRect(box,20,20)
        # The active envelope follows Windows input. No synthetic pulse in silence.
        for j in range(14):
            path=QPainterPath()
            a=j/13;phase=self.phase
            for x in range(0,w+3,2):
                t=min(1,x/w)
                envelope=abs(sin(pi*t))**1.45
                amp=1+22*(self.level/100)**.5 if self.state in ("listening","standby") else 6
                y=74+amp*envelope*(sin(t*12+phase+2.4*a)+.44*sin(t*20-1.4*phase-3*a))+(a-.5)*9*envelope
                if not x:path.moveTo(0,y)
                else:path.lineTo(x,y)
            color=QLinearGradient(0,0,w,0)
            opacity=round(45+115*abs(a-.55))
            for pos,r,g,b in ((0,89,207,192),(.25,92,252,205),(.52,97,206,249),(.76,137,146,255),(1,154,129,253)):
                color.setColorAt(pos,QColor(r,g,b,opacity if 0<pos<1 else 4))
            p.setPen(QPen(QBrush(color),1.25));p.setBrush(Q.BrushStyle.NoBrush);p.drawPath(path)
        p.end()


class Header(QFrame):
    def mouseDoubleClickEvent(self,e):
        if e.button()==Q.MouseButton.LeftButton:self.window().expand()

    def mousePressEvent(self,e):
        if e.button()==Q.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Tara · Local")
        self.setWindowIcon(icon("logo",size=48))
        self.setWindowFlags(Q.WindowType.Window|Q.WindowType.FramelessWindowHint|Q.WindowType.WindowMinimizeButtonHint)
        self.setAttribute(Q.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(426)
        self.manual_size=False
        self.q=queue.Queue();self.engine=Engine();self.serial=threading.Lock()
        self.job=None;self.proc=None;self.anchor=None;self.last_focus=0;self.stopped=False
        self.replies=[];self.indicator=None;self.pin=False;self.mode="act";self.speaker=None
        self.voice_wanted=False;self.suspended=False;self.retry_at=0;self.voice_failures=0
        self.listener_started=0;self.voice_error="";self.limited=False
        self.audio_lock=QLockFile(str(ROOT/".tmp"/"tara-microphone.lock"))
        self.audio_lock.setStaleLockTime(0)
        self.audible=True;self.echo_until=0;self.from_speech=False
        self.last_cue="";self.reply_deadline=0;self.resume_direct=False
        self.orb=None
        self.notice_until=0
        self.rescue=speech_intent.Rescue(self.q)
        self.use_boost=True
        self.panel=self
        self.outer=layout(self,False,(19,12,19,15),12)
        head=Header();head.setFixedHeight(36)
        row=layout(head,True,0,5)
        mark=QLabel();mark.setPixmap(icon("logo",size=31).pixmap(31,31));row.addWidget(mark)
        row.addWidget(label("Tara",22,INK,700));row.addStretch()
        self.tools={}
        self.picker=None
        self.layoutbutton=button(" Layouts",self.pick_layout,"","layouts",MINT,15)
        self.layoutbutton.setStyleSheet("color:#c2d8e6;font-size:13px;padding:5px 7px;")
        self.layoutbutton.setToolTip("Arrange apps or restore window positions")
        row.addWidget(self.layoutbutton)
        for glyph,title,func in (("pin","Keep on top",self.toggle_pin),("settings","Settings and help",self.settings),("min","Minimize",self.showMinimized),("expand","Maximize or restore",self.expand),("close","Close Tara",self.close)):
            b=button("",func,"",glyph,MUTED,18);b.setFixedSize(29,29);b.setStyleSheet("padding:0")
            b.setToolTip(title);b.setAccessibleName(title);row.addWidget(b);self.tools[glyph]=b
        self.outer.addWidget(head)
        self.card=VoiceCard(lambda:self.voice(not self.voice_wanted))
        self.outer.addWidget(self.card)
        bar=QFrame();bar.setObjectName("bar");self.modebar=bar
        modes=layout(bar,True,4,4);self.buttons={}
        for name,title in (("act","Take action"),("guide","Guide me")):
            b=button(title,lambda n=name:self.choose(n),"mode")
            b.setCheckable(True);b.setChecked(name=="act");b.setMinimumHeight(33);self.buttons[name]=b;modes.addWidget(b,1)
        self.outer.addWidget(bar)
        self.modehint=label("Tara asks before saving screenshots or opening files.",12,MUTED,400,True)
        self.screen_once=QPushButton("Use screen")
        self.screen_once.setCheckable(True)
        self.screen_once.setCursor(Q.CursorShape.PointingHandCursor)
        self.screen_once.setStyleSheet("""
            QPushButton {color:#bdd0e3;background:#1c2531;border:1px solid #35485e;font-size:12px;padding:5px 9px;}
            QPushButton:hover {border:1px solid #83b4eb;}
            QPushButton:checked {color:#a5f9dd;background:#1a3b37;border:1px solid #66d9bc;}
            QPushButton:disabled {color:#96a9be;background:#17222c;}
        """)
        self.screen_once.setToolTip("Read visible windows of one app for the next request only. Requires approval.")
        self.screen_once.toggled.connect(lambda _:self.hint())
        info=QHBoxLayout();info.setSpacing(9);info.addWidget(self.screen_once)
        info.addWidget(self.modehint,1);self.outer.addLayout(info)
        self.hint()
        self.stage=QFrame();section=layout(self.stage,False,0,7)
        news=QHBoxLayout();news.setSpacing(5)
        news.addWidget(label("Activity",15,INK,650));news.addStretch()
        self.clearbutton=button("Clear",self.clear_history);self.clearbutton.setStyleSheet("color:#a6b3c6;font-size:12px")
        news.addWidget(self.clearbutton)
        self.stopbutton=button(" Stop",self.stop,"danger","stop","#ff949c",12)
        self.stopbutton.setEnabled(False)
        self.stopbutton.setToolTip("Cancel the task (Esc)")
        news.addWidget(self.stopbutton)
        section.addLayout(news)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Q.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.feed=QWidget();self.rows=layout(self.feed,False,(0,0,6,0),6)
        self.rows.addStretch()
        self.scroll.setWidget(self.feed);section.addWidget(self.scroll)
        self.outer.addWidget(self.stage,1)
        self.stage.hide()
        self.confirmbox=QFrame();self.confirmbox.setObjectName("review")
        approval=layout(self.confirmbox,False,10,6)
        self.reason=label("",13,"#ffeac0",500,True)
        self.reason.setTextInteractionFlags(Q.TextInteractionFlag.TextSelectableByMouse)
        reviewscroll=QScrollArea();reviewscroll.setWidgetResizable(True);reviewscroll.setWidget(self.reason);reviewscroll.setMaximumHeight(98);reviewscroll.setMinimumHeight(65)
        approval.addWidget(reviewscroll)
        opts=QHBoxLayout();opts.addWidget(button("Cancel",lambda:self.decision(False)))
        self.allowbutton=button("Allow once",lambda:self.decision(True),"focus")
        opts.addWidget(self.allowbutton);approval.addLayout(opts)
        self.outer.addWidget(self.confirmbox);self.confirmbox.hide()
        draft=QFrame();draft.setObjectName("prompt");draft.setFixedHeight(54)
        box=layout(draft,True,(12,5,7,5),6)
        self.field=QLineEdit();self.field.setPlaceholderText("Ask Tara to do something…")
        self.field.setMaxLength(1200);self.field.returnPressed.connect(self.submit)
        self.field.setAccessibleName("Request");box.addWidget(self.field,1)
        self.go=button("",self.submit,"focus","send","#0a2825",19);self.go.setFixedSize(37,37);self.go.setStyleSheet("padding:0;")
        self.go.setAccessibleName("Submit request");box.addWidget(self.go)
        self.outer.addWidget(draft)
        self.go.setToolTip("Send request (Enter)")
        self.foot=label("On this PC   ·   Ready",12,MUTED)
        bottom=QHBoxLayout()
        bottom.addWidget(self.foot,1)
        self.grip=QSizeGrip(self);self.grip.setToolTip("Resize Tara")
        self.grip.setFixedSize(18,18);self.grip.installEventFilter(self)
        bottom.addWidget(self.grip)
        self.outer.addLayout(bottom)
        self.escape=QShortcut(QKeySequence("Escape"),self);self.escape.activated.connect(self.stop)
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(90)
        self.field.setFocus()
        self.resize(465,411)
        geometry=QGuiApplication.primaryScreen().availableGeometry()
        self.move(geometry.right()-self.width()-30,geometry.top()+34)

    def paintEvent(self,e):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#343e4e"),1.25));p.setBrush(QColor(BG))
        p.drawRoundedRect(QRectF(1,1,self.width()-2,self.height()-2),21,21);p.end()

    def choose(self,name):
        self.mode=name
        for k,b in self.buttons.items():b.setChecked(k==name)
        self.hint()
        self.field.setPlaceholderText("Ask Tara to do something…" if name=="act" else "What would you like help with?")

    def expand(self):
        if self.isMaximized():self.showNormal()
        else:self.showMaximized()

    def eventFilter(self,obj,event):
        if obj is getattr(self,"grip",None) and event.type()==QEvent.Type.MouseButtonPress:
            self.manual_size=True
        return super().eventFilter(obj,event)

    def hint(self):
        if self.job and self.job.screen:
            self.screen_once.setText("Screen task")
            self.modehint.setText("One app only. Stop ends the session.")
            return
        self.screen_once.setText("✓ Screen on" if self.screen_once.isChecked() else "Use screen")
        if self.screen_once.isChecked():
            self.modehint.setText("Next request only. Approve app access first.")
        else:
            self.modehint.setText("Screen off. Files and captures need approval." if self.mode=="act"
                                  else "Get guidance without changing your apps.")

    def pick_layout(self):
        if self.job or self.stopped or self.picker:return
        from layout_picker import Picker
        self.screen_once.setChecked(False)
        picker=Picker(self,self.engine.layouts,self.mode=="guide")
        self.picker=picker
        try:
            accepted=picker.exec()
        finally:
            self.picker=None
            picker.deleteLater()
        if accepted and picker.spec and not self.stopped:
            self.request(picker.spec.describe(),self.mode,picker.spec)

    def toggle_pin(self):
        self.pin=not self.pin
        self.setWindowFlag(Q.WindowType.WindowStaysOnTopHint,self.pin)
        self.tools["pin"].setIcon(icon("pin",MINT if self.pin else MUTED,18))
        self.show()

    def settings(self):
        menu=QMenu(self)
        menu.addAction("Start at sign-in…",self.sign_in)
        audio=menu.addAction("Spoken feedback")
        audio.setCheckable(True);audio.setChecked(self.audible)
        audio.toggled.connect(self.toggle_feedback)
        menu.addAction("Clear activity",self.clear_history)
        menu.addAction("Open Tara guide",lambda:os.startfile(str(ROOT/"Tara Guide.md")))
        menu.addAction("Open project folder",lambda:os.startfile(str(ROOT)))
        menu.addAction("Connect Tara Mail…",self.pairmail)
        menu.addSeparator()
        menu.addAction("Exit Tara",self.close)
        b=self.tools["settings"]
        menu.exec(b.mapToGlobal(b.rect().bottomLeft()))

    def toggle_feedback(self,enabled):
        self.audible=enabled
        if not enabled:self.silence_reply()

    def sign_in(self):
        import startup
        try:
            current=startup.current()
        except (OSError,ValueError):
            self.view("error","The Windows startup entry is unavailable or belongs to another copy of Tara.")
            return
        d=QDialog(self)
        d.setWindowTitle("Tara · Start at sign-in")
        area=layout(d,False,18,11)
        d.setFixedWidth(420)
        area.addWidget(label("When I sign in to Windows",18,INK,650))
        area.addWidget(label("Applies to this Windows account only. Starting with voice lets anyone nearby give commands after the wake phrase. Screen access stays off.",13,MUTED,400,True))
        choices=QButtonGroup(d)
        for option,caption in (("off","Don’t start automatically"),("muted","Open Tara with microphone off"),("voice","Open Tara and listen for “Hey Tara”")):
            b=QPushButton(caption);b.setObjectName("mode");b.setCheckable(True)
            b.setProperty("choice",option);b.setChecked(current==option)
            b.setAutoDefault(False);choices.addButton(b);area.addWidget(b)
        row=QHBoxLayout();row.addStretch()
        row.addWidget(button("Cancel",d.reject))
        row.addWidget(button("Save",d.accept,"focus"));area.addLayout(row)
        if d.exec():
            choice=choices.checkedButton().property("choice")
            try:
                startup.apply(choice)
                self.view("status",{"off":"Tara will not start automatically.",
                    "muted":"Tara will start muted at your next sign-in.",
                    "voice":"At your next sign-in, Tara will start listening for the wake phrase."}[choice])
            except (OSError,ValueError):
                self.view("error","Tara could not verify that preference. Check Windows Startup apps.")
        d.deleteLater()

    def pairmail(self):
        if self.job:return
        from mailbridge import Pair
        if self.engine.pair:self.engine.pair.close()
        self.engine.pair=Pair()
        d=QMessageBox(self);d.setWindowTitle("Tara Mail")
        d.setText("Connect the Tara Mail extension on your selected Gmail tab.")
        d.setInformativeText("Copy the temporary pairing code below into the extension. Keep it private. It expires when Tara closes.\n\n"+self.engine.pair.key)
        d.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        d.exec()

    def clear_history(self):
        if self.job:return
        while self.rows.count()>1:
            item=self.rows.takeAt(0)
            if item.widget():item.widget().deleteLater()
        self.stage.hide()
        self.screen_once.setChecked(False)
        self.engine.layouts.last=()
        self.engine.history=[];self.engine.last=None;self.engine.draft=""
        self.engine.mail.__init__(self.engine.mail.downloads);self.engine.remote=None
        if not self.isMaximized() and not self.manual_size:QTimer.singleShot(0,lambda:self.resize(self.width(),411))
        self.foot.setText("On this PC   ·   Ready")

    def submit(self):
        text=self.field.text().strip()
        if text and self.field.isEnabled():
            self.field.clear();self.request(text,self.mode)

    def view(self,kind,message):
        if kind=="dismiss":
            if self.orb:self.orb.review.hide()
            self.confirmbox.hide();self.field.setEnabled(True);self.go.setEnabled(True)
            for b in self.buttons.values():b.setEnabled(True)
            return
        self.stage.show()
        if not self.isMaximized():
            work=self.screen().availableGeometry()
            target=min(725 if kind=="confirm" else 625,work.height()-36)
            if self.manual_size:target=max(self.height(),target)
            self.resize(self.width(),target)
            if self.y()+self.height()>work.bottom():self.move(self.x(),max(work.top(),work.bottom()-self.height()))
        if kind=="confirm":
            self.reason.setText(message)
            self.confirmbox.show();self.field.setEnabled(False);self.go.setEnabled(False)
            for b in self.buttons.values():b.setEnabled(False)
            self.foot.setText("Waiting for your approval")
            return
        row=QFrame()
        row.setStyleSheet("QFrame#log{border-radius:11px;background:"+("#1c2c32" if kind=="user" else "#1c212b")+";}")
        row.setObjectName("log")
        inner=layout(row,False,(11,7,10,9),3)
        title,col={"user":("You",MINT),"reply":("Tara",SKY),"error":("Needs attention","#ffaaa9"),
                   "progress":("Working",SKY),"status":("Status",MUTED),"plan":("Plan","#c1b3ff")}.get(kind,("Tara",INK))
        top=QHBoxLayout();top.addWidget(label(title,12,col,650));top.addStretch();top.addWidget(label(datetime.now().strftime("%H:%M"),11,MUTED))
        inner.addLayout(top)
        content=label(str(message),14,INK,400,True);content.setTextInteractionFlags(Q.TextInteractionFlag.TextSelectableByMouse)
        content.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        inner.addWidget(content)
        self.rows.insertWidget(self.rows.count()-1,row)
        if self.rows.count()>65:
            old=self.rows.takeAt(0);old.widget().deleteLater()
        QTimer.singleShot(75,self.scroll_down)
    def scroll_down(self):
        b=self.scroll.verticalScrollBar();b.setValue(b.maximum())
    @property
    def decoding(self):
        return self.rescue.busy

    def show_orb(self):
        from orb import Orb
        if self.orb is None:
            self.orb=Orb(self)
            self.layoutbutton.hide()
            self.modebar.hide()
            self.screen_once.hide()
            self.modehint.hide()
            self.tools["min"].setToolTip("Hide activity")
        self.hide()
        self.orb.show()

    def reveal_activity(self):
        if not self.stopped:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def repeat_request(self):
        self.notice_until=time.monotonic()+2
        self.foot.setText("I didn't catch a complete request. Please repeat.")
        if self.orb and self.proc and not self.job:
            self.spoken_status(Job(spoken=True),"retry","")

    def recover(self,obj):
        if (not self.proc or self.card.state!="listening" or self.job or
            self.engine.mail.active or self.picker or self.screen_once.isChecked() or not obj.get("pcm")):
            return False
        if self.rescue.submit(obj,self.proc):
            self.foot.setText("Checking unclear speech on this PC…")
            return True
        return False

    def begin_voice(self,args):
        # An ordinary launch starts in conversation mode. A Windows login is
        # different: it honors the saved per-user choice and waits for a wake.
        import startup
        if self.stopped or "--inspect-ui" in args or "--muted" in args:return
        if "--sign-in" in args:
            if startup.voice_requested(args):self.voice(True,direct=False)
        elif not args:
            self.voice(True,direct=True)

    def silence_reply(self):
        if self.speaker is not None:
            if self.speaker.poll() is None:
                try:self.speaker.terminate()
                except OSError:pass
            self.speaker=None
            self.echo_until=time.monotonic()+.55

    def spoken_status(self,job,kind,message):
        if not (job.spoken and self.audible and self.proc and not job.cancel.is_set()):return
        try:
            from voice_reply import phrase,speak
            text=phrase(kind,message)
            if text:
                self.silence_reply()
                self.speaker=speak(text)
                if self.speaker is not None:
                    self.last_cue=text
                    self.reply_deadline=time.monotonic()+8
        except (ImportError,OSError,RuntimeError,ValueError):
            self.foot.setText("Spoken feedback unavailable. See activity.")

    def voice(self,on,direct=True):
        self.voice_wanted=on
        self.retry_at=0
        if not on:
            self.resume_direct=False
            self.silence_reply()
            self.rescue.close()
            if self.proc and self.proc.poll() is None:
                try:self.proc.terminate()
                except OSError:pass
            self.proc=None
            if self.audio_lock.isLocked():self.audio_lock.unlock()
            self.card.set_state("off")
            self.foot.setText("Local mode   ·   Microphone off")
            if self.job and self.job.waiting:self.stop()
            self.voice_failures=0
            return
        if self.proc or self.stopped:return
        if not unlocked():
            self.suspended=True
            self.foot.setText("Voice paused while Windows is locked")
            return
        self.suspended=False
        self.resume_direct=bool(direct)
        if not self.audio_lock.isLocked() and not self.audio_lock.tryLock(0):
            self.retry_at=time.monotonic()+5
            self.card.set_state("retry")
            self.foot.setText("Another copy may already be listening. Retrying…")
            return
        self.card.set_state("starting")
        self.listener_started=time.monotonic()
        self.foot.setText("Connecting to the default Windows microphone…")
        args=powershell("recognize.ps1","-Mode","Listen","-ListenSeconds","86400")
        if direct:args.append("-Direct")
        args.extend(("-Continuous","-SecondEar"))
        if self.use_boost and (HERE/"input_gain.cs").is_file():
            args.append("-Boost")
        try:
            proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,creationflags=QUIET)
        except OSError:
            self.retry_voice("Could not start Windows speech.")
            return
        self.proc=proc
        def read():
            try:
                with proc.stdout:
                    for data in proc.stdout:
                        try:obj=json.loads(data.decode("utf-8-sig"))
                        except (ValueError,UnicodeError):continue
                        if isinstance(obj,dict):
                            self.q.put((proc,"voice",obj))
            except (ValueError,OSError):
                if proc.poll() is None:proc.terminate()
            finally:
                self.q.put((proc,"voice",{"event":"ended","status":proc.wait()}))
        threading.Thread(target=read,daemon=True).start()

    def retry_voice(self,reason):
        if not self.voice_wanted or self.stopped:return
        self.voice_failures+=1
        self.use_boost=False
        delay=(1,3,8,20,60)[min(4,self.voice_failures-1)]
        self.retry_at=time.monotonic()+delay
        self.card.set_state("retry")
        self.foot.setText(f"{reason} Retrying in {delay} s.")
        if self.voice_failures==1:self.view("error",reason+" Tara will retry automatically.")

    def voice_health(self):
        if self.speaker is not None and (
                self.speaker.poll() is not None or (self.reply_deadline and time.monotonic()>=self.reply_deadline)):
            self.silence_reply()
        if not self.voice_wanted and not self.proc and not (self.job and self.job.screen):return
        now=time.monotonic()
        if not unlocked():
            resume=self.voice_wanted
            if not self.suspended:
                self.voice(False)
                self.stop(False)
                self.voice_wanted=resume
                self.suspended=resume
                self.foot.setText("Voice paused while Windows is locked")
            return
        if self.suspended or (self.retry_at and now>=self.retry_at):
            self.voice(True,direct=False if self.suspended else self.resume_direct)
        elif self.proc and self.card.state=="starting" and now-self.listener_started>25:
            if self.proc.poll() is None:self.proc.terminate()
            self.proc=None
            self.retry_voice("Windows speech did not become ready.")
        elif self.proc and self.card.state in ("listening","standby") and now-self.listener_started>25:
            self.voice_failures=0

    def on_speech(self,obj):
        ev=obj.get("event")
        if ev=="level":
            self.card.signal_level(obj.get("level",0))
            if isinstance(obj.get("inputLevel"),int) and isinstance(obj.get("gain"),(int,float)):
                self.card.local.setText(f'MIC  {obj["inputLevel"]}%   ·   BOOST  {obj["gain"]:.1f}×   ·   {self.card.level}%')
            return
        # Keep listening while a status cue plays. Only clear local commands
        # may interrupt it. A cue must never approve a prompt or feed dictation.
        speaking=self.speaker is not None or time.monotonic()<self.echo_until
        if ev=="request":
            text=str(obj.get("text",""))
            def normalized(value):
                return "".join(ch for ch in value.casefold() if ch.isalnum())
            if (self.last_cue and (speaking or time.monotonic()<self.echo_until+2)
                    and normalized(text)==normalized(self.last_cue)):
                return
            if speaking:
                fixed=obj.get("source") in ("common","wake-command")
                if normalized(text)=="allowonce":return
                if not fixed:
                    if (self.job or self.engine.mail.active or self.screen_once.isChecked()
                            or not speech_intent.rescue_command(text)):return
                self.silence_reply()
        elif speaking and ev=="retry":return
        elif ev=="wake" and self.speaker is not None:self.silence_reply()
        if self.orb and ev in ("wake","sleep","ready","request","mute"):
            self.orb.clear_cue()
        if ev in ("wake","sleep","ready"):
            self.rescue.forget()
            self.notice_until=0
            active=ev=="wake" or (ev=="ready" and obj.get("direct") is True)
            self.resume_direct=active
            self.card.set_state("listening" if active else "standby")
            if ev=="ready":
                self.voice_error=""
                if obj.get("boostFallback"):
                    self.view("status","The audio boost was unavailable. Tara is using standard Windows input.")
                if self.proc:
                    try:self.rescue.warm()
                    except (ImportError,RuntimeError,OSError):pass
                self.limited=obj.get("dictation",True) is False
            if self.limited:
                self.card.hint.setText("Common commands only. Windows dictation is unavailable.")
            if not self.job:
                self.foot.setText("Listening for a request" if active else "Waiting for “Hey Tara”   ·   On device")
        elif ev=="speech":
            if not self.job:self.foot.setText("Sound detected   ·   Recognizing speech…")
        elif ev=="retry":
            if obj.get("reason") in ("quiet","signal") and self.card.state=="listening":
                self.notice_until=time.monotonic()+2.5
            if obj.get("reason") in ("rejected","confidence"):
                if self.recover(obj):return
                if self.card.state=="listening":self.notice_until=time.monotonic()+1.8
            if not self.job:
                msg=str(obj.get("message") or "Please repeat that.")[:140]
                self.foot.setText(msg)
                if self.card.state=="listening":self.card.hint.setText(msg)
        elif ev=="mute":
            self.voice(False)
        elif ev=="request":
            text=obj.get("text","").strip()
            self.rescue.forget()
            self.notice_until=0
            if obj.get("fallback") and (self.job or self.engine.mail.active or self.screen_once.isChecked()):return
            if self.picker:
                if text.casefold().strip(" .!") in {"cancel","stop","close layouts"}:
                    self.picker.reject()
                    return
                from tiles import parse_layout,LAYOUTS
                from engine import natural
                try:
                    choice=parse_layout(natural(text))
                except ValueError as err:
                    self.picker.note.setText(str(err))
                    return
                if choice and (choice.kind in LAYOUTS or choice.kind=="undo"):
                    self.picker.spec=choice
                    self.picker.accept()
                else:
                    self.picker.note.setText("Name the apps and their positions, or say “cancel”.")
                return
            import re
            words=" ".join(re.findall(r"[^\W_]+",text.casefold()))
            words=re.sub(r"^(?:hey|hi|okay) (?:tara|terra) ","",words)
            if words in ("show activity","show tara activity","show diagnostics") and self.orb and not self.job:
                self.reveal_activity()
                return
            if words in ("hide activity","hide tara activity","hide diagnostics") and self.orb and not self.job:
                self.hide()
                return
            if not (self.job and self.job.waiting) and not self.engine.mail.active and not SECRET.search(text):
                if not speech_intent.usable(text) and not self.screen_once.isChecked():
                    if not self.recover(obj):self.repeat_request()
                    return
                text=speech_intent.clean(text)
            fragments={"bo","as","a","ah","uh","um","er","hmm","and","in","the","that","an","at","to","on","of",
                       "so","or","but","then","i","i want","i want to","open","launch","start","switch",
                       "open the","open my","switch to","in that","and then","can you","could you","please"}
            if not words or words in fragments or (words.endswith((" and then"," and in that"," and open"," switch to")) and not self.engine.mail.active):
                note="I heard only “"+words+"”. Please repeat the full request." if words else "Please repeat the full request."
                self.foot.setText("Waiting for a complete request")
                if not self.job or not self.job.waiting:
                    self.view("status",note)
                return
            if self.job and self.job.screen and not self.job.waiting:
                if words in ("stop","cancel","stop tara"):self.stop()
                else:self.view("status","A screen task is running. Say “stop” before giving a new request.")
                return
            if self.job and self.job.waiting:
                answer=text.lower().rstrip("!.? ")
                if answer=="allow once" and not obj.get("fallback"):
                    self.decision(True)
                elif answer in ("cancel","no","do not allow","decline"):
                    self.decision(False)
                else:
                    self.view("status","Say “allow once” or “cancel”.")
            elif text:
                mode=self.mode
                if not self.engine.mail.active and not obj.get("fallback"):
                    prefix=re.match(r"^(?:use (?:the )?screen(?: to)?|look at (?:my |the )?screen(?: and)?)[, ]+(.+)$",text,re.I)
                    if prefix:
                        self.screen_once.setChecked(True)
                        text=prefix[1]
                    guide=re.match(r"^guide me(?: through| to| on)?[, ]+(.+)$",text,re.I)
                    if guide:mode="guide";text=guide[1]
                self.from_speech=True
                try:self.request(text,mode)
                finally:self.from_speech=False
        elif ev=="stop":
            if obj.get("standby") and not (self.job or self.decoding or self.picker):return
            self.stop()
            if self.card.state=="listening":
                self.foot.setText("Stopped   ·   Listening for a request")
        elif ev=="error":
            self.voice_error=str(obj.get("message","Voice is unavailable."))[:160]
            self.foot.setText(self.voice_error)
        elif ev=="ended":
            self.rescue.forget()
            self.proc=None
            if self.voice_wanted and not self.stopped:
                if self.job and self.job.waiting:self.stop(False)
                if obj.get("status") or self.voice_error:
                    self.retry_voice(self.voice_error or "Windows speech stopped unexpectedly.")
                else:
                    self.voice(True,direct=self.resume_direct)
            else:self.card.set_state("off")

    def request(self,text,mode,spec=None):
        self.rescue.forget()
        if self.stopped:
            return
        if text.casefold().strip(" .!") in {"stop","cancel","stop tara"}:
            self.stop()
            return
        if SECRET.search(text):
            self.voice(False)
            self.stop(False)
            self.view("status","Voice paused. Complete private sign-in or password steps yourself.")
            return
        if len(text)>1200:
            self.view("error","Please shorten this request.")
            return
        if self.job:
            self.stop(False)
        use_screen=self.screen_once.isChecked() and spec is None
        self.screen_once.setChecked(False)
        pair=foreground()
        if pair is None and time.monotonic()-self.last_focus<90:
            pair=self.anchor
        if self.orb:self.orb.clear_cue()
        self.notice_until=0
        self.view("user",text)
        self.foot.setText("Working on this PC…")
        self.stopbutton.setEnabled(True)
        job=Job()
        job.spoken=self.from_speech
        job.screen=use_screen
        self.job=job
        self.hint()
        self.layoutbutton.setEnabled(False)
        self.screen_once.setEnabled(False)
        def emit(k,v):
            if not job.cancel.is_set():
                self.q.put((job,k,v))
        def confirm(label,timeout=45):
            if job.cancel.is_set():return False
            job.allow=False
            job.answer.clear()
            emit("confirm",label)
            answered=job.answer.wait(timeout)
            if not answered:emit("expired","")
            return answered and not job.cancel.is_set() and job.allow
        def run():
            try:
                with self.serial:
                    if not job.cancel.is_set():
                        if spec is not None:
                            self.engine.layout(spec,mode,pair,job.cancel,emit)
                        elif use_screen:
                            import screen_task
                            screen_task.run(text,anchor=pair,mode=mode,stop=job.cancel,emit=emit,confirm=confirm)
                        else:
                            self.engine.run(text,mode,pair,job.cancel,emit,confirm)
            except InterruptedError:
                emit("status","Canceled. No further steps will run.")
            except (ValueError,RuntimeError) as err:
                emit("error",str(err)[:250])
            except OSError:
                emit("error","Windows or the local model did not respond. Check the target and try again.")
            except Exception:
                emit("error","That task could not be completed. No further steps will run.")
            finally:
                emit("finished","")
        worker=threading.Thread(target=run,daemon=not use_screen)
        worker.start()

    def decision(self,allow):
        if self.job and self.job.waiting:
            self.view("dismiss","")
            self.job.waiting=False
            self.job.allow=allow
            self.job.answer.set()

    def stop(self,announce=True):
        self.rescue.forget()
        self.silence_reply()
        if self.picker:self.picker.reject()
        self.screen_once.setChecked(False)
        self.layoutbutton.setEnabled(True)
        self.screen_once.setEnabled(True)
        if self.orb:self.orb.clear_cue()
        self.notice_until=0
        if self.job:
            self.job.cancel.set()
            self.job.answer.set()
            self.job=None
        self.hint()
        self.stopbutton.setEnabled(False)
        self.foot.setText("Stopped")
        self.view("dismiss","")
        if announce:
            self.view("status","Stopped. Completed actions remain in place.")

    def tick(self):
        if self.stopped:
            return
        self.voice_health()
        pair=foreground()
        if pair:
            self.anchor=pair
            self.last_focus=time.monotonic()
        for _ in range(40):
            try:
                job,k,msg=self.q.get_nowait()
            except queue.Empty:
                break
            if k=="second_ear":
                version,started,command=msg
                if job is self.proc and version==self.rescue.generation:
                    self.rescue.busy=False
                    if self.card.state=="listening" and not self.job:
                        if command and time.monotonic()-started<=16:
                            if command.casefold()=="stop listening":self.voice(False)
                            elif command.casefold()=="go to sleep":
                                # Restart in actual wake-only mode, not just a UI change.
                                self.voice(False)
                                self.voice(True,direct=False)
                            else:self.on_speech({"event":"request","fallback":True,"text":command})
                        else:self.repeat_request()
                continue
            if k=="voice":
                if job is self.proc:
                    self.on_speech(msg)
                continue
            if job is not self.job or job.cancel.is_set():
                continue
            if k=="receipt":
                job.receipt=msg if msg in ("done","submitted") else ""
                continue
            if k in ("plan","progress","status","confirm","reply","result","error"):
                job.thinking=(k in ("progress","status") and msg.startswith(
                    ("Planning on this PC","Writing locally","Preparing the local vision model",
                     "Starting the private local planner","Reading the approved app")))
            if k=="finished":
                self.view("dismiss","")
                self.job=None
                self.hint()
                self.layoutbutton.setEnabled(True)
                self.screen_once.setEnabled(True)
                self.stopbutton.setEnabled(False)
                if job.picker:
                    if job.spoken:self.repeat_request()
                    else:QTimer.singleShot(0,self.pick_layout)
                elif job.report:
                    if self.orb:
                        if job.report[0]=="error":self.orb.flash("error")
                        elif job.receipt:self.orb.flash(job.receipt)
                    self.spoken_status(job,*job.report)
                self.foot.setText("Local mode   ·   Ready")
            elif k=="layout_picker":
                job.picker=True
            elif k=="status" and job.screen and msg=="Reading the approved app locally.":
                self.modehint.setText("Reading approved app locally. Stop to end.")
                self.foot.setText("Screen access active")
                self.view(k,msg)
            elif k=="expired":
                job.waiting=False
                job.report=()
                job.receipt=""
                if self.orb:self.orb.flash("error")
                self.view("dismiss","")
            elif k=="highlight":
                self.highlight(msg)
            else:
                if k in ("result","reply","error"):job.report=(k,msg)
                if k=="status" and msg.startswith("Canceled."):
                    job.report=()
                    job.receipt=""
                if k=="confirm":
                    job.waiting=True
                    if not self.proc and job.spoken:
                        self.stop()
                        continue
                    self.spoken_status(job,k,msg)
                    if self.proc:
                        msg+="\nSay “allow once” or “cancel”."
                    if self.orb and (not self.isVisible() or self.isMinimized()):
                        self.orb.review.present(self.orb,msg)
                    else:
                        if self.isMinimized():self.showNormal()
                        self.raise_()
                self.view(k,msg)



    def highlight(self,item):
        box=QWidget(None,Q.WindowType.FramelessWindowHint|Q.WindowType.WindowStaysOnTopHint|Q.WindowType.Tool|Q.WindowType.WindowTransparentForInput)
        box.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        box.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        inner=QFrame(box);inner.setStyleSheet("border:3px solid #1ed5b5;background:rgba(100,255,220,26);border-radius:9px")
        scale=self.devicePixelRatioF()
        x,y,w,h=[round(item[k]/scale) for k in ("x","y","width","height")]
        box.setGeometry(x-5,y-5,w+10,h+10);inner.setGeometry(0,0,w+10,h+10)
        box.show();self.halo=box
        QTimer.singleShot(2500,box.close)

    def closeEvent(self,event):
        self.timer.stop()
        if self.orb:self.orb.shutdown()
        self.stopped=True
        self.stop(False)
        self.voice(False)
        if self.engine.pair:self.engine.pair.close()
        self.engine.model.close()
        event.accept()
        if self.orb and not QApplication.quitOnLastWindowClosed():QApplication.quit()


@dataclass
class Job:
    cancel: threading.Event=field(default_factory=threading.Event)
    answer: threading.Event=field(default_factory=threading.Event)
    allow: bool=False
    waiting: bool=False
    screen: bool=False
    picker: bool=False
    spoken: bool=False
    report: tuple=()
    thinking: bool=False
    receipt: str=""


def unlocked():
    u=ctypes.windll.user32
    u.OpenInputDesktop.restype=ctypes.c_void_p
    d=u.OpenInputDesktop(0,False,0x0100)
    if not d:return False
    u.CloseDesktop(ctypes.c_void_p(d))
    return True

if __name__=="__main__":
    if "--sign-in" in sys.argv:
        # Windows may set an unrelated working directory for a sign-in launch.
        os.chdir(HERE)
        os.environ["TEMP"]=os.environ["TMP"]=str(ROOT/".tmp")
    application=QApplication(sys.argv)
    from PySide6.QtGui import QFontDatabase
    if "--inspect-ui" in sys.argv:
        for face in ("segoeui.ttf","seguisb.ttf","segoeuib.ttf","seguisym.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["SystemRoot"])/"Fonts"/face))
    application.setFont(QFont("Segoe UI",10))
    application.setStyle("Fusion")
    application.setStyleSheet(CSS)
    application.setApplicationName("Tara")
    win=Window()
    if "--inspect-ui" in sys.argv:
        win.show()
        dest=Path(sys.argv[-1])
        application.processEvents()
        win.grab().save(str(dest/"idle.png"))
        win.card.set_state("listening")
        win.card.signal_level(36)
        win.view("user","Open Notepad")
        win.view("plan","Launch Notepad")
        win.view("reply","Notepad is open.")
        application.processEvents()
        win.grab().save(str(dest/"active.png"))
        win.screen_once.setChecked(True)
        win.stopbutton.setEnabled(True)
        win.view("confirm","Allow local analysis of visible windows of the selected app for one task?")
        application.processEvents()
        win.grab().save(str(dest/"approval.png"))
        from layout_picker import Picker
        picker=Picker(win,win.engine.layouts)
        picker.show();application.processEvents()
        picker.grab().save(str(dest/"layouts.png"))
        picker.select("halves");application.processEvents()
        picker.grab().save(str(dest/"halves.png"))
        picker.close()
        win.show_orb()
        win.orb.refresh()
        application.processEvents()
        win.orb.grab().save(str(dest/"orb.png"))
        win.close()
    else:
        application.setQuitOnLastWindowClosed(False)
        win.show_orb()
        win.begin_voice(sys.argv[1:])
        sys.exit(application.exec())
