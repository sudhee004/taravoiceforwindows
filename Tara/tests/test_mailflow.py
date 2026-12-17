"""Run with python -m unittest -v test_mailflow inside the containing folder."""

from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import os

from mailflow import MailFlow, LIMIT


class MailTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.downloads = self.root / "Downloads"
        self.downloads.mkdir()
        self.out = self.root / "Drafts"
        self.flow = MailFlow(self.downloads)

    def say(self, *lines):
        reply = None
        for line in lines:
            reply = self.flow.handle(line)
            self.assertIsInstance(reply, str, line)
        return reply

    def compose(self):
        self.say("Compose an email", "J dot Ray plus demo at example dot org",
                 "Meeting update", "Can we meet at three?")
        self.assertEqual(self.flow.to, "j.ray+demo@example.org")
        self.assertFalse(self.flow.ready)

    def test_dialogue_and_corrections(self):
        self.assertIsNone(self.flow.handle("pause YouTube"))
        self.assertFalse(self.flow.active)
        self.say("Send an email to my manager")
        self.assertEqual(self.flow.to, "")
        self.say("alex at the rate example dot com", "Subject is figures",
                 "body is Here are the details.", "no")
        self.assertTrue(self.flow.ready)
        self.assertEqual(self.flow.to, "alex@example.com")
        self.say("Change recipient to jane underscore doe at example dot net",
                 "Change the subject to Final figures", "change body")
        self.assertFalse(self.flow.ready)
        self.say("Here are the final details.")
        self.assertTrue(self.flow.ready)
        self.assertEqual(self.flow.to, "jane_doe@example.net")
        self.assertEqual(self.flow.subject, "Final figures")
        self.assertIn("Here are the final details.", self.flow.summary())
        self.assertIn("Nothing was sent", self.say("send it"))
        self.assertFalse(self.out.exists())

    def test_incomplete_cancelled_and_header_injection(self):
        self.say("Write an email", "anna@example.org\r\nBcc: hidden@example.org")
        self.assertEqual(self.flow.to, "")
        self.say("anna@example.org", "Hello\nBcc: any@example.org")
        self.assertEqual(self.flow.subject, "")
        with self.assertRaises(ValueError):
            self.flow.export(self.out)
        self.say("cancel")
        self.assertFalse(self.flow.active)
        self.assertFalse(self.flow.ready)
        self.assertEqual(self.flow.summary(), "")
        self.assertFalse(self.out.exists())

    def test_unsent_eml_and_no_early_reads(self):
        doc = self.downloads / "Résumé 2026.pdf"
        content = b"%PDF-fictional file"
        doc.write_bytes(content)
        self.compose()
        with patch("mailflow.os.open", side_effect=AssertionError("premature open")), \
             patch("pathlib.Path.open", side_effect=AssertionError("premature read")):
            reply = self.say("attach my resume from downloads")
            self.assertIn(doc.name, reply)
            self.assertEqual(self.flow.attachments, [])
            self.assertFalse(self.flow.ready)
            self.say("yes")
            self.assertEqual(self.flow.attachments, [doc])
            self.assertTrue(self.flow.ready)
        saved = self.flow.export(self.out)
        self.assertEqual(saved.parent, self.out)
        self.assertEqual(saved.suffix, ".eml")
        self.assertFalse(self.flow.active)
        msg = BytesParser(policy=default).parsebytes(saved.read_bytes())
        self.assertEqual(msg["X-Unsent"], "1")
        self.assertEqual(str(msg["To"]), "j.ray+demo@example.org")
        self.assertEqual(str(msg["Subject"]), "Meeting update")
        self.assertEqual(msg.get_body().get_content().rstrip(), "Can we meet at three?")
        item, = msg.iter_attachments()
        self.assertEqual(item.get_filename(), doc.name)
        self.assertEqual(item.get_payload(decode=True), content)
        self.compose()
        self.say("skip")
        second = self.flow.export(self.out)
        self.assertNotEqual(saved, second)
        self.assertTrue(saved.exists())
        self.assertEqual(list(BytesParser(policy=default).parsebytes(second.read_bytes()).iter_attachments()), [])

    def test_ambiguous_name_requires_explicit_selection(self):
        self.compose()
        for name in ("Resume May.pdf", "Résumé April.pdf"):
            (self.downloads / name).write_bytes(b"fiction")
        self.assertIn("Which file", self.say("resume"))
        self.say("yes")
        self.assertEqual(self.flow.attachments, [])
        self.assertFalse(self.flow.ready)
        self.say("resume april dot pdf")
        self.assertEqual(self.flow.attachments, [self.downloads / "Résumé April.pdf"])
        self.say("remove attachments")
        self.assertTrue(self.flow.ready)
        self.assertEqual(self.flow.attachments, [])

    def test_changed_between_search_selection_and_export(self):
        doc = self.downloads / "plan.txt"
        doc.write_bytes(b"first")
        self.compose()
        self.say("plan")
        doc.write_bytes(b"second version")
        self.say("yes")
        self.assertFalse(self.flow.ready)
        self.assertEqual(self.flow.attachments, [])
        self.say("plan", "yes")
        self.assertTrue(self.flow.ready)
        doc.write_bytes(b"third version, changed")
        with self.assertRaises(ValueError):
            self.flow.export(self.out)
        self.assertFalse(self.out.exists())

    def test_unacceptable_inputs_and_missing_folder(self):
        (self.root / "private.txt").write_text("fiction", encoding="utf8")
        (self.downloads / "hidden.exe.pdf").touch()
        (self.downloads / "installer.exe").touch()
        (self.downloads / "nested").mkdir()
        (self.downloads / "nested" / "private.txt").touch()
        self.compose()
        for query in ("../private.txt", "private", r"C:\private.txt", "hidden", "installer",
                      "report.txt:stream", "nul.pdf", "a\u202eb.pdf", "bad\nname"):
            self.say(query)
            self.assertFalse(self.flow.ready)
            self.assertEqual(self.flow.attachments, [])
        self.flow.downloads = self.root / "not-there"
        self.say("anything")
        self.assertFalse(self.flow.ready)

    def test_symlink_is_rejected(self):
        private = self.root / "private.txt"
        private.touch()
        try:
            (self.downloads / "look.txt").symlink_to(private)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.compose()
        self.say("look", "yes")
        self.assertEqual(self.flow.attachments, [])
        self.assertFalse(self.flow.ready)

    def test_cloud_placeholder_or_reparse_attribute(self):
        doc = self.downloads / "paper.pdf"
        doc.touch()
        self.compose()
        original = Path.lstat
        for flag in (0x400, 0x1000, 0x40000, 0x400000):
            def marked(path):
                result = original(path)
                if path != doc:
                    return result
                return type("Placeholder", (), {"st_mode": result.st_mode, "st_file_attributes": flag})()
            with patch.object(Path, "lstat", marked):
                self.say("paper", "yes")
                self.assertEqual(self.flow.attachments, [])
                self.assertFalse(self.flow.ready)

    def test_total_limit(self):
        for name, size in (("big.pdf", LIMIT + 1), ("first.pdf", LIMIT), ("extra.txt", 1)):
            with (self.downloads / name).open("wb") as f:
                f.truncate(size)
        self.compose()
        self.say("big", "yes")
        self.assertEqual(self.flow.attachments, [])
        self.say("first", "yes", "attach extra")
        self.assertIn("15 MiB", self.say("yes"))
        self.assertEqual(self.flow.attachments, [self.downloads / "first.pdf"])
        self.assertFalse(self.flow.ready)


if __name__ == "__main__":
    main()
