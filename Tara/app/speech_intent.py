"""Route clear spoken requests first. Keep uncertain audio out of the planner."""
import base64
import re
import threading
import time
from engine import natural, SECRET, RISK, parse_request
import destinations
import tiles

WAKE=re.compile(r"^(?:(?:hey|hi|hello|okay|ok)[, ]+)?(?:tara|terra|taara)\b[\s,.!?:-]*",re.I)
ACTIONS=re.compile(r"^(?:(?:i (?:want|need)(?: you)? to|just|kindly|please|can you|could you|would you) )*"
    r"(?:open|start|launch|show|bring|go|close|arrange|put|tile|split|switch|snap|restore|maximize|maximise|"
    r"make|change|set|resize|select|play|pause|next|previous|stop|cancel|resume|capture|save|take|"
    r"file|folder|click|find|point|locate|highlight|read|check|review|list|sort|email|new|begin|"
    r"draft|prepare|write|create|compose|rewrite|reword|revise|what|why|how|when|where|who|explain|"
    r"tell|help|guide|use screen|move|visit|load|undo|in chrome|on chrome|chrome gmail|gmail|notepad|"
    r"youtube|whatsapp|chatgpt|calculator|send now|actually|remind|type|scroll|press|navigate)\b",re.I)
DANGER=re.compile(r"\b(?:yes|no|approve|allow|confirm|send|attach|consent|submit|accept|delete|pay|purchase|"
                  r"move draft|prepare in gmail|save draft|save email|share|post|password|sign in)\b",re.I)

def clean(text):
    text=natural(WAKE.sub("",text.strip()))
    text=re.sub(r"^(?:(?:please|kindly|just|can you|could you|would you|i (?:want|need)(?: you)? to)[, ]+)+","",text,flags=re.I)
    text=re.sub(r"[, ]+please[.!?]*$","",text,flags=re.I)
    if re.fullmatch(r"(?:open|start|launch|bring up) (?:the )?(?:note[ -]?pad)(?: app| application)?",text,re.I):
        return "Open Notepad"
    return text

def usable(text):
    text=clean(text)
    if len(text)<3 or re.fullmatch(r"(?:open|open the|start|launch|please|can you|close|take|send|switch|make|put|show|click|go|write|create|turn|move|give|begin)",text,re.I):
        return False
    if ACTIONS.search(text):return True
    try:return bool(tiles.parse_layout(text) or parse_request(text))
    except ValueError:return False

def rescue_command(text):
    """Only recover unambiguous local requests. No confirmations or model planning."""
    text=clean(text)
    if not text or len(text)>240 or DANGER.search(text) or RISK.search(text) or SECRET.search(text):return ""
    if re.search(r"\b(?:not|don't|never|except|instead|without|or|maybe)\b",text,re.I):return ""
    if text.casefold() in ("stop","cancel","go to sleep","stop listening"):return text
    if not re.match(r"^(?:open|launch|start|bring up|put|arrange|split|snap|tile|restore|undo|"
                    r"maximize|maximise|make|switch|next tab|previous tab|show|go to|visit|take|capture|"
                    r"save a screenshot|where is|find|highlight|point|play|pause)\b",text,re.I):return ""
    try:
        if destinations.parse(text):return text
        if tiles.parse_layout(text):return text
        steps=parse_request(text)
        if steps and all(x.op in {"app","site","tab","folder","screenshot","guide","file","reveal"} for x in steps):
            return text
    except (OSError,ValueError):
        pass
    return ""

class Rescue:
    """Only one buffered utterance. Discard old results on stop, mute or a newer command."""
    def __init__(self,queue):
        self.queue=queue
        self.ear=None
        self.generation=0
        self.busy=False
        self.guard=threading.Lock()
        self.waiting=None
        self.running=False

    def warm(self):
        if self.ear is not None:return
        from second_ear import Ear
        self.ear=Ear()
        def prepare(ear):
            try:ear.warm()
            except (RuntimeError,ValueError,OSError):pass
        threading.Thread(target=prepare,args=(self.ear,),daemon=True).start()

    def forget(self):
        self.generation+=1
        self.busy=False
        with self.guard:self.waiting=None

    def close(self):
        self.forget()
        ear,self.ear=self.ear,None
        if ear:
            threading.Thread(target=ear.close,daemon=True).start()

    def submit(self,event,proc):
        rate=event.get("rate")
        sample=event.get("pcm")
        if type(rate)!=int or not 8000<=rate<=48000 or not isinstance(sample,str) or len(sample)>2700000:return False
        try:
            raw=base64.b64decode(sample,validate=True)
            if len(raw)%2 or len(raw)<rate*.32 or len(raw)>40*rate:return False
            self.warm()
        except (ImportError,RuntimeError,OSError,ValueError):
            return False
        self.forget()
        self.busy=True
        with self.guard:
            self.waiting=(self.ear,proc,self.generation,time.monotonic(),raw,rate)
            if not self.running:
                self.running=True
                threading.Thread(target=self._work,daemon=True).start()
        return True

    def _work(self):
        while True:
            with self.guard:
                if self.waiting is None:
                    self.running=False
                    return
                ear,proc,version,then,raw,rate=self.waiting
                self.waiting=None
            try:command=rescue_command(ear.transcribe(raw,rate))
            except (RuntimeError,OSError,ValueError):command=""
            finally:del raw
            if version==self.generation:
                self.queue.put((proc,"second_ear",(version,then,command)))
