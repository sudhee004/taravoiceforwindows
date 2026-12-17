"""Tara, an offline Windows voice and text assistant. No network fallback or automatic input."""
import ctypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import traceback
from engine import Engine, SECRET
from local_model import QUIET, ROOT, HERE
from desktop import foreground, powershell
from panel import Panel


@dataclass
class Job:
    cancel: threading.Event=field(default_factory=threading.Event)
    answer: threading.Event=field(default_factory=threading.Event)
    allow: bool=False
    waiting: bool=False


def highlight(root,item):
    x,y,w,h=[item[k] for k in ("x","y","width","height")]
    if w<=0 or h<=0:
        return
    frame=tk.Toplevel(root)
    frame.overrideredirect(True)
    frame.configure(bg="#ff00ff")
    frame.attributes("-transparentcolor","#ff00ff")
    frame.attributes("-topmost",True)
    frame.geometry(f"{w+12}x{h+12}+{x-6}+{y-6}")
    canvas=tk.Canvas(frame,bg="#ff00ff",bd=0,highlightthickness=0)
    canvas.pack(fill="both",expand=True)
    canvas.create_rectangle(3,3,w+8,h+8,width=4,outline="#6C42EF")
    frame.after(2800,frame.destroy)


class Tara:
    def __init__(self,root):
        self.root=root
        self.q=queue.Queue()
        self.engine=Engine()
        self.serial=threading.Lock()
        self.job=None
        self.proc=None
        self.last_target=None
        self.last_focus=0
        self.stopped=False
        self.panel=Panel(root,self.request,self.voice,self.stop,self.decision,self.close)
        self.panel.show("status","Local processing · Voice starts muted. Desktop actions require a supported target.")
        self.root.after(75,self.tick)
        self.root.bind("<Control-q>",lambda e:self.close())
        self.root.bind("<Unmap>",lambda e:None)

    def voice(self,on):
        if not on:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
            self.proc=None
            self.panel.voice("off")
            if self.job and self.job.waiting:
                self.stop()
            return
        if self.proc:
            return
        self.panel.voice("starting")
        try:
            proc=subprocess.Popen(powershell("voice.ps1","-Mode","Listen","-ListenSeconds","86400"),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                 creationflags=QUIET)
        except OSError:
            self.panel.voice("off")
            self.panel.show("error","Unable to start the offline speech service.")
            return
        self.proc=proc
        def read():
            try:
                for data in proc.stdout:
                    try:
                        obj=json.loads(data.decode("utf-8-sig"))
                    except (ValueError,UnicodeError):
                        continue
                    self.q.put((proc,"voice",obj))
            finally:
                self.q.put((proc,"voice",{"event":"ended","status":proc.wait()}))
        threading.Thread(target=read,daemon=True).start()

    def on_speech(self,obj):
        ev=obj.get("event")
        if ev in ("wake","sleep","ready"):
            self.panel.voice("listening" if ev=="wake" else "standby")
        elif ev=="request":
            text=obj.get("text","").strip()
            if self.job and self.job.waiting:
                answer=text.lower().rstrip("!.? ")
                if answer in ("allow once","yes allow once","approve once","tara allow once"):
                    self.decision(True)
                elif answer in ("cancel","no","do not allow","decline"):
                    self.decision(False)
                else:
                    self.panel.show("status","Say “allow once” or “cancel”.")
            elif text:
                self.request(text,self.panel.mode())
        elif ev=="stop":
            self.stop()
        elif ev=="error":
            self.panel.show("error",obj.get("message","Voice is unavailable."))
        elif ev=="ended":
            self.proc=None
            self.panel.voice("off")
            if obj.get("status"):
                self.panel.show("error","Offline voice stopped. Check the Windows microphone and speech settings.")

    def request(self,text,mode):
        if self.stopped:
            return
        if text.casefold().strip(" .!") in {"stop","cancel","stop tara"}:
            self.stop()
            return
        if SECRET.search(text):
            self.voice(False)
            self.stop(False)
            self.panel.show("status","Voice paused. Complete private sign-in or password steps yourself.")
            return
        if len(text)>1200:
            self.panel.show("error","Please shorten this request.")
            return
        if self.job:
            self.stop(False)
        pair=foreground()
        if pair is None and time.monotonic()-self.last_focus<90:
            pair=self.last_target
        self.panel.show("user",text)
        job=Job()
        self.job=job
        def emit(k,v):
            if not job.cancel.is_set():
                self.q.put((job,k,v))
        def confirm(label):
            job.allow=False
            job.answer.clear()
            emit("confirm",label)
            if not job.answer.wait(45) or job.cancel.is_set() or not job.allow:
                return False
            return True
        def run():
            try:
                with self.serial:
                    if not job.cancel.is_set():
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
        threading.Thread(target=run,daemon=True).start()

    def decision(self,allow):
        if self.job and self.job.waiting:
            self.panel.show("dismiss","")
            self.job.waiting=False
            self.job.allow=allow
            self.job.answer.set()

    def stop(self,announce=True):
        if self.job:
            self.job.cancel.set()
            self.job.answer.set()
            self.job=None
        self.panel.show("dismiss","")
        if announce:
            self.panel.show("status","Stopped. Completed actions remain in place.")

    def tick(self):
        if self.stopped:
            return
        pair=foreground()
        if pair:
            self.last_target=pair
            self.last_focus=time.monotonic()
        for _ in range(40):
            try:
                job,k,msg=self.q.get_nowait()
            except queue.Empty:
                break
            if k=="voice":
                if job is self.proc:
                    self.on_speech(msg)
                continue
            if job is not self.job or job.cancel.is_set():
                continue
            if k=="finished":
                self.panel.show("dismiss","")
                self.job=None
            elif k=="highlight":
                highlight(self.root,msg)
            else:
                if k=="confirm":
                    job.waiting=True
                    if self.proc:
                        msg+="\nSay “allow once” or “cancel”."
                    self.root.deiconify()
                    self.root.lift()
                self.panel.show(k,msg)
        self.root.after(75,self.tick)

    def close(self):
        self.stopped=True
        self.stop(False)
        self.voice(False)
        self.engine.model.close()
        self.root.destroy()


def main():
    ctypes.windll.user32.SetProcessDPIAware()
    root=tk.Tk()
    app=Tara(root)
    if "--test-panel" in sys.argv:
        root.withdraw()
        app.panel.show("confirm","QA")
        app.panel.show("dismiss","")
        root.update_idletasks()
        app.close()
        print("Panel initialized and closed with microphone and actions inactive.")
        return
    try:
        root.mainloop()
    finally:
        if not app.stopped:
            app.engine.model.close()
            if app.proc:
                app.proc.terminate()


if __name__=="__main__":
    main()
