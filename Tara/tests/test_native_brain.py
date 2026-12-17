"""Exercise the real Freefall session and planner offline, using a generated JPEG.

Run with this project's .venv Python. No native input, account or screen is used.
"""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import socket
from socketserver import TCPServer
import struct
import sys
import threading
import unittest
from urllib.parse import urlsplit

from PIL import Image
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tara" / "app"))
from native_brain import NativeBrain


def send(ws, kind, **data):
    ws.send(json.dumps({"type": kind, "data": data}))


def exercise(url, token="", secret=""):
    headers = {"Authorization": "Bearer " + token} if token else {}
    with connect(url, proxy=None, additional_headers=headers, close_timeout=2) as ws:
        send(ws, "session.create", platform="windows", client="tara-fixture",
             mode="dry-run", modes=["dry-run"], input_backend="dry-run")
        created = json.loads(ws.recv(timeout=12))
        assert created["type"] == "session.created" and created["data"]["decider"] == "local"
        buf = BytesIO()
        Image.new("RGB", (128, 96), "white").save(buf, "JPEG")
        ws.send(struct.pack(">BdI", 1, 0.5, 17) + buf.getvalue())
        send(ws, "media.frame.meta", seq=17, display=1)
        send(ws, "input.text.append", text="Describe this synthetic blank fixture")
        cmds = []
        for _ in range(100):
            raw = ws.recv(timeout=15)
            if any(s and s in raw for s in (secret, token)):
                raise AssertionError("A credential appeared on the session connection")
            evt = json.loads(raw)
            kind, data = evt["type"], evt["data"]
            if kind == "computer.commands":
                results = []
                for c in data["cmds"]:
                    cmds.append(c["line"])
                    results.append(dict(cmd_id=c["cmd_id"], at=1, ok=True, error=""))
                # Simulated acknowledgements only. No commands are executed.
                send(ws, "computer.command.results", results=results)
            elif kind in ("error", "confirm.request"):
                raise AssertionError("Unexpected event: " + kind)
            elif kind == "task.updated" and data["state"] in ("done", "stopped", "failed"):
                return created["data"], data["state"], cmds
        raise AssertionError("No terminal result")


@contextmanager
def local_planner(key):
    """Simulate just the downstream SSE endpoint. No external hosts or DNS."""
    calls = []

    class Planner(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers.get("Authorization") == "Bearer " + key, body))
            answer = {"choices": [{"delta": {"content": 'done "Local synthetic fixture"\n'}}]}
            raw = ("data: " + json.dumps(answer) + "\n\ndata: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with TCPServer(("127.0.0.1", 0), Planner) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}/v1", calls
        finally:
            server.shutdown()
            worker.join(timeout=3)


class NativeBrainTests(unittest.TestCase):
    def brain(self, **kw):
        b = NativeBrain(ROOT, **kw)
        self.addCleanup(b.close)
        return b

    def test_offline_demo_and_shutdown(self):
        b = self.brain()
        url = b.start()
        self.assertRegex(url, r"^ws://127\.0\.0\.1:[0-9]+/v1/session$")
        run = Path(b._run.name)
        self.assertEqual(run.parent, ROOT / ".tmp")
        child = b.process
        with self.assertRaises(RuntimeError):
            b.start()
        created, state, cmds = exercise(url)
        self.assertEqual(created["provider"], "fake:demo")
        self.assertEqual(state, "done")
        self.assertIn("click 64 48", cmds)
        self.assertTrue(any(line.startswith("done ") for line in cmds))
        self.assertFalse(any(p.is_file() for p in run.rglob("*")))
        b.close()
        b.close()
        self.assertFalse(run.exists())
        self.assertIsNotNone(child.poll())
        self.assertEqual(b.url, "")
        with socket.socket() as s:
            s.settimeout(0.5)
            self.assertNotEqual(s.connect_ex(("127.0.0.1", urlsplit(url).port)), 0)

    def test_loopback_image_model_and_session_auth(self):
        b = self.brain(authenticate=True)
        key = secrets.token_hex(24)
        model = "Qwen3-VL-2B-Instruct"
        with local_planner(key) as (endpoint, calls):
            url = b.start(False, endpoint, key, model)
            self.assertNotEqual(key, b.session_token)
            self.assertNotIn(key, str(b.process.args))
            self.assertNotIn(b.session_token, str(b.process.args))
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                with self.assertRaises(InvalidStatus):
                    with connect(url, proxy=None, additional_headers=headers):
                        pass
            created, state, cmds = exercise(url, b.session_token, key)
            self.assertEqual(created["provider"], "openai-compatible:" + model)
            self.assertEqual(state, "done")
            self.assertIn('done "Local synthetic fixture"', cmds)
            self.assertEqual(len(calls), 1)
            path, auth_ok, payload = calls[0]
            self.assertTrue(auth_ok)
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(payload["model"], model)
            self.assertTrue(payload["stream"])
            self.assertIn("data:image/jpeg;base64,", json.dumps(payload["messages"]))
            self.assertNotIn(key, json.dumps(payload))
            self.assertFalse(any(p.is_file() for p in Path(b._run.name).rglob("*")))
        b.close()
        self.assertFalse(b.session_token)

    def test_reject_unsafe_settings_before_start(self):
        b = self.brain()
        key = secrets.token_hex(24)
        for endpoint in ("", "http://localhost:7654/v1", "http://10.2.3.4:7654/v1",
                         "http://127.0.0.1:80@bad.invalid/v1", "http://127.0.0.1:0/v1",
                         "http://127.0.0.1:65536/v1", "https://127.0.0.1:7654/v1",
                         "http://127.0.0.1:7654/v1?bad=1", "http://127.0.0.1:7654/v1/"):
            with self.assertRaises(ValueError) as failure:
                b.start(False, endpoint, key)
            self.assertNotIn(key, str(failure.exception))
        endpoint = "http://127.0.0.1:7654/v1"
        for args in [(False, endpoint, ""), (False, endpoint, key + "\n"),
                     (False, endpoint, key, "bad:model"), (True, endpoint, key)]:
            with self.assertRaises(ValueError):
                b.start(*args)
        self.assertIsNone(b.process)

    def test_browser_origin_drive_and_live_are_refused(self):
        b = self.brain()
        url = b.start()
        with self.assertRaises(InvalidStatus):
            with connect(url, proxy=None, origin="https://browser.invalid"):
                pass
        with connect(url, proxy=None) as ws:
            send(ws, "session.create", mode="drive", modes=["drive"], drive_consent=True)
            with self.assertRaises(ConnectionClosed):
                ws.recv(timeout=3)
        with connect(url, proxy=None) as ws:
            send(ws, "session.create", mode="dry-run")
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "session.created")
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "computer.label.updated")
            send(ws, "live.start")
            with self.assertRaises(ConnectionClosed):
                ws.recv(timeout=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
