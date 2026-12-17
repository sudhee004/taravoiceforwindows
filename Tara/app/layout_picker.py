"""Tara's local layout picker, using the same cells as voice placement."""
from PySide6.QtCore import Qt,QRectF,QSize,QPointF
from PySide6.QtGui import QColor,QPainter,QPen,QFont
from PySide6.QtWidgets import (QDialog,QWidget,QGridLayout,QHBoxLayout,QVBoxLayout,
    QLabel,QPushButton,QComboBox,QButtonGroup)
from tiles import APPS,LAYOUTS,Layout

STYLES="""
QDialog#layouts {background:#11141b;}
QLabel#title {font-size:20px;font-weight:700;}
QLabel#sub {font-size:13px;color:#aab7cb;}
QLabel#issue {font-size:12px;color:#ffbcaa;}
QComboBox {border:1px solid #394556;border-radius:8px;background:#1d2532;padding:5px 11px;}
QComboBox:focus {border:1px solid #75e7cd;}
QComboBox QAbstractItemView {background:#1d2532;color:#f2f7ff;selection-background-color:#364966;}
QComboBox::drop-down {border:none;}
QPushButton:disabled {color:#6d7b93;}
QPushButton#focus:disabled {background:#2e494a;color:#abbcbd;}
"""
POSITIONS={
 "halves":("Left","Right"), "wide-left":("Left · wide","Right"),
 "wide-right":("Left","Right · wide"), "stack":("Top","Bottom"),
 "thirds":("Left","Center","Right"), "center":("Left","Center · wide","Right"),
 "left-stack":("Left","Top right","Bottom right"),
 "right-stack":("Top left","Bottom left","Right"),
 "grid":("Top left","Top right","Bottom left","Bottom right"),
}
class Choice(QComboBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#b8ccda"),1.6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        x,y=self.width()-16,self.height()/2
        p.drawLine(QPointF(x-4,y-2),QPointF(x,y+2))
        p.drawLine(QPointF(x,y+2),QPointF(x+4,y-2))
        p.end()


class Sketch(QPushButton):
    def __init__(self,kind):
        super().__init__()
        self.kind=kind
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setAccessibleName(LAYOUTS[kind][0])
        self.setToolTip(self.accessibleName())
        self.setMinimumSize(96,60)
    def sizeHint(self):
        return QSize(120,66)
    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected=self.isChecked()
        edge="#83eed0" if selected else ("#90b9ee" if self.hasFocus() or self.underMouse() else "#344154")
        w,h=self.width(),self.height()
        p.setPen(QPen(QColor(edge),1.5 if selected else 1))
        p.setBrush(QColor("#1b3538" if selected else "#1b212c"))
        p.drawRoundedRect(QRectF(1,1,w-2,h-2),10,10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#7be9cb" if selected else "#687e9a"))
        for x,y,r,b in LAYOUTS[self.kind][1]:
            p.drawRoundedRect(QRectF(14+(w-24)*x/12,9+(h-29)*y/12,
                (w-24)*(r-x)/12-4,(h-29)*(b-y)/12-4),2,2)
        p.setPen(QColor("#aff8e6" if selected else "#d6dfeb"))
        font=QFont("Segoe UI");font.setPixelSize(12);font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Normal)
        p.setFont(font)
        p.drawText(QRectF(0,h-23,w,18),Qt.AlignmentFlag.AlignCenter,self.accessibleName())
        p.end()


class Picker(QDialog):
    def __init__(self,parent,manager,guide=False):
        super().__init__(parent)
        self.setWindowTitle("Tara · Window layouts")
        self.setObjectName("layouts")
        self.setStyleSheet(STYLES)
        self.spec=None
        self.guide=guide
        outer=QVBoxLayout(self)
        outer.setContentsMargins(20,16,20,16);outer.setSpacing(10)
        def caption(s,style):
            x=QLabel(s);x.setObjectName(style);return x
        head=QHBoxLayout()
        head.addWidget(caption("Window layouts","title"))
        head.addStretch()
        restore=QPushButton("Restore")
        restore.setToolTip("Restore the previous positions")
        restore.setEnabled(bool(manager.undo_state) and not guide)
        restore.clicked.connect(self.undo)
        head.addWidget(restore)
        outer.addLayout(head)
        outer.addWidget(caption("Choose a layout, then assign a different app to each space.","sub"))
        grid=QGridLayout();grid.setSpacing(7)
        self.group=QButtonGroup(self);self.sketches={}
        for i,kind in enumerate(POSITIONS):
            b=Sketch(kind);self.sketches[kind]=b
            self.group.addButton(b);grid.addWidget(b,i//3,i%3)
            b.clicked.connect(lambda checked=False,k=kind:self.select(k))
        outer.addLayout(grid)
        strip=QHBoxLayout()
        strip.addWidget(caption("Single window","sub"))
        self.one=Choice();self.one.setAccessibleName("Single window placement")
        self.one.addItem("Choose a size or position",None)
        for kind,(label,_) in LAYOUTS.items():
            if kind not in POSITIONS:self.one.addItem(label,kind)
        self.one.activated.connect(lambda i:self.select(self.one.itemData(i) or "halves"))
        strip.addWidget(self.one,1)
        outer.addLayout(strip)
        self.inputs=[]
        fields=QGridLayout();fields.setVerticalSpacing(6);fields.setHorizontalSpacing(12)
        order=tuple(manager.last)+tuple(app for app in APPS if app not in manager.last)
        for i in range(4):
            slot=caption("","sub")
            field=Choice();field.addItems(APPS);field.setCurrentText(order[i])
            self.inputs.append((slot,field))
            fields.addWidget(slot,i,0);fields.addWidget(field,i,1)
            field.currentTextChanged.connect(self.check)
        fields.setColumnStretch(1,1);outer.addLayout(fields)
        self.note=caption("","sub");self.note.setWordWrap(True)
        outer.addWidget(self.note)
        footer=QHBoxLayout();footer.addStretch()
        cancel=QPushButton("Cancel");cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.apply=QPushButton("Show steps" if guide else "Apply layout")
        self.apply.setObjectName("focus");self.apply.setDefault(True)
        self.apply.clicked.connect(self.finish)
        footer.addWidget(self.apply);outer.addLayout(footer)
        self.setMinimumWidth(448)
        self.select({2:"halves",3:"thirds"}.get(len(manager.last),"grid"))

    def select(self,kind):
        self.kind=kind
        if kind in POSITIONS:
            self.sketches[kind].setChecked(True);self.one.setCurrentIndex(0)
        else:
            self.group.setExclusive(False)
            for b in self.sketches.values():b.setChecked(False)
            self.group.setExclusive(True)
            self.one.setCurrentIndex(self.one.findData(kind))
        labels=POSITIONS.get(kind,("Window",))
        self.count=len(labels)
        for i,(slot,field) in enumerate(self.inputs):
            slot.setVisible(i<self.count);field.setVisible(i<self.count)
            if i<self.count:
                slot.setText(labels[i]);field.setAccessibleName(labels[i])
        self.check()
        self.adjustSize()

    def selected(self):
        return tuple(x.currentText() for _,x in self.inputs[:self.count])

    def check(self,*args):
        valid=len(set(self.selected()))==self.count
        self.apply.setEnabled(valid)
        self.note.setStyleSheet("color:#aab7cb" if valid else "color:#ffb399")
        self.note.setText(("Guide mode leaves your windows in place." if self.guide else
            "Tara reuses open windows and launches any missing apps.") if valid else "Choose a different app for each space.")

    def undo(self):
        self.spec=Layout("undo");self.accept()

    def finish(self):
        if self.apply.isEnabled():
            self.spec=Layout(self.kind,self.selected());self.accept()
