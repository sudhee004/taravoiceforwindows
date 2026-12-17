"""Offline voice-led composition. Only export() may read attachment contents.

The caller must request explicit export approval before calling export().
No mail provider, address book, network or desktop access is used.
"""

from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
import os
import re
import stat
import tempfile
import unicodedata


LIMIT = 15 * 1024 * 1024
TYPES = {
    "pdf": "application/pdf", "txt": "text/plain", "csv": "text/csv",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "webp": "image/webp", "gif": "image/gif",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "odt": "application/vnd.oasis.opendocument.text",
}
_START = re.compile(
    r"^(?:please\s+)?(?:(?:start|new|compose|write|create|draft|send|prepare|make)"
    r"\s+(?:(?:me|a|an|new|the)\s+)*|)(?:e[ -]?mail|mail)"
    r"(?:\s+(?:to\s+)?(.*))?$", re.I,
)
_FIELD = re.compile(
    r"^(?:(?:change|edit|update|set|replace|correct)\s+)?(?:the\s+)?"
    r"(recipient|address|to|subject(?: line)?|body|message|attachment|file)"
    r"(?:\s+(?:is|to|with)\b)?(?:\s*:\s*|\s+|$)(.*)$", re.I,
)
_ATTACH = re.compile(
    r"^(?:(?:please|and)\s+)?(?:attach|include|add|choose|select)"
    r"(?:\s+(?:a|an|the|my))?(?:\s+(?:file|attachment))?(?:\s+(?:called|named))?(?:\s+|$)(.*)$",
    re.I,
)
_YES = {"yes", "yes please", "confirm", "correct", "yes attach it", "attach it", "use it"}
_NO = {"no", "none", "no thanks", "no attachment", "no attachments", "skip", "skip attachment",
       "without attachment", "no file", "nothing else", "that's all"}
_FIELDS = {"to": "What is the recipient's email address?", "subject": "What is the subject?",
           "body": "What should the email say?", "file": "Which file in Downloads?",
           "optional": "Any attachment? Say a filename from Downloads or say no."}


def _controls(s):
    return any(unicodedata.category(ch).startswith("C") for ch in s)


def _address(phrase):
    text = phrase.lower().strip().rstrip(".,?!")
    text = re.sub(r"^(?:send\s+)?(?:it\s+)?to\s+", "", text)
    for phrase, char in (("at the rate of", "@"), ("at the rate", "@"), ("at sign", "@"),
                         ("at", "@"), ("dot", "."), ("period", "."), ("underscore", "_"),
                         ("dash", "-"), ("hyphen", "-"), ("plus", "+")):
        text = re.sub(r"(?<!\w)" + phrase + r"(?!\w)", char, text)
    text = re.sub(r"\s+", "", text)
    local, sep, host = text.partition("@")
    if not sep or len(text) > 254 or len(local) > 64:
        return ""
    if not re.fullmatch(r"[a-z0-9_+-]+(?:\.[a-z0-9_+-]+)*", local):
        return ""
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
        return ""
    return text


def _key(text):
    text = re.sub(r"\bdot\b", ".", text, flags=re.I)
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if ch.isalnum())


def _safe_name(name):
    if not name or len(name) > 200 or name != name.strip() or name.startswith((".", "~", "-")):
        return False
    if _controls(name) or re.search(r'[<>:"/\\|?*]|\.\.|\.$', name):
        return False
    base = unicodedata.normalize("NFKC", name.split(".")[0]).rstrip().casefold()
    if re.fullmatch(r"con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9]", base):
        return False
    return not re.search(r"\.(exe|js|vbs|lnk|ps1|bat|cmd|scr|com|msi|dll|hta|url)\.", name, re.I)


def _local_stat(path):
    # Reject reparse points, offline files and recall-on-open/data-access placeholders.
    blocked = 0x400 | 0x1000 | 0x40000 | 0x400000
    if os.name == "nt":
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1 or attrs & blocked:
            raise ValueError("A path is unavailable, redirected or cloud-only.")
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & blocked:
        raise ValueError("Use an ordinary local file and folder.")
    return info


def _check_folder(folder):
    if str(folder).startswith(("\\\\", "//")) or ".." in folder.parts:
        raise ValueError("Choose a local Downloads folder.")
    for part in (*reversed(folder.parents), folder):
        if not stat.S_ISDIR(_local_stat(part).st_mode):
            raise ValueError("Downloads must be a local folder.")


def _stamp(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
        raise ValueError("Choose a regular local file of at most 15 MiB.")
    created = info.st_birthtime_ns if os.name == "nt" else info.st_ctime_ns
    return (info.st_dev, info.st_ino, info.st_mtime_ns, created, info.st_size)


class MailFlow:
    def __init__(self, downloads: Path):
        self.downloads = Path(downloads).absolute()
        self.active = False
        self.to = self.subject = self.body = self._waiting = ""
        self.attachments: list[Path] = []
        self._saved = {}
        self._choices = {}
        self._asked = False

    @property
    def ready(self):
        return bool(self.active and self.to and self.subject and self.body and
                    self._asked and not self._waiting and not self._choices)

    def summary(self):
        if not (self.active or self.to or self.subject or self.body):
            return ""
        names = ", ".join(p.name for p in self.attachments) or "(none)"
        return (f"To: {self.to or '(missing)'}\nSubject: {self.subject or '(missing)'}\n"
                f"Body: {self.body or '(missing)'}\nAttachments: {names}\nUnsent draft.")

    def _next(self):
        self._choices.clear()
        for field in ("to", "subject", "body"):
            if not getattr(self, field):
                self._waiting = field
                return _FIELDS[field]
        if not self._asked:
            self._waiting = "optional"
            return _FIELDS["optional"]
        self._waiting = ""
        return self.summary() + "\nReady for review. I can save a draft, but cannot send mail."

    def _set(self, field, value):
        value = value.strip()
        self._choices.clear()
        self._waiting = field
        if field == "file":
            return self._find(value)
        if field == "to":
            value = _address(value)
        if not value or len(value) > (240 if field == "subject" else 12000):
            return _FIELDS[field]
        setattr(self, field, value)
        result = self._next()
        if field == "to" and self._waiting:
            return f"To {value}. {result}"
        return result

    def _inspect(self, path):
        if (path.parent != self.downloads or not _safe_name(path.name)
                or path.suffix.lower()[1:] not in TYPES):
            raise ValueError("Unsupported attachment name or format.")
        return _stamp(_local_stat(path))

    def _find(self, query):
        self._waiting = "file"
        self._choices.clear()
        query = re.sub(r"\s*(?:in|from) (?:my |the )?downloads(?: folder)?[.!]?$", "", query, flags=re.I)
        query = re.sub(r"^(?:my|the|a) ", "", query.strip(), flags=re.I)
        if not query or query.lower() in {"yes", "file", "attachment"}:
            return _FIELDS["file"]
        if not _safe_name(query) or not _key(query):
            return "Use a filename only, with no paths or special characters."
        try:
            _check_folder(self.downloads)
            for path in self.downloads.iterdir():
                if _key(query) not in _key(path.name):
                    continue
                try:
                    stamp = self._inspect(path)
                except (OSError, ValueError):
                    continue
                if path not in self.attachments:
                    self._choices[path] = stamp
        except (OSError, ValueError):
            self._choices.clear()
            return "I cannot check the local Downloads folder. Choose another file or say skip."
        if not self._choices:
            return "No matching eligible file in Downloads. Try another name or say skip."
        choices = sorted(self._choices, key=lambda p: p.name.casefold())
        if len(choices) == 1:
            return f"Attach {choices[0].name}? Say yes or no."
        if len(choices) > 8:
            self._choices.clear()
            return "Too many matches. Say a more specific filename."
        return "Which file? Say its full name. " + ", ".join(p.name for p in choices)

    def _choose(self, text):
        if text.casefold() in _YES:
            if len(self._choices) != 1:
                return "Several files match. Say the full filename."
            path = next(iter(self._choices))
        else:
            matches = [p for p in self._choices if p.name.casefold() == text.casefold()]
            if not matches:
                matches = [p for p in self._choices if _key(p.name) == _key(text)]
            if len(matches) != 1:
                return self._find(text)
            path = matches[0]
        stamp = self._choices[path]
        self._choices.clear()
        try:
            _check_folder(self.downloads)
            if self._inspect(path) != stamp:
                raise ValueError
        except (OSError, ValueError):
            return "The file changed or is unavailable. Please choose it again."
        if stamp[-1] + sum(s[-1] for s in self._saved.values()) > LIMIT:
            return "Attachments exceed 15 MiB in total. Choose a smaller file or say skip."
        self._saved[path] = stamp
        self.attachments.append(path)
        self._asked = True
        return f"Selected {path.name}. " + self._next()

    def handle(self, text: str) -> str | None:
        if not isinstance(text, str) or _controls(text):
            return "Please use plain text without control characters." if self.active else None
        text = text.strip()
        command = text.lower().rstrip(".?!")
        if not self.active:
            start = _START.fullmatch(text)
            if not start:
                return None
            self.__init__(self.downloads)
            self.active = True
            return self._set("to", start[1] or "")
        if command in {"cancel", "cancel email", "discard", "discard draft", "stop"}:
            self.__init__(self.downloads)
            return "Draft cancelled. Nothing was sent."
        if (command == "review" and not self._waiting) or command in {"read it back", "read draft", "show draft", "review draft"}:
            return self.summary()
        if command in {"send", "send now", "send it", "send email", "send the email"}:
            return "I can save a draft only. Nothing was sent."
        if command in {"remove attachment", "remove attachments", "clear attachments", "remove the file"}:
            self._saved.clear()
            self.attachments.clear()
            self._asked = True
            return self._next()
        if self._waiting in {"optional", "file"}:
            if command in _NO:
                self._asked = True
                return self._next()
            if command in _YES:
                if self._choices:
                    return self._choose(command)
                self._waiting = "file"
                return _FIELDS["file"]
        field = _FIELD.fullmatch(text)
        if field:
            key = field[1].lower().split()[0]
            key = {"recipient": "to", "address": "to", "message": "body",
                   "attachment": "file"}.get(key, key)
            return self._set(key, field[2])
        attach = _ATTACH.fullmatch(text)
        if attach:
            return self._find(attach[1])
        if self._choices:
            return self._choose(text)
        if self._waiting in {"optional", "file"}:
            return self._find(text)
        if self._waiting:
            return self._set(self._waiting, text)
        return None

    def export(self, directory: Path) -> Path:
        """Write a unique local unsent draft after the caller obtains approval."""
        if not self.ready or any(_controls(x) for x in (self.to, self.subject, self.body)):
            raise ValueError("Complete and review the draft first.")
        if _address(self.to) != self.to or self.attachments != list(self._saved):
            raise ValueError("Draft fields changed. Review the draft again.")
        msg = EmailMessage(policy=SMTP)
        msg["X-Unsent"] = "1"
        msg["To"] = self.to
        msg["Subject"] = self.subject
        msg.set_content(self.body)
        if self._saved:
            _check_folder(self.downloads)
        for path, expected in self._saved.items():
            if self._inspect(path) != expected:
                raise ValueError("The attachment changed. Select it again.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags), "rb") as src:
                if _stamp(os.fstat(src.fileno())) != expected:
                    raise ValueError("Attachment identity changed.")
                data = src.read(expected[-1] + 1)
                if len(data) != expected[-1] or _stamp(os.fstat(src.fileno())) != expected:
                    raise ValueError("The attachment changed while reading.")
            kind, subtype = TYPES[path.suffix.lower()[1:]].split("/")
            msg.add_attachment(data, maintype=kind, subtype=subtype, filename=path.name)
        directory = Path(directory).absolute()
        directory.mkdir(parents=True, exist_ok=True)
        _check_folder(directory)
        payload = msg.as_bytes()
        fd, name = tempfile.mkstemp(prefix="Tara-draft-", suffix=".eml", dir=directory)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(payload)
        except OSError:
            Path(name).unlink(missing_ok=True)
            raise
        self.active = False
        return Path(name)
