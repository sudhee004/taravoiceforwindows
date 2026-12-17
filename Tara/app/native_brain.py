"""Short-lived Freefall brain for Tara. No CLI, MCP control port or user config.

Start the native client with the returned --brain URL. A fake run must also use
the client's --fake --mode dry-run options. The brain itself never captures a
screen or posts input. Speech is transcribed by Tara, not this server.
"""
from __future__ import annotations

import asyncio
import atexit
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading


def _validate(fake: bool, endpoint: str, key: str, model: str) -> int | None:
    if type(fake) is not bool or not all(isinstance(v, str) for v in (endpoint, key, model)):
        raise ValueError("Invalid local brain settings.")
    if fake:
        if endpoint or key:
            raise ValueError("The offline demo does not accept an endpoint or credentials.")
        return None
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1", endpoint)
    if not match or int(match[1]) > 65535:
        raise ValueError("Use Tara's numeric loopback HTTP endpoint ending in /v1.")
    if not re.fullmatch(r"[A-Za-z0-9._~+/=\-]{8,256}", key):
        raise ValueError("The local model needs a temporary bearer token.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/\-]{0,127}", model):
        raise ValueError("Invalid local model alias.")
    return int(match[1])


class NativeBrain:
    """Own a single isolated worker. Call close() after the client exits."""

    def __init__(self, root: Path, *, authenticate: bool = False):
        self.authenticate = authenticate
        self.session_token = ""
        self.root = Path(root).resolve()
        if self.root.name.lower() == "tara" and (self.root.parent / ".venv").is_dir():
            self.root = self.root.parent
        self.process: subprocess.Popen | None = None
        self._run = None
        self._lock = threading.RLock()
        self.url = ""

    def start(self, fake: bool = True, endpoint: str = "", key: str = "", model: str = "tara") -> str:
        _validate(fake, endpoint, key, model)
        with self._lock:
            if self.process is not None and self.process.poll() is None:
                raise RuntimeError("Close the existing brain before starting another one.")
            self.close()
            python = self.root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if not python.is_file():
                raise RuntimeError("Tara's local Python environment is missing.")
            tmp = self.root / ".tmp"
            tmp.mkdir(exist_ok=True)
            self._run = tempfile.TemporaryDirectory(prefix="native-brain-", dir=tmp)
            run = self._run.name
            # No inherited provider credentials, user config, proxies, Python search paths or logs.
            keep = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
            env = {name: value for name, value in os.environ.items() if name.upper() in keep}
            env.update({name: run for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                                                "TEMP", "TMP", "TMPDIR", "XDG_CONFIG_HOME")})
            env["PATH"] = os.pathsep.join((str(python.parent), os.path.join(env.get("SYSTEMROOT", ""), "System32")))
            try:
                proc = self.process = subprocess.Popen(
                    [str(python), "-I", "-B", "-u", str(Path(__file__).resolve()), "--worker"],
                    cwd=run, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                # Only anonymous pipes carry the token. Keeping stdin open also ties
                # the worker lifetime to the app, even when the app exits abruptly.
                self.session_token = secrets.token_hex(32) if self.authenticate else ""
                payload = dict(fake=fake, endpoint=endpoint, key=key, model=model if not fake else "tara",
                               token=self.session_token)
                proc.stdin.write(json.dumps(payload).encode("ascii") + b"\n")
                proc.stdin.flush()
                reply = []
                def read_port():
                    reply.append(proc.stdout.readline(16))
                reader = threading.Thread(target=read_port, daemon=True)
                reader.start()
                reader.join(30)
                if not reply or not re.fullmatch(rb"[1-9][0-9]{0,4}\r?\n", reply[0]) or proc.poll() is not None:
                    raise RuntimeError("Freefall did not start. Check the local Python installation and dependencies.")
                self.url = f"ws://127.0.0.1:{int(reply[0])}/v1/session"
                atexit.register(self.close)
                return self.url
            except BaseException:
                self.close()
                raise

    def close(self) -> None:
        with self._lock:
            atexit.unregister(self.close)
            proc = self.process
            self.url = self.session_token = ""
            if proc is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                proc.stdout.close()
                self.process = None
            if self._run is not None:
                self._run.cleanup()
                self._run = None


class _Wire:
    """Restrict the supported protocol without changing Freefall source."""

    def __init__(self, ws, fake, token):
        self.ws, self.fake, self.token = ws, fake, token
        self.mode = None
        self.request = ws.request
        self.close = ws.close

    async def recv(self):
        raw = await self.ws.recv()
        if not isinstance(raw, str):
            raise ValueError
        data = json.loads(raw)["data"]
        if not isinstance(data, dict) or data.get("mode", "dry-run") not in (
                ("dry-run", "guide") if self.fake else ("dry-run", "guide", "background")):
            raise ValueError
        self.mode = data.get("mode", "dry-run")
        return raw

    async def __aiter__(self):
        async for msg in self.ws:
            # Accept screen JPEGs only. No live streaming model or audio requests.
            if isinstance(msg, bytes):
                if msg[:1] != b"\x01":
                    await self.ws.close(1008, "Only screen frames are supported")
                    return
            else:
                kind = json.loads(msg)["type"]
                if not isinstance(kind, str) or kind.startswith(("live.", "input.audio.")):
                    await self.ws.close(1008, "Use Tara's local speech recognition")
                    return
            yield msg

    async def send(self, msg):
        if self.token and isinstance(msg, str) and self.token in msg:
            await self.ws.close(1008, "Invalid local model response")
            raise ValueError
        await self.ws.send(msg)


async def _serve(fake, endpoint, key, model, token):
    port = _validate(fake, endpoint, key, model)
    # A second line of defense alongside the explicit local provider and no-proxy client.
    def guard(event, args):
        if event == "socket.connect":
            if port is None or args[1] != ("127.0.0.1", port):
                raise PermissionError("Only the selected loopback planner is available.")
        elif event in ("socket.getaddrinfo", "socket.gethostbyname") and args[0] not in ("127.0.0.1", None):
            raise PermissionError("DNS requests are disabled.")
        elif event in ("socket.sendto", "socket.sendmsg", "subprocess.Popen"):
            raise PermissionError("External transports are disabled.")
    sys.addaudithook(guard)
    from freefall.config import Config
    from freefall.providers import _http
    from freefall.server import Hub
    from websockets.asyncio.server import serve

    if not fake:
        import httpx
        os.environ["OPENAI_COMPATIBLE_API_KEY"] = key
        # This isolated worker owns one private session. Register a loopback
        # provider just for this process. The Windows guide renders text only.
        from types import ModuleType
        from freefall.providers import VENDORS
        from freefall.providers.openai_compatible import OpenAICompatibleProvider

        class TaraProvider(OpenAICompatibleProvider):
            def payload(self, messages, images, max_tokens):
                data = super().payload(messages, images, max_tokens)
                data["temperature"] = 0.0
                if current_wire is not None and current_wire.mode == "guide":
                    data["max_tokens"] = min(max_tokens, 112)
                    data["grammar"] = r'root ::= "say \"" [^"\\\r\n]+ "\""'
                    for item in data["messages"]:
                        if item["role"] == "system" and isinstance(item["content"], str):
                            item["content"] += (
                                "\nWindows text-only guide. Output a single say line with a brief "
                                "answer. No overlays, drawings, action claims or further commands. "
                                "Use only evidence in the current app. If unsure, say so."
                            )
                            break
                return data

        module = ModuleType("freefall.providers.tara_local")
        module.create = lambda name, cfg: TaraProvider(name, key, endpoint)
        sys.modules[module.__name__] = module
        VENDORS["openai-compatible"] = "tara_local"
        # Reuse Freefall's standard pooled client, with time for CPU image prefill.
        _http.client(endpoint).timeout = httpx.Timeout(connect=5, read=120, write=30, pool=10)
    cfg = Config(
        provider="fake:demo" if fake else "openai-compatible:" + model,
        decider="local", base_urls={} if fake else {"openai-compatible": endpoint},
        key_envs={} if fake else {"openai-compatible": ["OPENAI_COMPATIBLE_API_KEY"]},
        data_dir=str(Path.cwd()), runs_dir=str(Path.cwd() / "runs"), app_notes=False,
        log_sessions=False, drive_allowed=False, confirmations=True, max_seconds=120, max_tokens=192, max_turns=4,
        stt="whisper-local", live_provider="", grounder="", pointer="",
    )
    hub = Hub(cfg)
    busy = False
    current_wire = None

    def authorize(ws, request):
        if token:
            provided = request.headers.get_all("Authorization")
            if len(provided) != 1 or not hmac.compare_digest(provided[0].encode(), ("Bearer " + token).encode()):
                return ws.respond(403, "Session not authorized.")
        return None

    async def connect(ws):
        nonlocal busy, current_wire
        if busy:
            await ws.close(1013, "One client at a time")
            return
        busy = True
        try:
            current_wire = _Wire(ws, fake, key)
            await hub.websocket(current_wire)
        finally:
            current_wire = None
            busy = False

    try:
        async with serve(connect, "127.0.0.1", 0, origins=[None], max_size=8 << 20,
                         close_timeout=1, compression=None, server_header=None, process_request=authorize) as server:
            print(server.sockets[0].getsockname()[1], flush=True)
            await asyncio.to_thread(sys.stdin.buffer.read, 1)
    finally:
        await _http.aclose_all()


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    logging.disable(logging.CRITICAL)
    asyncio.run(_serve(**json.loads(sys.stdin.buffer.readline(2048))))
