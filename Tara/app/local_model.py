"""Short-lived CPU-only planners for Tara. No network fallback or model downloads."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MODEL = ROOT / "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
HASH = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
VISION_MODEL = ROOT / "models/Qwen3VL-2B-Instruct-Q4_K_M.gguf"
VISION_HASH = "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae"
PROJECTOR = ROOT / "models/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
PROJECTOR_HASH = "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Local:
    model_alias = "tara"
    context_size = 4096
    startup_seconds = 40
    _guard = None

    def __init__(self):
        self.process = None
        self.lock = threading.Lock()
        self._lifecycle = threading.RLock()
        self._claimed = False
        self.secret = secrets.token_hex(24)
        self.port = None
        self.closed = False

    @property
    def endpoint(self):
        if self.closed or not self.process or self.process.poll() is not None:
            raise RuntimeError("Start the local planner before connecting.")
        return f"http://127.0.0.1:{self.port}/v1"

    def _artifacts(self):
        return [(MODEL, HASH)]

    def _options(self):
        return []

    def _shutdown(self):
        proc = self.process
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if self._claimed:
            self._claimed = False
            self._guard.release()

    def close(self):
        self.closed = True
        with self._lifecycle:
            self._shutdown()
            self.secret = ""

    def call(self, path, data=None, timeout=45):
        # Direct loopback connection only. No proxy, redirects, external hosts or logs.
        if self.closed or not self.process or self.process.poll() is not None:
            raise RuntimeError("The local planner stopped.")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("POST" if data is not None else "GET", path,
                         json.dumps(data).encode() if data is not None else None,
                         {"Authorization": "Bearer "+self.secret, "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError("The local planner is not ready." if response.status == 503
                                   else f"Local request failed ({response.status}).")
            return json.loads(response.read(131072))
        finally:
            conn.close()

    def _check_running(self, stop):
        if self.closed or (stop is not None and stop.is_set()):
            raise RuntimeError("Local planner startup cancelled.")

    def _verify(self, stop):
        for path, expected in self._artifacts():
            if not path.is_file():
                raise RuntimeError("A local model file is missing. Direct controls still work offline.")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(4 * 1024 * 1024):
                    self._check_running(stop)
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                raise RuntimeError("Local model verification failed for " + path.name)

    def start(self, stop=None):
        with self._lifecycle:
            self._check_running(stop)
            if self.process and self.process.poll() is None:
                return
            self._shutdown()
            if self._guard is not None:
                if not self._guard.acquire(blocking=False):
                    raise RuntimeError("Another local vision task is already running.")
                self._claimed = True
            try:
                self._launch(stop)
            except BaseException:
                self._shutdown()
                raise

    def _launch(self, stop):
        exe = next((ROOT / ".tools/llama").glob("**/llama-server.exe"), None)
        if not exe:
            raise RuntimeError("The local model engine is unavailable. Direct controls still work offline.")
        self._verify(stop)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if k.upper() in
               {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}}
        env["PATH"] = str(exe.parent) + os.pathsep + os.path.join(os.environ["SystemRoot"], "System32")
        tmp = ROOT / ".tmp"
        tmp.mkdir(exist_ok=True)
        env["TEMP"] = env["TMP"] = str(tmp)
        env["LLAMA_API_KEY"] = self.secret
        env["HF_HUB_OFFLINE"] = "1"
        self._check_running(stop)
        self.process = subprocess.Popen(
            [str(exe), "-m", str(self._artifacts()[0][0]), "--offline", "--host", "127.0.0.1",
             "--port", str(self.port), "--no-webui", "--no-slots", "--log-disable",
             "-ngl", "0", "-t", "4", "-c", str(self.context_size), "-np", "1",
             "--alias", self.model_alias, *self._options()],
            cwd=exe.parent, env=env, creationflags=QUIET, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + self.startup_seconds
        while time.monotonic() < deadline:
            self._check_running(stop)
            if self.process.poll() is not None:
                raise RuntimeError("The local inference engine could not start.")
            try:
                ready = self.call("/health", timeout=1).get("status") == "ok"
            except (OSError, RuntimeError):
                ready = False
            if ready:
                self._check_running(stop)
                return
            time.sleep(.25)
        raise RuntimeError("The local planner took too long to start.")

    def ask(self, instruction, goal, schema=None, tokens=320):
        with self.lock:
            self.start()
            req = dict(model=self.model_alias, messages=[{"role":"system","content":instruction},
                                                        {"role":"user","content":goal}],
                       max_tokens=tokens, temperature=0.0, stream=False)
            if schema:
                req["response_format"] = {"type":"json_schema","json_schema":{"name":"steps","schema":schema}}
            result = self.call("/v1/chat/completions",req,timeout=70)
            choice = result["choices"][0]
            if choice.get("finish_reason") == "length":
                raise RuntimeError("The answer was incomplete. Please narrow the task.")
            return choice["message"]["content"].strip()


class Vision(Local):
    """One active vision model per app. Use with NativeBrain's local endpoint."""

    model_alias = "Qwen3-VL-2B-Instruct"
    context_size = 8192
    startup_seconds = 90
    _guard = threading.Lock()

    def __init__(self, *, image_tokens: int = 512):
        super().__init__()
        if type(image_tokens) is not int or not 64 <= image_tokens <= 1024:
            raise ValueError("Set the image token budget between 64 and 1024.")
        self.image_tokens = image_tokens

    def _artifacts(self):
        return [(VISION_MODEL, VISION_HASH), (PROJECTOR, PROJECTOR_HASH)]

    def _options(self):
        return ["--mmproj", str(PROJECTOR), "--no-mmproj-offload", "--no-warmup",
                "--image-min-tokens", "64",
                "--image-max-tokens", str(self.image_tokens), "-tb", "6", "--cache-ram", "0",
                "--reasoning", "off"]
