"""One user-initiated, private Freefall session. No global desktop or drive mode."""
from __future__ import annotations

import contextlib
import ctypes
from ctypes import wintypes as wt
import inspect
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import unicodedata

from native_brain import NativeBrain
import local_model

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / "freefall/.build-tara/debug/freefall-windows.exe"
BROWSERS = {"chrome", "msedge", "brave", "firefox", "opera", "vivaldi"}
APPS = BROWSERS | {"notepad", "mspaint", "calculatorapp", "calc", "explorer", "systemsettings"}
BLOCKED = re.compile(
    r"\b(?:e-?mails?|g-?mail|mail|outlook|inbox|whats\s?app|message[sd]?|send(?:ing)?|"
    r"post|publish|submit|upload|share|invite|download|attach(?:ment)?|delete|remove|erase|"
    r"overwrite|replace|purchase|buy|pay(?:ment)?|checkout|transfer|bank|credit card|"
    r"log\s?(?:in|out)|sign\s?(?:in|out|up)|passwords?|passcode|otp|pin|credentials?|"
    r"verification code|secret|tokens?|api key|install|uninstall|terminal|powershell|cmd|"
    r"execute|script|shutdown|restart|run command)\b|@|://", re.I)
SINGLE = threading.Lock()


class Refusal(Exception):
    """Only fixed, user-facing text may be emitted from this exception."""


def _plain(value, limit):
    return (isinstance(value, str) and len(value) <= limit and
            not any(unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value))


def _target(anchor):
    # Only window identity metadata. Capture is gated separately in the native client.
    if not isinstance(anchor, (tuple, list)) or len(anchor) != 2 or not all(
            type(v) is int and v > 0 for v in anchor):
        raise Refusal("Select the intended app window first.")
    hwnd, pid = anchor
    if pid == os.getpid() or pid > 0xffffffff or hwnd >= 1 << (8 * ctypes.sizeof(wt.HWND)):
        raise Refusal("Choose a separate app window.")
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [wt.HWND]
    assigned = wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(assigned))
    if assigned.value != pid or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
        raise Refusal("The selected window changed or is minimized. Select it again.")
    k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
    k.CloseHandle.argtypes = [wt.HANDLE]
    proc = k.OpenProcess(0x1000, False, pid)
    if not proc:
        raise Refusal("Windows could not verify this app. Select a normal desktop window.")
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wt.DWORD(len(buf))
        times = [wt.FILETIME() for _ in range(4)]
        if not k.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)) or not k.GetProcessTimes(
                proc, *(ctypes.byref(t) for t in times)):
            raise Refusal("The selected app is unavailable.")
        name = Path(buf.value).stem.casefold()
        if name not in APPS:
            raise Refusal("Choose a supported browser, Notepad, Paint, Calculator, Settings or File Explorer.")
        return name, pid, (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k.CloseHandle(proc)


def _action(event, app, goal):
    fields = ("op", "target_name", "target_role", "key", "text")
    if not all(_plain(event.get(k), 180) for k in fields):
        raise Refusal("The proposed step was incomplete or unclear.")
    op, name, role, key, text = [event[k] for k in fields]
    if BLOCKED.search(name) or BLOCKED.search(text):
        raise Refusal("Sensitive and external actions are unavailable in screen mode.")
    if op == "scroll" and not any((key, text, role, name)):
        return f"Allow one scroll in {app}?"
    if (op == "press" and app in BROWSERS and not any((name, role, text)) and
            key in {"ctrl+tab", "ctrl+shift+tab", "ctrl+pgup", "ctrl+pgdn"}):
        return f"Allow one tab switch in {app} using {key}?"
    if op == "click" and not key and not text and name.strip():
        if role == "tab" or (role in {"button", "menuitem"} and name.casefold() in
                            {"settings", "file", "home", "help", "view"} and app not in BROWSERS):
            return f"Allow one selection in {app}?\n{role.title()}  “{name}”"
    if (op == "type" and app == "notepad" and text.strip() and not key and
            role in {"", "field", "document"} and re.search(r"\b(type|write|enter|insert)\b", goal, re.I)
            and re.search(r'''(?i:\b(?:type|write|enter|insert)\s+(?:the\s+(?:text|words|phrase)\s+)?)(?:["“'])?'''
                          + re.escape(text) +
                          r'''(?:["”'])?(?i:\s+(?:in|into)\s+notepad)?[.!]?\Z''', goal)):
        return f"Allow this exact text once in Notepad? Selected text could be replaced.\n“{text}”"
    raise Refusal("This action is outside the supported navigation and Notepad controls.")


def _approval(confirm, label, wait_ms, stop, proc):
    if not callable(confirm) or type(wait_ms) is not int or not 500 < wait_ms <= 60000:
        raise Refusal("A timely, explicit approval is required.")
    seconds = min(45, (wait_ms - 450) / 1000)
    end = time.monotonic() + seconds
    answer = queue.Queue(maxsize=1)

    def ask():
        try:
            try:
                inspect.signature(confirm).bind(label, timeout=seconds)
            except (ValueError, TypeError):
                choice = confirm(label)
            else:
                choice = confirm(label, timeout=seconds)
            answer.put(choice is True)
        except Exception:
            answer.put(False)

    threading.Thread(target=ask, daemon=True).start()
    while not stop.is_set() and time.monotonic() < end and proc.poll() is None:
        try:
            return answer.get(timeout=.08) and not stop.is_set() and time.monotonic() < end
        except queue.Empty:
            pass
    return False


def _write(proc, data):
    proc.stdin.write(json.dumps(data, separators=(",", ":")).encode("ascii") + b"\n")
    proc.stdin.flush()


def _finish(proc):
    if proc.poll() is None:
        with contextlib.suppress(OSError, ValueError):
            _write(proc, {"stop": True})
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)
    proc.stdin.close()
    proc.stdout.close()


def _events(proc, stop):
    lines = queue.Queue(maxsize=512)

    def read():
        try:
            while True:
                line = proc.stdout.readline(16385)
                if not line.endswith(b"\n") or len(line) > 16384:
                    break
                lines.put_nowait(line)
        except (ValueError, OSError, queue.Full):
            pass
        finally:
            with contextlib.suppress(queue.Full):
                lines.put_nowait(None)

    threading.Thread(target=read, daemon=True).start()
    end = time.monotonic() + 186
    while time.monotonic() < end:
        if stop.is_set():
            raise Refusal("Screen task stopped.")
        try:
            raw = lines.get(timeout=.1)
        except queue.Empty:
            continue
        if not raw:
            raise Refusal("The private Windows client closed before finishing.")
        event = json.loads(raw)
        if not isinstance(event, dict) or not isinstance(event.get("message"), str):
            raise Refusal("The private client returned an invalid response.")
        yield event
    raise Refusal("The screen task timed out. Check the app before trying again.")


def _session(proc, goal, identity, anchor, mode, stop, emit, confirm, fake):
    app, pid, _ = identity
    captured = False
    used = set()
    reply = ""
    for event in _events(proc, stop):
        key = event.get("event")
        if key == "confirm":
            kind, challenge = event.get("kind"), event.get("id")
            if (not isinstance(challenge, str) or not re.fullmatch("[0-9a-f]{16}", challenge)
                    or challenge in used or len(used) >= 16):
                raise Refusal("The approval expired or was repeated.")
            used.add(challenge)
            if kind == "capture" and not captured:
                if fake:
                    prompt = "Allow a simulated test with synthetic data only? No desktop access."
                else:
                    prompt = (f"Allow local analysis of the visible windows and controls of {app} "
                              f"(process {pid}) for this task? This can include sensitive content. "
                              "Close any private windows in that app before continuing. "
                              + ("Guidance only." if mode == "guide" else "Each action needs another approval."))
            elif kind == "action" and captured and mode == "act" and not fake:
                prompt = _action(event, app, goal)
            else:
                raise Refusal("Tara stopped a restricted or unexpected step. Check the target app.")
            approved = _approval(confirm, prompt, event.get("timeout_ms"), stop, proc)
            if not fake and approved and _target(anchor) != identity:
                raise Refusal("The target changed. Please select it again.")
            if stop.is_set():
                raise Refusal("Screen task stopped.")
            _write(proc, {"id": challenge, "approved": approved})
            if not approved:
                raise Refusal("Approval was declined or expired. No further steps will run.")
            captured = True
        elif key == "error":
            # The upstream planner may add a drawing after a useful answer.
            # Do not claim that a missing overlay was rendered or ignore input failures.
            if mode == "guide" and reply and re.fullmatch(
                    r"Step refused: bad_command: unknown verb (circle|highlight|arrow|box|note|point|rect|draw)",
                    event["message"]):
                return reply + " (Text guidance only. The requested drawing is unavailable. Please verify the suggestion.)"
            raise Refusal("The private client could not complete this step. Check the app and try a narrower request.")
        elif key == "stopped":
            raise Refusal("Screen task stopped.")
        elif not captured:
            raise Refusal("The client did not request screen access.")
        elif key == "progress":
            note = event["message"]
            if note.startswith("Reading "):
                emit("status", "Reading the approved app locally." if not fake else "Reading the simulated screen.")
            elif note.startswith("Step acknowledged"):
                emit("status", "The app acknowledged a step.")
        elif key == "reply":
            reply = " ".join(event["message"].split())[:1200]
        elif key == "done":
            if proc.wait(timeout=5) or stop.is_set():
                raise Refusal("The screen task ended without a verified result.")
            if fake:
                return "Synthetic client test completed. No live input or capture. " + reply
            if mode == "guide" and not reply:
                raise Refusal("The guide returned no explanation. Try asking about one visible control.")
            if mode == "guide":
                return reply + " (Local guidance. Please verify before acting.)"
            return reply or "The local planner finished. Check the selected app to verify the result."
        else:
            raise Refusal("The private client returned an unexpected event.")
    raise Refusal("The private client did not finish.")


def _execute(goal, anchor, mode, stop, emit, confirm, fake):
    if mode not in ("guide", "act") or type(fake) is not bool:
        raise Refusal("Select guide or act mode.")
    if not _plain(goal, 750) or not goal.strip() or BLOCKED.search(goal):
        raise Refusal("Use screen mode for guidance or simple local navigation. Mail, credentials and external actions are excluded.")
    if not callable(confirm):
        raise Refusal("An approval dialog is required for this task.")
    if stop.is_set():
        raise Refusal("Screen task stopped.")
    identity = ("Fixture", 4242, 1) if fake else _target(anchor)
    app, pid, _ = identity
    if not CLIENT.is_file():
        raise Refusal("Tara's private Windows client is missing. Build the Tara client first.")
    with contextlib.ExitStack() as stack:
        vision = None
        if not fake:
            emit("status", "Preparing the local vision model.")
            if not hasattr(local_model, "Vision"):
                raise Refusal("The local vision model is not installed yet.")
            vision = local_model.Vision(image_tokens=256)
            stack.callback(vision.close)
            vision.start(stop=stop)
        if stop.is_set():
            raise Refusal("Screen task stopped.")
        brain = NativeBrain(ROOT, authenticate=True)
        stack.callback(brain.close)
        emit("status", "Starting the private local planner.")
        url = brain.start(True) if fake else brain.start(False, vision.endpoint, vision.secret, vision.model_alias)
        if not re.fullmatch(r"ws://127\.0\.0\.1:[1-9][0-9]{0,4}/v1/session", url) or not brain.session_token:
            raise Refusal("Could not authenticate the private local planner.")
        if stop.is_set():
            raise Refusal("Screen task stopped.")
        native_mode = "guide" if mode == "guide" else ("dry-run" if fake else "background")
        cmd = [str(CLIENT), "--tara-stdio", "--target-pid", str(pid), "--private", app,
               "--mode", native_mode, "--brain", url, "--seconds", "180", "--text", goal]
        if fake:
            cmd.append("--fake")
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}}
        env.update(TARA_SESSION_TOKEN=brain.session_token, TEMP=str(ROOT/".tmp"), TMP=str(ROOT/".tmp"),
                   PATH=str(Path(env.get("SYSTEMROOT", r"C:\Windows")) / "System32"))
        proc = subprocess.Popen(cmd, cwd=CLIENT.parent, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        stack.callback(_finish, proc)
        return _session(proc, goal, identity, anchor, mode, stop, emit, confirm, fake)


def run(goal, anchor=None, mode="guide", stop=None, emit=None, confirm=None, fake=False):
    """Blocking worker. Emits exactly one terminal result or error. No implicit approvals."""
    if emit is None:
        emit = lambda kind, message: None
    if stop is None:
        stop = threading.Event()
    if not SINGLE.acquire(blocking=False):
        emit("error", "Another screen task is running. Stop it first.")
        return False
    try:
        result = _execute(goal, anchor, mode, stop, emit, confirm, fake)
    except Refusal as exc:
        emit("error", str(exc))
        return False
    except Exception:
        emit("error", "Screen task stopped." if stop.is_set() else
             "The offline screen helper could not start or finish. Check the local model and Windows client.")
        return False
    finally:
        SINGLE.release()
    emit("result", result)
    return True
