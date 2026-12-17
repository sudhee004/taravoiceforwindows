"""Narrow Windows adapters. No shell commands from speech, document text, or a model."""
import ctypes
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import re
import subprocess
import time
import winreg

from local_model import HERE, ROOT, QUIET

SYSTEM = Path(os.environ["SystemRoot"])
PS = SYSTEM / "System32/WindowsPowerShell/v1.0/powershell.exe"
U = ctypes.WinDLL("user32", use_last_error=True)
U.GetForegroundWindow.restype = wt.HWND
U.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
U.SetForegroundWindow.argtypes = [wt.HWND]
U.IsWindow.argtypes = [wt.HWND]
LOCAL = {"desktop":"Desktop", "documents":"Documents","downloads":"Downloads",
         "pictures":"Pictures","videos":"Videos","music":"Music"}
APPS = {"chrome":"Chrome","google chrome":"Chrome","edge":"Edge","microsoft edge":"Edge",
        "notepad":"Notepad","calculator":"Calculator","whatsapp":"WhatsApp","whats app":"WhatsApp",
        "explorer":"File Explorer","file explorer":"File Explorer","paint":"Paint"}
EXTENSIONS = {".txt",".md",".pdf",".png",".jpg",".jpeg",".bmp",".docx",".pptx",".xlsx",".rtf",".mp3",".wav",".mp4"}
FILE_ATTRIBUTE_UNSAFE = 0x400 | 0x1000 | 0x40000 | 0x400000
MENU = ("Settings","File","Home","New Tab","Help","View")


def foreground():
    h = U.GetForegroundWindow()
    pid = wt.DWORD()
    if not h or not U.GetWindowThreadProcessId(h,ctypes.byref(pid)) or pid.value == os.getpid():
        return None
    return h, pid.value


def reactivate(pair):
    if not pair:
        raise ValueError("Bring the intended window to the front, then use voice.")
    if foreground() == pair:
        return
    if foreground():
        raise ValueError("The active window changed. Please select the intended window again.")
    h, old = pair
    pid = wt.DWORD()
    U.GetWindowThreadProcessId(h,ctypes.byref(pid))
    if pid.value != old or not U.IsWindow(h) or not U.SetForegroundWindow(h):
        raise ValueError("The original window is unavailable. Bring it forward and try again.")
    time.sleep(.15)
    if foreground() != pair:
        raise ValueError("Windows did not switch to the intended window.")


def powershell(file, *args):
    return [str(PS),"-NoProfile","-NonInteractive","-File",str(HERE/file),*map(str,args)]


def helper(verb, pair=None, query="", cancel=None):
    if query.startswith("-") or any(ord(ch)<32 for ch in query) or len(query)>140:
        raise ValueError("Please use a shorter plain name.")
    if pair:
        reactivate(pair)
    which = "inspect_window.ps1" if verb in ("Inspect","Invoke") else "controls.ps1"
    args = ["-Action",verb]
    if pair:
        args += ["-TargetHwnd",pair[0]]
    if query:
        args += ["-Query",query]
    if cancel and cancel.is_set():
        raise InterruptedError()
    proc = subprocess.Popen(powershell(which,*args), creationflags=QUIET,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.DEVNULL)
    until = time.monotonic()+12
    try:
        while True:
            try:
                data, _ = proc.communicate(timeout=.1)
                break
            except subprocess.TimeoutExpired:
                if cancel and cancel.is_set():
                    raise InterruptedError()
                if time.monotonic()>until:
                    raise RuntimeError("Windows took too long to respond. Check the app before retrying.")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    try:
        obj=json.loads(data.decode("utf-8-sig"))
    except (UnicodeError,ValueError):
        raise RuntimeError("The Windows helper could not return a result.") from None
    if not obj.get("ok"):
        raise ValueError(obj.get("message","Windows could not perform the action."))
    return obj


def ordinary(path):
    try:
        return not (path.lstat().st_file_attributes & FILE_ATTRIBUTE_UNSAFE)
    except OSError:
        return False


def locations():
    result = {}
    for name, default in LOCAL.items():
        path=Path.home()/default
        # Never visit network drives or links when resolving a spoken filename.
        if path.drive and len(path.drive)==2 and ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))==3:
            if ordinary(path) and path.is_dir():
                result[name] = path
    return result


def resolve_local(name,kind,last=None,places=None):
    places = locations() if places is None else places
    name = name.casefold().strip().strip('"').strip()
    if not name or name.startswith(".") or any(c in name for c in '\\/:*?"<>|') or len(name)>125:
        raise ValueError("Use a local name in Documents, Downloads, Desktop, Pictures, Videos or Music.")
    if kind=="folder" and name in places:
        return places[name]
    roots=list(places.values())
    for key, val in places.items():
        for prep in (" in "," from "):
            if name.endswith(prep+key):
                roots=[val]
                name=name[:-(len(prep)+len(key))]
    if last and ordinary(last) and last.is_dir() and last not in roots:
        roots.insert(0,last)
    hits, exact = [], []
    for base in roots:
        try:
            for index,p in enumerate(base.iterdir()):
                if index>=3000:
                    raise ValueError("Too many entries to identify one safely. Narrow the folder.")
                if name not in p.name.casefold() or p.name.startswith(".") or not ordinary(p):
                    continue
                if kind=="folder" and not p.is_dir():
                    continue
                if kind=="file" and (p.suffix.lower() not in EXTENSIONS or not p.is_file()):
                    continue
                hits.append(p)
                if name in (p.name.casefold(),p.stem.casefold()):
                    exact.append(p)
        except OSError:
            continue
    matches=exact or hits
    if len(matches)!=1:
        if matches:
            raise ValueError("Several items match. Please include the full name and folder.")
        raise ValueError("No supported local item matched. Try the filename and its folder.")
    return matches[0]


def open_local(path):
    if not ordinary(path) or (not path.is_dir() and path.suffix.lower() not in EXTENSIONS):
        raise ValueError("The selected local item is unavailable or unsupported.")
    os.startfile(str(path))
    return "Windows received the request to open "+path.name+"."


def launch(label):
    name=APPS.get(label.casefold())
    if name is None:
        raise ValueError("This app is outside the current launch list.")
    if name=="WhatsApp":
        os.startfile("whatsapp://")
    elif name in ("Edge","Chrome"):
        exe="chrome.exe" if name=="Chrome" else "msedge.exe"
        for hive in [winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER]:
            try:
                with winreg.OpenKey(hive, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\"+exe) as k:
                    path=Path(winreg.QueryValue(k,None).strip('"'))
                    if path.name.casefold()==exe and path.is_absolute() and len(path.drive)==2 and path.is_file():
                        subprocess.Popen([str(path)],cwd=path.parent)
                        break
            except OSError:
                continue
        else:
            raise ValueError(name+" is not registered in Windows.")
    else:
        exe={"File Explorer":"explorer.exe","Calculator":"System32/calc.exe",
             "Notepad":"System32/notepad.exe","Paint":"System32/mspaint.exe"}[name]
        path=SYSTEM/exe
        proc=subprocess.Popen([str(path)],cwd=path.parent)
        if name=="Notepad":
            for _ in range(16):
                active=foreground()
                if active and (active[1]==proc.pid or image_name(active[1])=="notepad.exe"):
                    return "Notepad is open."
                time.sleep(.08)
    return "Requested "+name+" from Windows."


def image_name(pid):
    kernel=ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype=wt.HANDLE
    h=kernel.OpenProcess(0x1000,False,pid)
    if not h:return ""
    try:
        n=wt.DWORD(512)
        path=ctypes.create_unicode_buffer(n.value)
        if kernel.QueryFullProcessImageNameW(wt.HANDLE(h),0,path,ctypes.byref(n)):
            return Path(path.value).name.casefold()
    finally:
        kernel.CloseHandle(wt.HANDLE(h))
    return ""


SITES={"Gmail":"https://mail.google.com/mail/","YouTube":"https://www.youtube.com/",
       "ChatGPT":"https://chatgpt.com/","WhatsApp Web":"https://web.whatsapp.com/"}


def chrome_path():
    paths=[Path(os.environ.get(key,"C:\\Program Files"))/"Google/Chrome/Application/chrome.exe"
           for key in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA")]
    for hive in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive,r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                p=Path(winreg.QueryValue(k,None).strip('"'))
                if p in paths:paths.insert(0,p)
        except OSError:pass
    for p in paths:
        if len(p.drive)==2 and p.is_file():return p
    raise ValueError("Chrome is unavailable on this PC.")


def open_website(name):
    if name not in SITES:raise ValueError("Please choose a supported site.")
    exe=chrome_path()
    subprocess.Popen([str(exe),SITES[name]],cwd=exe.parent)
    return "Requested "+name+" in Chrome. Use your normal sign-in if prompted."
