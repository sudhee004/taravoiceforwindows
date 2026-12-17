"""No desktop, microphone, real model or external network. Every invocation forces --fake."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import unittest

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

EXE = Path(__file__).resolve().parents[3] / ".build-tara" / "debug" / "freefall-windows.exe"


class BridgeTests(unittest.TestCase):
    def run_case(self, scenario, mode="background", cmd="scroll 180 160 0 80", pid=4242, name="Fixture"):
        key = secrets.token_urlsafe()
        self.received = []
        self.events = []
        self.auth = []
        failures = []

        def authorize(ws, request):
            correct = request.headers.get("Authorization") == "Bearer " + key
            self.auth.append(correct)
            if not correct:
                return ws.respond(401, "Denied")

        def handler(ws):
            def send(kind, **data):
                ws.send(json.dumps(dict(type=kind, data=data, session="s")))
            try:
                for line in ws:
                    if isinstance(line, bytes):
                        self.received.append(("binary", len(line)))
                        continue
                    obj = json.loads(line)
                    kind, data = obj["type"], obj["data"]
                    self.received.append((kind, data))
                    if kind == "session.create":
                        self.assertEqual(data["target_app"], name)
                        self.assertEqual(data["mode"], mode)
                        self.assertNotIn("drive", data["modes"])
                        send("session.created", session="s", brain="mock")
                    elif kind == "input.text.append":
                        self.assertIn("binary", [k for k, _ in self.received])
                        send("computer.label.updated", label="Working")
                        if scenario == "guide":
                            send("say", text="Synthetic guide")
                            send("task.updated", task_id=1, state="done", title="Guide")
                        else:
                            send("confirm.request", confirm_id="safety-1", countdown_s=6, summary="Review synthetic step")
                    elif kind == "confirm.reply" and data.get("approved"):
                        send("computer.commands", cmds=[dict(line=cmd, cmd_id="c", frame_seq=1, mode=mode)])
                    elif kind == "computer.command.results":
                        if data["results"][0]["ok"]:
                            send("say", text="Synthetic reply")
                            send("task.updated", task_id=1, state="done", title="Done")
            except ConnectionClosed:
                pass
            except Exception as error:
                failures.append(error)

        def reply(obj):
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        with serve(handler, "127.0.0.1", 0, process_request=authorize, close_timeout=1) as server:
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            url = f"ws://127.0.0.1:{server.socket.getsockname()[1]}/v1/session"
            args = [str(EXE), "--tara-stdio", "--target-pid", str(pid), "--fake", "--mode", mode,
                    "--brain", url, "--seconds", "6", "--text", "test"]
            if name:
                args.extend(["--private", name])
            env = dict(os.environ, TARA_SESSION_TOKEN=key if scenario != "wrong_token" else "other")
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  encoding="utf-8", env=env) as proc:
                timer = threading.Timer(11, proc.kill)
                timer.start()
                try:
                    for line in proc.stdout:
                        self.assertNotIn(key, line)
                        item = json.loads(line)
                        self.events.append(item)
                        if item["event"] != "confirm":
                            continue
                        kind = item["kind"]
                        if kind == "capture":
                            self.assertFalse(self.auth, "Session started before approval")
                        if scenario == "stop_" + kind:
                            reply({"stop": True})
                        elif scenario == "eof_" + kind:
                            proc.stdin.close()
                        elif scenario == "wrong_id_" + kind:
                            reply({"id": "not-the-active-id", "approved": True})
                        else:
                            reply({"id": item["id"], "approved": scenario != "deny_" + kind})
                    rc = proc.wait(timeout=2)
                finally:
                    timer.cancel()
            server.shutdown()
            t.join(3)
        if failures:
            raise failures[0]
        self.assertTrue(self.events)
        self.assertIn(self.events[-1]["event"], ["done", "stopped", "error"])
        self.assertEqual(rc == 0, self.events[-1]["event"] == "done", self.events)
        return rc

    def test_private_fake_background(self):
        self.assertEqual(self.run_case("allow"), 0, self.events)
        self.assertEqual(self.auth, [True])
        cmds = [e for e in self.events if e["event"] == "confirm"]
        self.assertEqual([e["kind"] for e in cmds], ["capture", "safety", "action"])
        self.assertEqual(len({e["id"] for e in cmds}), 3)
        self.assertEqual(cmds[-1]["op"], "scroll")
        self.assertIn("reply", [e["event"] for e in self.events])
        self.assertIn("progress", [e["event"] for e in self.events])

    def test_refuse_wrong_token(self):
        self.assertNotEqual(self.run_case("wrong_token"), 0)
        self.assertEqual(self.auth, [False])
        self.assertEqual(self.received, [])

    def test_dry_and_guide(self):
        for scenario, mode in (("guide", "guide"), ("allow", "dry-run")):
            with self.subTest(mode=mode):
                self.assertEqual(self.run_case(scenario, mode=mode), 0, self.events)
                self.assertFalse(any(e.get("kind") == "action" for e in self.events))

    def test_fail_closed(self):
        for action in ("deny", "stop", "wrong_id", "eof"):
            for kind in ("capture", "safety", "action"):
                with self.subTest(action=action, kind=kind):
                    self.assertNotEqual(self.run_case(action + "_" + kind), 0)
                    self.assertTrue(any(e.get("kind") == kind for e in self.events), self.events)
                    if kind == "capture":
                        self.assertFalse(self.auth)
                    else:
                        self.assertIn("computer.input.nack", [k for k, _ in self.received])
                    for event, payload in self.received:
                        if event == "computer.command.results":
                            self.assertFalse(any(r["ok"] for r in payload["results"]))

    def test_invalid_scope_and_unsupported_action(self):
        for args in ({"mode": "drive"}, {"pid": 999}, {"name": None}):
            with self.subTest(args=args):
                self.assertNotEqual(self.run_case("allow", **args), 0)
                self.assertFalse(self.auth)
                self.assertEqual([e["event"] for e in self.events], ["error"])
        for command in ("click 20 20", "press delete"):
            with self.subTest(command=command):
                self.assertNotEqual(self.run_case("allow", cmd=command), 0)
                self.assertFalse(any(e.get("kind") == "action" for e in self.events))


if __name__ == "__main__":
    unittest.main(verbosity=2)
