"""Windows desktop layouts. Window handles are bound to their owning processes.
No screenshots, typing, web state or window titles are needed for placement.
"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
import desktop

# Grid boundaries in twelfths, converted to physical pixels using shared edges.
LAYOUTS={
  "halves": ("Side by side",[(0,0,6,12),(6,0,12,12)]),
  "wide-left": ("Wide left",[(0,0,8,12),(8,0,12,12)]),
  "wide-right":("Wide right",[(0,0,4,12),(4,0,12,12)]),
  "stack":("Top and bottom",[(0,0,12,6),(0,6,12,12)]),
  "thirds":("Three columns",[(0,0,4,12),(4,0,8,12),(8,0,12,12)]),
  "center":("Wide center",[(0,0,3,12),(3,0,9,12),(9,0,12,12)]),
  "left-stack":("Stack on right",[(0,0,6,12),(6,0,12,6),(6,6,12,12)]),
  "right-stack":("Stack on left",[(0,0,6,6),(0,6,6,12),(6,0,12,12)]),
  "grid":("Four quarters",[(0,0,6,6),(6,0,12,6),(0,6,6,12),(6,6,12,12)]),
  "full":("Maximize",[(0,0,12,12)]),
  "compact":("Small centered",[(3,2,9,10)]),
  "left":("Left half",[(0,0,6,12)]),"right":("Right half",[(6,0,12,12)]),
  "top":("Top half",[(0,0,12,6)]),"bottom":("Bottom half",[(0,6,12,12)]),
  "top left":("Top left",[(0,0,6,6)]),"top right":("Top right",[(6,0,12,6)]),
  "bottom left":("Bottom left",[(0,6,6,12)]),"bottom right":("Bottom right",[(6,6,12,12)])}
ALIASES={"google chrome browser":"Chrome","chrome browser":"Chrome",
         "brava browser":"Brave","bravo browser":"Brave","google chrome":"Chrome","chrome":"Chrome","brave browser":"Brave","brave":"Brave",
         "brava":"Brave","bravo":"Brave","whats app":"WhatsApp","whatsapp":"WhatsApp",
         "what's app":"WhatsApp","chat gpt":"ChatGPT","chatgpt":"ChatGPT","chat g p t":"ChatGPT",
         "microsoft edge":"Edge","edge":"Edge","notepad":"Notepad","note pad":"Notepad",
         "calculator":"Calculator","file explorer":"File Explorer","explorer":"File Explorer","paint":"Paint"}
APPS=("Chrome","Brave","WhatsApp","ChatGPT","Edge","Notepad","File Explorer","Calculator","Paint")
EXES={"Chrome":{"chrome.exe"},"Brave":{"brave.exe"},"Edge":{"msedge.exe"},
      "WhatsApp":{"whatsapp.exe","whatsapp.root.exe"},"ChatGPT":{"chatgpt.exe"},
      "File Explorer":{"explorer.exe"},"Notepad":{"notepad.exe"},"Paint":{"mspaint.exe","paintapp.exe"},
      "Calculator":{"calculatorapp.exe","calculator.exe","calc.exe"}}
NAMES=re.compile(r"\b(?:"+"|".join(map(re.escape,sorted(ALIASES,key=len,reverse=True)))+r")\b")
PLACE=re.compile(r"\b(?:(?:top|bottom)\s+(?:left|right)|(?:left|right)\s+(?:top|bottom)|left|right|top|bottom|middle|center|centre)\b")
REQUEST=re.compile(r"\b(?:split|snap|arrange|tile|grid|quarters?|side by side|halves|half|stacked|columns|split screen|divide|left|right|top|bottom|compact|small window|small screen|maximi[sz]e|full screen|fullscreen|wide center|make .+ small|four windows|4 windows)\b")
BLOCK=re.compile(r"\b(?:never|not|don t|don't|without|except|close|delete|send|attach|upload|pay|transfer|type|click|password|message|email|gmail|download|settings|file named|screenshot)\b")


@dataclass(frozen=True)
class Layout:
    kind:str
    apps:tuple[str,...]=()

    def describe(self):
        if self.kind in ("picker","repeat"):return "Choose window layout"
        if self.kind=="undo":return "Restore the previous window positions"
        if self.kind=="open":return "Open together · "+", ".join(self.apps)
        return LAYOUTS[self.kind][0]+" · "+"  /  ".join(self.apps)


def parse_layout(raw):
    text=" ".join(re.sub(r"[,.:;?!\-]+"," ",raw.casefold()).split())
    if text in {"undo layout","undo split","restore layout","restore windows","restore previous layout",
                "undo last layout","undo window layout","restore window positions","restore previous windows"}:
        return Layout("undo")
    if BLOCK.search(text):return None
    if not re.search(r"\b(?:split|snap|position|tile|open|put|launch|start|bring|arrange|keep|move|set|make|grid|left|right|top|bottom|full screen|fullscreen|small|compact|maximi[sz]e|layout|layouts|divide|stack|quarters|columns|halves)\b",text):return None
    matches=list(NAMES.finditer(text))
    if not matches:
        if re.fullmatch(r"(?:open |show |choose |pick |show me )?(?:snap layouts?|window layouts?|layout picker|layouts)",text):
            return Layout("picker")
        if re.fullmatch(r"(?:split(?: (?:the )?screen)?|arrange|tile|snap|put|show)(?: (?:them|these|those|all|windows|apps|in|into|a|two|three|four|[234]|parts|grid|quarters|halves|by|side|columns|together|split|screen|the|on))*(?: [234]x[234])?",text):
            return Layout("repeat")
        return None
    names=tuple(ALIASES[m[0]] for m in matches)
    if len(names)>4:
        if REQUEST.search(text):raise ValueError("Choose up to four different apps.")
        return None
    single=len(names)==1
    broad=bool(REQUEST.search(text))
    if re.search(r"\b(?:tab|window named|folder|file called|button|menu|website|search|draft|write|tell|explain|text|compose|where|how|can i|should|idea|help)\b",text):
        return None
    if single and re.fullmatch(r"(?:open|launch|start|bring up) (?:the )?(?:"+NAMES.pattern+r")(?: app| application| desktop)?",text):
        if names[0] in ("Brave","ChatGPT"):return Layout("open",names)
        return None
    if broad:
        # Do not infer a position or silently skip an unknown application.
        residue=NAMES.sub(" ",text)
        if re.sub(r"\b(?:open|launch|start|bring up|bring|up|on|the|my|a|an|in|of|for|to|me|please|and|then|all|these|those|same|time|at|once|together|simultaneously|apps?|applications?|windows?|screens?|display|one|two|three|four|[1234]|2x2|by|split|snap|tile|arrange|grid|layout|put|position|side|half|halves|quarter|quarters|place|left|right|bottom|top|upper|lower|wide|larger|middle|center|centre|stacked|stack|vertically|above|columns?|thirds|full|fullscreen|maximi[sz]e|compact|small|make|it|visible|divide|into|show|them|keep|move|set|as|with|big|parts?|each|equal|corner|corners)\b","",residue).strip():
            raise ValueError("I couldn't match all the apps or positions. Choose Window layouts to assign them.")
    if not broad:
        if single or not re.match(r"^(?:open|launch|start|bring up)\b",text):return None
        residue=NAMES.sub(" ",text)
        if re.sub(r"\b(?:open|launch|start|bring up|the|and|then|all|together|at once|simultaneously|at a time|at the same time|apps|applications|four|three|two|[234])\b","",residue).strip():
            if re.search(r"\b(?:two|three|four|[234]) (?:apps|applications)\b",text):raise ValueError("Please name each supported app.")
            return None
    number=re.search(r"\b(two|three|four|[234]) (?:apps?|applications?|windows?)\b",text)
    if number and {"two":2,"three":3,"four":4,"2":2,"3":3,"4":4}[number[1]]!=len(names):
        raise ValueError("Name every app you want in the layout.")
    if len(set(names))!=len(names):
        raise ValueError("Use a different app for each position.")
    if single:
        if re.search(r"\b(?:maximize|maximise|full screen|fullscreen)\b",text):return Layout("full",names)
        if "small" in text or "compact" in text:return Layout("compact",names)
        pos=PLACE.findall(text)
        if len(pos)==1 and pos[0] in LAYOUTS:return Layout(pos[0],names)
        raise ValueError("Name the other app or choose a position for this window.")
    if not broad:
        return Layout("grid" if len(names)==4 else "open",names)
    n=len(names)
    if n==2:
        if "wide left" in text or "larger left" in text or "two thirds" in text:kind="wide-left"
        elif "wide right" in text or "larger right" in text:kind="wide-right"
        elif re.search(r"\b(top|bottom|vertically stacked|one above|stacked)\b",text):kind="stack"
        else:kind="halves"
    elif n==3:
        if "wide center" in text or "wide centre" in text:kind="center"
        elif "stacked on the left" in text or "stack on left" in text:kind="right-stack"
        elif "stack" in text or "stacked" in text or ("top" in text and "bottom" in text):kind="left-stack"
        else:kind="thirds"
    else:kind="grid"
    # Accept positions both before and after an app name, without shuffling ambiguous requests.
    pos=list(PLACE.finditer(text))
    if len(pos)==n:
        keys=[p[0].replace("centre","center").replace("middle","center") for p in pos]
        keys=[" ".join(reversed(k.split())) if k.startswith(("left ","right ")) else k for k in keys]
        order={"halves":["left","right"],"wide-left":["left","right"],"wide-right":["left","right"],
               "stack":["top","bottom"],"thirds":["left","center","right"],"center":["left","center","right"],
               "grid":["top left","top right","bottom left","bottom right"],
               "left-stack":["left","top right","bottom right"],
               "right-stack":["top left","bottom left","right"]}[kind]
        if set(keys)==set(order):
            names=tuple(names[keys.index(k)] for k in order)
        else:
            raise ValueError("The named positions conflict. Please choose a different position for each app.")
    elif n==2 and len(pos)==1 and kind in ("halves","stack","wide-left","wide-right"):
        m=pos[0]
        if m.end()<=matches[0].start() or m.start()>=matches[1].end():
            i=0 if m.end()<=matches[0].start() else 1
        else:
            i=1 if re.search(r"\band\b",text[matches[0].end():m.start()]) else 0
        if (m[0] in ("right","bottom")) != bool(i):names=names[::-1]
    elif pos and kind not in ("left-stack","right-stack","center"):
        raise ValueError("Please specify every position or just list the apps in order.")
    return Layout(kind,names)


def cells(kind,bounds):
    l,t,r,b=bounds
    def scale(u,v):return l+(r-l)*u//12,t+(b-t)*v//12
    return [(*scale(x1,y1),*scale(x2,y2)) for x1,y1,x2,y2 in LAYOUTS[kind][1]]


U=C.WinDLL("user32",use_last_error=True)
D=C.WinDLL("dwmapi",use_last_error=True)
HANDLE=W.HWND
class Monitor(C.Structure):
    _fields_=[("cbSize",W.DWORD),("rcMonitor",W.RECT),("rcWork",W.RECT),("flags",W.DWORD)]
class Placement(C.Structure):
    _fields_=[("length",W.UINT),("flags",W.UINT),("showCmd",W.UINT),("min",W.POINT),("max",W.POINT),("normal",W.RECT)]
Callback=C.WINFUNCTYPE(W.BOOL,HANDLE,W.LPARAM)
U.GetWindowThreadProcessId.argtypes=[HANDLE,C.POINTER(W.DWORD)]
U.EnumWindows.argtypes=[Callback,W.LPARAM]
U.IsWindowVisible.argtypes=[HANDLE]
U.GetClassNameW.argtypes=[HANDLE,W.LPWSTR,C.c_int]
U.GetWindow.argtypes=[HANDLE,W.UINT];U.GetWindow.restype=HANDLE
U.GetWindowRect.argtypes=[HANDLE,C.POINTER(W.RECT)]
U.GetWindowPlacement.argtypes=[HANDLE,C.POINTER(Placement)]
U.SetWindowPlacement.argtypes=[HANDLE,C.POINTER(Placement)]
U.SetWindowPos.argtypes=[HANDLE,HANDLE,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
U.IsIconic.argtypes=[HANDLE];U.IsZoomed.argtypes=[HANDLE]
U.ShowWindowAsync.argtypes=[HANDLE,C.c_int]
U.MonitorFromWindow.argtypes=[HANDLE,W.DWORD];U.MonitorFromWindow.restype=W.HANDLE
U.GetMonitorInfoW.argtypes=[W.HANDLE,C.POINTER(Monitor)]
D.DwmGetWindowAttribute.argtypes=[HANDLE,W.DWORD,C.c_void_p,W.DWORD]
U.SetThreadDpiAwarenessContext.argtypes=[C.c_void_p];U.SetThreadDpiAwarenessContext.restype=C.c_void_p

@contextmanager
def physical_pixels():
    old=U.SetThreadDpiAwarenessContext(C.c_void_p(-4))
    try:yield
    finally:
        if old:U.SetThreadDpiAwarenessContext(old)

def monitor(h):
    info=Monitor();info.cbSize=C.sizeof(info)
    if not U.GetMonitorInfoW(U.MonitorFromWindow(h or None,2 if h else 1),C.byref(info)):
        raise OSError("Cannot read monitor work area")
    r=info.rcWork
    return r.left,r.top,r.right,r.bottom

def pid_of(h):
    pid=W.DWORD()
    U.GetWindowThreadProcessId(h,C.byref(pid))
    return pid.value

def windows(names):
    found={}
    @Callback
    def visit(h,_):
        if not U.IsWindowVisible(h) or U.GetWindow(h,4):return True
        hidden=W.DWORD()
        if not D.DwmGetWindowAttribute(h,14,C.byref(hidden),C.sizeof(hidden)) and hidden.value:return True
        pid=pid_of(h)
        if not pid or pid==os.getpid():return True
        name=desktop.image_name(pid)
        for app in names:
            if name not in EXES[app] or app in found:continue
            cls=C.create_unicode_buffer(200);U.GetClassNameW(h,cls,200)
            if app in ("Chrome","Brave","Edge") and cls.value!="Chrome_WidgetWin_1":continue
            if app=="File Explorer" and cls.value not in ("CabinetWClass","ExploreWClass"):continue
            if cls.value in ("Progman","WorkerW","Shell_TrayWnd","tooltips_class32","#32770"):continue
            if not U.IsIconic(h):
                r=rect(h)
                if not r or r[2]-r[0]<160 or r[3]-r[1]<90:continue
            found[app]=(h,pid)
        return len(found)!=len(names)
    U.EnumWindows(visit,0)
    return found

def rect(h,visible=False):
    r=W.RECT()
    if visible and not D.DwmGetWindowAttribute(h,9,C.byref(r),C.sizeof(r)):
        return r.left,r.top,r.right,r.bottom
    if U.GetWindowRect(h,C.byref(r)):return r.left,r.top,r.right,r.bottom

def remember(pair):
    h,pid=pair
    pl=Placement();pl.length=C.sizeof(pl)
    if pid_of(h)!=pid or not U.GetWindowPlacement(h,C.byref(pl)):
        raise ValueError("The chosen window is no longer available.")
    return (h,pid,pl)

def put_back(states):
    restored=0
    for h,pid,pl in reversed(states):
        if pid_of(h)==pid and U.SetWindowPlacement(h,C.byref(pl)):restored+=1
    return restored

def arrange(pair,target,full=False,visible=True):
    h,pid=pair
    if pid_of(h)!=pid:raise ValueError("The requested app changed.")
    if visible and full:
        U.ShowWindowAsync(h,3)
        for _ in range(20):
            if U.IsZoomed(h):return
            time.sleep(.04)
        raise ValueError("The chosen app cannot maximize.")
    if visible and (U.IsIconic(h) or U.IsZoomed(h)):
        U.ShowWindowAsync(h,9)
        for _ in range(25):
            if not U.IsIconic(h) and not U.IsZoomed(h):break
            time.sleep(.04)
        if U.IsIconic(h) or U.IsZoomed(h):raise ValueError("This app cannot be restored.")
    for _ in range(3):
        current=rect(h)
        edge=rect(h,visible)
        if not current or not edge or pid_of(h)!=pid:raise ValueError("A window closed during placement.")
        l,t,r,b=[a+b-c for a,b,c in zip(target,current,edge)]
        # Keep ownership and focus. Bring the arranged windows above unselected windows.
        if not U.SetWindowPos(h,None,l,t,r-l,b-t,0x10|0x200|(0 if visible else 4)):
            raise ValueError("Windows did not allow the requested move.")
        if visible:time.sleep(.075)
        edge=rect(h,visible)
        if edge and max(abs(x-y) for x,y in zip(edge,target))<=4:return
    raise ValueError("An app's minimum size or display settings prevent this layout.")

def browser_path(name):
    if name=="Chrome":return desktop.chrome_path()
    if name not in ("Brave","Edge"):raise ValueError("Unsupported browser.")
    suffix="BraveSoftware/Brave-Browser/Application/brave.exe" if name=="Brave" else "Microsoft/Edge/Application/msedge.exe"
    for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA"):
        if key in os.environ:
            path=Path(os.environ[key])/suffix
            if path.is_absolute() and len(path.drive)==2 and path.is_file():return path
    raise ValueError(name+" is not installed.")


def launch_named(name):
    if name not in APPS:raise ValueError("Unsupported app.")
    if name in ("Brave","Chrome","Edge"):
        path=browser_path(name)
        subprocess.Popen([str(path)],cwd=path.parent)
    elif name in ("ChatGPT","WhatsApp"):
        appid={"WhatsApp":"5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App","ChatGPT":"OpenAI.Codex_2p2nqsd0c76g0!App"}[name]
        subprocess.Popen([str(desktop.SYSTEM/"explorer.exe"),"shell:AppsFolder\\"+appid])
    else:desktop.launch(name)

class Manager:
    def __init__(self):
        self.undo_state=[]
        self.last=()
    def resolve(self,spec):
        if spec.kind!="repeat":return spec
        if len(self.last)<2:return Layout("picker")
        return Layout({2:"halves",3:"thirds",4:"grid"}[len(self.last)],self.last)

    def run(self,spec,anchor,stop,emit):
        if stop.is_set():raise InterruptedError()
        with physical_pixels():
            if spec.kind=="undo":
                if not self.undo_state:raise ValueError("No saved layout in this session.")
                n=put_back(self.undo_state);total=len(self.undo_state);self.undo_state=[]
                return f"Restored {n} of {total} window positions."
            if (not spec.apps or len(set(spec.apps))!=len(spec.apps) or any(n not in APPS for n in spec.apps)
                or (spec.kind!="open" and len(spec.apps)!=len(LAYOUTS[spec.kind][1]))):
                raise ValueError("Choose one different app for each position.")
            bounds=monitor(anchor[0] if anchor else None)
            live=windows(spec.apps)
            for name in spec.apps:
                if stop.is_set():raise InterruptedError()
                if name not in live:
                    emit("progress","Opening "+name+"…")
                    launch_named(name)
            limit=time.monotonic()+15
            while len(live)<len(spec.apps) and time.monotonic()<limit:
                if stop.wait(.22):raise InterruptedError()
                live=windows(spec.apps)
            missing=[n for n in spec.apps if n not in live]
            if missing:raise ValueError("Couldn't find "+", ".join(missing)+". Kept the original positions.")
            if stop.is_set():raise InterruptedError()
            if spec.kind=="open":
                for h,pid in live.values():
                    if pid_of(h)==pid:
                        if U.IsIconic(h):U.ShowWindowAsync(h,9)
                        U.SetWindowPos(h,None,0,0,0,0,0x13)
                self.last=spec.apps
                return "Windows found · "+", ".join(spec.apps)
            previous=[remember(live[n]) for n in spec.apps]
            targets=cells(spec.kind,bounds)
            try:
                for name,cell in zip(spec.apps,targets):
                    if stop.is_set():raise InterruptedError()
                    emit("progress","Positioning "+name+"…")
                    arrange(live[name],cell,spec.kind=="full")
                if stop.wait(.12):raise InterruptedError()
                for name,goal in zip(spec.apps,targets):
                    h,pid=live[name]
                    if pid_of(h)!=pid:raise ValueError("A selected window changed.")
                    if spec.kind=="full" and not U.IsZoomed(h):raise ValueError("The app did not stay maximized.")
                    if spec.kind!="full":
                        observed=rect(h,True)
                        if not observed or max(abs(a-b) for a,b in zip(observed,goal))>5:
                            raise ValueError("A window did not keep its assigned size.")
            except Exception as error:
                count=put_back(previous)
                if count!=len(previous):
                    self.undo_state=previous
                    raise ValueError(f"Layout interrupted. Restored {count} of {len(previous)} positions. Try Restore again.") from error
                raise
            self.undo_state=previous;self.last=spec.apps
            return "Verified "+spec.describe()+". Say “restore layout” to undo."
