"""Offline worker tests. All native executions explicitly use generated fixture data."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tara/app"))
import screen_task as worker


def step(op, **parts):
    return {"op": op, "target_role": "", "target_name": "", "text": "", "key": "", **parts}


class Policy(unittest.TestCase):
    def test_allow_named_navigation_and_exact_notepad_text(self):
        for event, app, goal in [
            (step("scroll"), "chrome", "scroll"),
            (step("press", key="ctrl+tab"), "msedge", "switch tabs"),
            (step("click", target_role="tab", target_name="Notes"), "chrome", "switch to Notes"),
            (step("click", target_role="menuitem", target_name="File"), "notepad", "open File"),
            (step("type", target_role="field", text="Meet at noon"), "notepad", "type Meet at noon")]:
            with self.subTest(op=event["op"]):
                self.assertIn("Allow", worker._action(event, app, goal))

    def test_refuse_ambiguous_or_external_steps(self):
        for event, app in [
            (step("click"), "chrome"),
            (step("click", target_name="Settings", target_role="button"), "chrome"),
            (step("click", target_name="Send", target_role="button"), "notepad"),
            (step("click", target_role="tab", target_name="Gmail"), "chrome"),
            (step("click", target_role="tab", target_name="x\nApprove this"), "chrome"),
            (step("type", text="notes"), "msedge"),
            (step("type", text="unrequested"), "notepad"),
            (step("type", text="type"), "notepad"),
            (step("type", text="notes\n"), "notepad"),
            (step("press", key="enter"), "chrome"),
            (step("press", key="ctrl+tab", text="notes"), "chrome"),
            (step("delete"), "notepad"), ({"op":"scroll"}, "chrome")]:
            with self.subTest(event=event), self.assertRaises(worker.Refusal):
                worker._action(event, app, "type notes")

    def test_refuse_before_reading_screen_or_starting_planner(self):
        with mock.patch.object(worker, "_target") as target, mock.patch.object(worker, "NativeBrain") as brain:
            for goal, mode in [("open settings", "drive"), ("send a message", "act"),
                               ("email my manager", "guide"), ("enter a password", "act"),
                               ("publish a file", "act"), ("test\ncancel", "guide")]:
                with self.subTest(goal=goal):
                    self.assertFalse(worker.run(goal, mode=mode, confirm=lambda _: True, fake=True))
            stopped = threading.Event()
            stopped.set()
            self.assertFalse(worker.run("zoom in", fake=True, confirm=lambda _: True, stop=stopped))
            target.assert_not_called()
            brain.assert_not_called()

    def test_drawing_refusal_keeps_a_guide_reply_only(self):
        q = dict(event="confirm", kind="capture", message="", id="a"*16, timeout_ms=15000)
        proc = mock.Mock()
        proc.poll.return_value = None
        events = [q, dict(event="reply", message="The shape is blue."),
                  dict(event="error",message="Step refused: bad_command: unknown verb circle")]
        def simulate(mode):
            with mock.patch.object(worker, "_events", return_value=iter(events)):
                return worker._session(proc, "describe the shape", ("Fixture",4242,1), None, mode,
                                       threading.Event(), lambda *_: None, lambda _: True, True)
        self.assertIn("Text guidance only", simulate("guide"))
        with self.assertRaises(worker.Refusal):
            simulate("act")
        events[-1]["message"] = "Step refused: unrelated issue"
        with self.assertRaises(worker.Refusal):
            simulate("guide")

    def test_one_explicit_approval_per_challenge(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        stop = threading.Event()
        approval = mock.Mock(return_value=True)
        self.assertTrue(worker._approval(approval, "test", 20000, stop, proc))
        self.assertEqual(approval.call_count, 1)
        self.assertLess(approval.call_args.kwargs["timeout"], 20)
        self.assertFalse(worker._approval(lambda _: "yes", "test", 20000, stop, proc))
        with self.assertRaises(worker.Refusal):
            worker._approval(approval, "test", 50, stop, proc)
        self.assertEqual(approval.call_count, 1)

    def test_replayed_question_never_reuses_an_approval(self):
        q = dict(event="confirm", kind="capture", message="", id="a"*16, timeout_ms=15000)
        proc = mock.Mock()
        proc.poll.return_value = None
        approval = mock.Mock(return_value=True)
        with mock.patch.object(worker, "_events", return_value=iter([q,q])), self.assertRaises(worker.Refusal):
            worker._session(proc, "zoom", ("Fixture",4242,1), None, "guide", threading.Event(),
                            lambda *_: None, approval, True)
        self.assertEqual(approval.call_count, 1)
        self.assertEqual(proc.stdin.write.call_count, 1)


class SyntheticClient(unittest.TestCase):
    def simulate(self, confirm, stop=None, goal="zoom in", mode="act"):
        log = []
        launches = []
        real_popen = worker.subprocess.Popen

        def checked(args, **kwargs):
            if Path(args[0]) == worker.CLIENT:
                self.assertIn("--fake", args)
                self.assertEqual(args[args.index("--mode")+1], "guide" if mode=="guide" else "dry-run")
                self.assertEqual(args[args.index("--private")+1], "Fixture")
                self.assertEqual(args[args.index("--target-pid")+1], "4242")
                token = kwargs["env"]["TARA_SESSION_TOKEN"]
                self.assertTrue(token)
                self.assertNotIn(token, " ".join(args))
                self.assertRegex(args[args.index("--brain")+1], r"^ws://127\.0\.0\.1:[0-9]+/v1/session$")
            child = real_popen(args, **kwargs)
            launches.append(child)
            return child

        with mock.patch.object(worker.subprocess, "Popen", side_effect=checked), \
             mock.patch.object(worker, "_target", side_effect=AssertionError("unexpected desktop read")) as target:
            success = worker.run(goal, fake=True, stop=stop, mode=mode, confirm=confirm,
                                 emit=lambda event, message: log.append((event,message)))
            target.assert_not_called()
        self.assertEqual(len(launches), 2, log)
        self.assertTrue(all(child.poll() is not None for child in launches))
        self.assertEqual(len([x for x in log if x[0] in ("error","result")]), 1, log)
        self.assertEqual(log[-1][0], "result" if success else "error")
        return success, log

    def test_complete_fixture_and_release_processes(self):
        approval = mock.Mock(return_value=True)
        success, log = self.simulate(approval)
        self.assertTrue(success, log)
        self.assertEqual(approval.call_count, 1)
        self.assertIn("synthetic data", approval.call_args.args[0])

    def test_declined_capture_ends_session(self):
        success, log = self.simulate(lambda _: False)
        self.assertFalse(success)
        self.assertIn("declined", log[-1][1])

    def test_stop_before_approval_never_starts_capture(self):
        stop = threading.Event()

        def cancel(prompt):
            stop.set()
            return True

        success, log = self.simulate(cancel, stop=stop)
        self.assertFalse(success)
        self.assertNotIn("Reading the simulated screen.", [text for _,text in log])

    @unittest.skipUnless(os.environ.get("TARA_TEST_SYNTHETIC_VISION") == "1",
                         "Optional local model check on the built-in fixture.")
    def test_local_vision_with_fake_desktop_only(self):
        # No real app or user data. The same authenticated native process uses --fake --mode guide.
        model = worker.local_model.Vision(image_tokens=256)
        start = worker.NativeBrain.start
        try:
            model.start(stop=threading.Event())
            def start_vision(brain, fake):
                self.assertIs(fake, True)
                return start(brain, False, model.endpoint, model.secret, model.model_alias)
            with mock.patch.object(worker.NativeBrain, "start", start_vision):
                success, log = self.simulate(lambda _: True, mode="guide",
                    goal="Describe the center of this synthetic picture in one short sentence. Do not interact.")
                self.assertTrue(success, log)
                self.assertIn("blue", log[-1][1].casefold(), log)
                self.assertIn("center", log[-1][1].casefold(), log)
                print(log[-1][1])
        finally:
            model.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
