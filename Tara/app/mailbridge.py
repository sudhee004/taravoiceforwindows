"""Optional per-session loopback connector. No credentials, permanent host access, or remote endpoint."""
import base64
import hmac
import http.server
import json
import queue
import secrets
import threading
import re
import time
import os
from mailflow import _stamp, _check_folder, TYPES

class Pair:
    def __init__(self):
        self.origin=None
        self.pending=queue.Queue()
        self.waiting={}
        self.touched=0
        self.lock=threading.Lock()
        link=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def setup(self):
                super().setup()
                self.connection.settimeout(12)
            def do_POST(self):
                origin=self.headers.get("Origin","")
                if not (self.headers.get("Host")==f"127.0.0.1:{link.port}" and
                        re.fullmatch("chrome-extension://[a-p]{32}",origin) and
                        hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+link.key)):
                    self.send_error(403)
                    return
                length=int(self.headers.get("Content-Length",0))
                if not 0<length<=131072:
                    self.send_error(413)
                    return
                try:
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):
                        raise ValueError()
                except (ValueError,TypeError):
                    self.send_error(400)
                    return
                packet={}
                with link.lock:
                    if self.path=="/pair" and link.origin is None:
                        link.origin=origin
                    if origin!=link.origin:
                        self.send_error(403)
                        return
                    link.touched=time.monotonic()
                if self.path=="/poll":
                    try:
                        token,job,stop=link.pending.get(timeout=6)
                        if token in link.waiting and not stop.is_set():
                            packet={"id":token,"task":job}
                    except queue.Empty:
                        pass
                elif self.path=="/result":
                    target=link.waiting.get(str(body.get("id")))
                    if target is not None and isinstance(body.get("result"),dict) and target.empty():
                        target.put_nowait(body["result"])
                elif self.path!="/pair":
                    self.send_error(404)
                    return
                data=json.dumps(packet).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Cache-Control","no-store")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.port=self.server.server_port
        self.key=f"{self.port}-{secrets.token_urlsafe(16)}"
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    @property
    def ready(self):
        return self.origin and time.monotonic()-self.touched<20
    def close(self):
        self.key=secrets.token_urlsafe()
        self.origin=None
        self.server.shutdown()
        self.server.server_close()
    def call(self,stop,**job):
        if not self.ready:
            raise ValueError("Connect Tara Mail to the intended Gmail tab first.")
        token=secrets.token_hex(16)
        result=queue.Queue(maxsize=1)
        self.waiting[token]=result
        try:
            self.pending.put((token,job,stop))
            for _ in range(450):
                if stop.is_set():
                    raise InterruptedError()
                try:
                    response=result.get(timeout=.1)
                except queue.Empty:
                    continue
                if response.get("ok") is not True:
                    raise ValueError(str(response.get("message","Gmail could not verify the action."))[:240])
                return response
            raise ValueError("No confirmation from Gmail. Check the draft or Sent folder before trying again.")
        finally:
            self.waiting.pop(token,None)

def collect_files(draft):
    if not draft.ready or draft.attachments!=list(draft._saved):
        raise ValueError("Please review the draft again.")
    _check_folder(draft.downloads)
    files=[]
    for p in draft.attachments:
        expected=draft._saved[p]
        if draft._inspect(p)!=expected:
            raise ValueError("File changed. Choose it again.")
        with p.open("rb") as f:
            if _stamp(os.fstat(f.fileno()))!=expected:
                raise ValueError("Attachment identity changed.")
            b=f.read(expected[-1]+1)
            if len(b)!=expected[-1] or _stamp(os.fstat(f.fileno()))!=expected:
                raise ValueError("Attachment changed during reading.")
        files.append(dict(name=p.name,type=TYPES[p.suffix[1:].lower()],base64=base64.b64encode(b).decode()))
    return files
