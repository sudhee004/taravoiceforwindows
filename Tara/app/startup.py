"""Windows sign-in preference. Written only from the Settings dialog."""
import subprocess
import winreg
from local_model import ROOT, HERE

KEY=r"Software\Microsoft\Windows\CurrentVersion\Run"
ENTRY="Tara Desktop"
PYTHON=ROOT/".tara-runtime"/"Scripts"/"pythonw.exe"
SCRIPT=HERE/"window.py"

def command(mode):
    if mode not in ("muted","voice"):
        raise ValueError("Select a valid sign-in option.")
    result=subprocess.list2cmdline([str(PYTHON),"-E","-B",str(SCRIPT),"--sign-in",mode])
    if len(result)>259:raise ValueError("This path is too long for Windows sign-in.")
    return result

def current():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,KEY,0,winreg.KEY_READ) as key:
            value,kind=winreg.QueryValueEx(key,ENTRY)
    except FileNotFoundError:
        return "off"
    if kind==winreg.REG_SZ:
        for choice in ("muted","voice"):
            if value==command(choice):return choice
    raise ValueError("A different startup entry uses this name. Tara left it unchanged.")

def apply(mode):
    if mode not in ("off","muted","voice"):raise ValueError("Unknown sign-in option.")
    if current()==mode:return
    if mode!="off" and (not PYTHON.is_file() or not SCRIPT.is_file()):
        raise ValueError("Tara’s desktop runtime is unavailable.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,KEY,0,winreg.KEY_SET_VALUE|winreg.KEY_READ) as key:
        if current()==mode:return
        if mode=="off":
            winreg.DeleteValue(key,ENTRY)
        else:
            winreg.SetValueEx(key,ENTRY,0,winreg.REG_SZ,command(mode))
    if current()!=mode:raise ValueError("The sign-in setting could not be verified.")

def voice_requested(args):
    if args!=["--sign-in","voice"]:return False
    try:return current()=="voice"
    except (OSError,ValueError):return False
