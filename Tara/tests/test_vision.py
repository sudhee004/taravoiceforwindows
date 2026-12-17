"""Tara vision checks. Set TARA_TEST_VISION=1 to load the installed CPU models.

All images are generated in memory and native inputs are simulated.
"""
from __future__ import annotations

import base64
import http.client
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tara" / "app"))
from local_model import Local, Vision, QUIET
from native_brain import NativeBrain


class VisionTest(unittest.TestCase):
    def test_settings_and_cancellation(self):
        self.assertEqual(Local.model_alias, "tara")
        self.assertEqual(Local()._options(), [])
        for value in (True, "512", 63, 1025):
            with self.assertRaises(ValueError):
                Vision(image_tokens=value)
        v = Vision(image_tokens=256)
        self.addCleanup(v.close)
        self.assertEqual(v._options()[v._options().index("--image-max-tokens") + 1], "256")
        self.assertEqual(len(v._artifacts()), 2)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(RuntimeError):
            v.start(stop)
        self.assertIsNone(v.process)

    def test_corrupt_projector_refused_before_launch(self):
        import hashlib
        good_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        v = Vision()
        self.addCleanup(v.close)
        with patch.object(v, "_artifacts", return_value=[(Path(__file__), good_hash),
                                                         (Path(__file__), "0" * 64)]), \
             patch("subprocess.Popen") as launcher:
            with self.assertRaisesRegex(RuntimeError, "verification failed"):
                v.start()
            launcher.assert_not_called()
        self.assertFalse(v._claimed)

    @unittest.skipUnless(os.environ.get("TARA_TEST_VISION") == "1", "opt-in local model test")
    def test_vision_inference_and_authentication(self):
        from PIL import Image
        v = Vision()
        self.addCleanup(v.close)
        before = time.monotonic()
        v.start()
        ready = time.monotonic()
        self.assertNotIn(v.secret, str(v.process.args))
        self.assertEqual(v.endpoint, f"http://127.0.0.1:{v.port}/v1")
        second = Vision()
        self.addCleanup(second.close)
        with self.assertRaisesRegex(RuntimeError, "already running"):
            second.start()
        conn = http.client.HTTPConnection("127.0.0.1", v.port, timeout=4)
        try:
            conn.request("POST", "/v1/chat/completions", b"{}", {"Content-Type": "application/json"})
            self.assertIn(conn.getresponse().status, (401, 403))
        finally:
            conn.close()
        image = BytesIO()
        Image.new("RGB", (256, 192), (0, 0, 255)).save(image, format="JPEG")
        url = "data:image/jpeg;base64," + base64.b64encode(image.getvalue()).decode("ascii")
        req = dict(model=v.model_alias, max_tokens=16, stream=False, temperature=0,
                   messages=[dict(role="user", content=[
                       {"type": "image_url", "image_url": {"url": url}},
                       {"type": "text", "text": "What color fills this entire image? Give one English word."}
                   ])])
        response = v.call("/v1/chat/completions", req, timeout=120)
        answer = response["choices"][0]["message"]["content"].strip().lower()
        self.assertIn("blue", answer)
        print(f"Verified blue synthetic JPEG. Startup {ready-before:.1f}s, inference {time.monotonic()-ready:.1f}s.")
        proc = v.process
        v.close()
        self.assertIsNotNone(proc.poll())
        self.assertFalse(v.secret)

    @unittest.skipUnless(os.environ.get("TARA_TEST_VISION_HUB") == "1", "opt-in Freefall and local vision")
    def test_real_vision_through_freefall(self):
        """Test guide-mode text over a real authenticated session, never OS input."""
        import json
        import struct
        from PIL import Image
        from websockets.sync.client import connect

        before = time.monotonic()
        model = Vision()
        self.addCleanup(model.close)
        brain = NativeBrain(ROOT, authenticate=True)
        self.addCleanup(brain.close)
        model.start()
        url = brain.start(False, model.endpoint, model.secret, model.model_alias)
        ready = time.monotonic()
        headers = {"Authorization": "Bearer " + brain.session_token}
        with connect(url, proxy=None, additional_headers=headers, close_timeout=2) as ws:
            def send(kind, **data):
                ws.send(json.dumps(dict(type=kind, data=data)))

            send("session.create", client="tara-synthetic-vision", platform="windows",
                 mode="guide", modes=["dry-run", "guide"], input_backend="dry-run")
            created = json.loads(ws.recv(timeout=10))
            self.assertEqual(created["type"], "session.created")
            self.assertEqual(created["data"]["provider"], "openai-compatible:" + model.model_alias)
            frame = BytesIO()
            Image.new("RGB", (256, 192), "blue").save(frame, format="JPEG")
            ws.send(struct.pack(">BdI", 1, 0.5, 17) + frame.getvalue())
            send("media.frame.meta", seq=17, display=1)
            send("input.text.append", text="What color fills this entire screenshot? Tell me the English color word only.")
            start = time.monotonic()
            first_answer = None
            for _ in range(120):
                packet = json.loads(ws.recv(timeout=130))
                kind, data = packet["type"], packet["data"]
                self.assertNotIn(kind, ("error", "confirm.request"))
                if kind == "computer.commands":
                    results = []
                    for command in data["cmds"]:
                        self.assertEqual(command["mode"], "guide")
                        line = command["line"].lower()
                        if first_answer is None and line.startswith("say ") and "blue" in line:
                            first_answer = time.monotonic()
                        # Acknowledge simulated rendering without touching the desktop.
                        results.append(dict(cmd_id=command["cmd_id"], at=1, ok=True, error=""))
                    send("computer.command.results", results=results)
                elif kind == "task.updated" and data["state"] in ("done", "stopped", "failed"):
                    self.assertEqual(data["state"], "done")
                    break
            else:
                self.fail("Freefall did not finish the test task.")
            self.assertIsNotNone(first_answer, "The vision model did not identify the generated image.")
            print(f"Freefall CPU vision startup {ready-before:.1f}s, first correct answer "
                  f"{first_answer-start:.1f}s after the request, done in {time.monotonic()-start:.1f}s.")

    @unittest.skipUnless(os.environ.get("TARA_TEST_NATIVE_FAKE") == "1", "opt-in native simulator")
    def test_rust_simulator(self):
        client = ROOT / ".build-local/debug/freefall-windows.exe"
        if not client.is_file():
            self.skipTest("Native simulator is not built")
        brain = NativeBrain(ROOT)
        self.addCleanup(brain.close)
        url = brain.start()
        demo = subprocess.run([str(client), "--fake", "--mode", "dry-run", "--brain", url,
                               "--seconds", "20", "--text", "Describe this synthetic fixture"],
                              cwd=ROOT / ".tmp", capture_output=True, text=True, timeout=30,
                              creationflags=QUIET)
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertIn("freefall/0.2", demo.stdout)
        self.assertIn("ok=true", demo.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
