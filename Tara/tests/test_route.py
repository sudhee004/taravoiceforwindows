import unittest
import threading
from unittest.mock import patch,Mock
import engine
import desktop
from engine import Step

class Route(unittest.TestCase):
    def test_current_request_isolated(self):
        for text in ("open chrome and in that open gmail","Open Chrome and then open Gmail.",
                     "Hey Tara, open Gmail in Google Chrome", "In chrome open gmail","open chrome and open g mail",
                     "Open Chrome, then go to Gmail","launch Gmail","open my gmail account","Open email in a Chrome", "Chrome Gmail open","In Chrome please open my mail","I want to open my email in Chrome","my email in Chrome open","open chrome and in that open email","open email in the Chrome"):
            with self.subTest(text=text):
                self.assertEqual(engine.parse_request(text),[Step("site","Gmail")])
    def test_from_user(self):
        api=Mock()
        e=engine.Engine(api)
        e.history=[["open whatsapp",["ok"]],["open notepad",["ok"]]]
        e.last_at=engine.time.monotonic()
        with patch.object(desktop.subprocess,'Popen') as popen:
            e.run("open chrome and in that open gmail","act",None,threading.Event(),Mock(),Mock())
            api.ask.assert_not_called()
            popen.assert_called_once()
            cmd=popen.call_args.args[0]
            self.assertEqual(len(cmd),2)
            self.assertEqual(cmd[1],"https://mail.google.com/mail/")
            self.assertTrue(cmd[0].lower().endswith("chrome.exe"))
    def test_rejection(self):
        for target in ['open chrome','open notepad','whatsapp','open gmail','inbox']:
            with self.assertRaises(ValueError):
                engine.validate_generated({'steps':[{'op':'tab','value':target}]},'open chrome and in that open gmail')
        with self.assertRaises(ValueError):
            engine.validate_generated({'steps':[{'op':'app','value':'Notepad'}]},'please open Gmail')
        with self.assertRaises(ValueError):
            engine.validate_generated({'steps':[{'op':'screenshot','value':''}]},'help me')
        self.assertIsNone(engine.web_goal("open gmail and send this email"))
    def test_no_cross_task_memory(self):
        fake=Mock()
        fake.ask.return_value='{"steps":[{"op":"answer","value":""}]}'
        e=engine.Engine(fake)
        e.history=[["old task",["private details"]]]
        e.last_at=engine.time.monotonic()
        e.run("please explain something","act",None,threading.Event(),Mock(),Mock())
        self.assertEqual(fake.ask.call_args_list[0].args[1],"explain something")
    def test_draft(self):
        e=engine.Engine(Mock())
        for text in ("Draft an email to my manager saying I will be 15 minutes late.","Make it 30 minutes."):
            e.run(text,"act",None,threading.Event(),Mock(),Mock())
        self.assertEqual(e.draft,"I will be 30 minutes late.")
    def test_basic(self):
        self.assertEqual(engine.parse_request("Hey Tara, open Notepad"),[Step("app","Notepad")])
        self.assertEqual(engine.parse_request("Open WhatsApp"),[Step("app","WhatsApp")])
        self.assertEqual(engine.parse_request("next tab"),[Step("tab","next")])
        self.assertEqual(engine.parse_request("go to the budget tab"),[Step("tab","budget")])
    def test_no_live_actions(self):
        e=engine.Engine(Mock())
        with patch.object(desktop,"helper") as action:
            with self.assertRaises(InterruptedError):
                e.run("take a screenshot","act",(1,2),threading.Event(),Mock(),lambda q:False)
            action.assert_not_called()
