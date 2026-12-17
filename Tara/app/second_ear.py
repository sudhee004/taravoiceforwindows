"""Offline Whisper fallback for Tara. PCM and text travel through private pipes.

The GUI Python needs only the standard library. A persistent local model worker
uses the project's separate Freefall environment. A transcript is an untrusted
utterance, never evidence of user approval or permission to send anything.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[2]
_HEADER = struct.Struct(">II")
_SPEC = "whisper:small"
_MAX_SECONDS = 30
_TIMEOUT = 55


def _check(pcm, rate):
    if type(rate) is not int or not 8000 <= rate <= 96000:
        raise ValueError("Expected an audio rate from 8 to 96 kHz.")
    if not isinstance(pcm, (bytes, bytearray)) or len(pcm) % 2:
        raise ValueError("Expected mono, signed little-endian PCM16.")
    if len(pcm) > rate * 2 * _MAX_SECONDS:
        raise ValueError("Please speak for at most 30 seconds at a time.")


def _prepare(pcm, rate):
    """Reject flat audio and brief clicks, then raise quiet speech by at most 30 dB."""
    import numpy as np

    if len(pcm) < 2 * rate * .16:
        return b""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    x -= x.mean()  # DC bias can dominate a weak microphone.
    width = rate // 50
    frames = x[:len(x) // width * width].reshape(-1, width)
    energy = np.sqrt(np.mean(frames * frames, axis=1))
    floor, speech = np.percentile(energy, [10, 95])
    if speech < 6 or speech < 1.3 * floor or np.count_nonzero(energy >= max(5, speech * .12)) < 4:
        return b""
    # Preserve headroom on plosives. Do not compress normal-level recordings.
    peak = float(np.max(np.abs(x)))
    gain = min(32.0, 30000 / peak, 2400 / speech)
    if gain > 1:
        x *= gain
    return np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes()


def _load():
    from freefall.audio.local_speech import MODELS, Model, model_dir

    folder = model_dir(_SPEC)
    if folder.resolve() != (ROOT / "models" / "whisper-small-quantized").resolve():
        raise RuntimeError("Unexpected local speech model folder.")
    for name, (_, size, expected) in MODELS[_SPEC].files.items():
        path = folder / name
        if (path.is_symlink() or not path.is_file() or path.stat().st_size != size
                or path.resolve().parent != folder.resolve()):
            raise RuntimeError("The offline speech model is incomplete.")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError("The offline speech model failed verification.")
    model = Model(_SPEC)
    # Freefall's multilingual Whisper defaults to auto-detection. Pin English
    # for short commands so a few syllables cannot pick the wrong language.
    model.options = {"language": "en"}
    return model


def _decode(model, pcm, rate):
    if not pcm:
        return ""
    _check(pcm, rate)
    audio = _prepare(pcm, rate)
    if not audio:
        return ""
    result = " ".join(model.transcribe(audio, rate).split())
    if not result or len(result) > 1500 or result.startswith(("[", "(")):
        return ""
    if result.casefold().rstrip(".!?") in {"thank you for watching", "thanks for watching",
                                         "please subscribe", "music", "silence"}:
        return ""
    return result


def _worker():
    # This process only performs inference from the preinstalled model.
    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                     "socket.sendto", "socket.sendmsg", "subprocess.Popen"}:
            raise PermissionError("Speech recognition is offline.")
    sys.addaudithook(offline)
    model = _load()
    source = sys.stdin.buffer
    while header := source.read(_HEADER.size):
        size, rate = _HEADER.unpack(header)
        if size > 2 * 96000 * _MAX_SECONDS or size % 2:
            return
        pcm = source.read(size)
        if len(pcm) != size:
            return
        text = _decode(model, pcm, rate)
        del pcm
        sys.stdout.buffer.write(json.dumps(text, ensure_ascii=True).encode("ascii") + b"\n")
        sys.stdout.buffer.flush()
        del text


class Ear:
    """One local recognizer. Call warm/transcribe on a background thread."""

    def __init__(self):
        self._state = threading.Lock()
        self._io = threading.Lock()
        self._closed = threading.Event()
        self._proc = None

    def _launch(self):
        py = ROOT / ".venv" / "Scripts" / "python.exe"
        if not py.is_file():
            raise RuntimeError("The local speech runtime is missing.")
        tmp = ROOT / ".tmp"
        tmp.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "WINDIR", "SYSTEMROOT", "SYSTEMDRIVE", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"
        }}
        env.update(TEMP=str(tmp), TMP=str(tmp), USERPROFILE=str(tmp), HOME=str(tmp),
                   FREEFALL_MODELS_DIR=str(ROOT / "models"), HF_HUB_OFFLINE="1",
                   HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1",
                   PATH=os.pathsep.join((str(py.parent), os.path.join(env["SYSTEMROOT"], "System32"))))
        proc = subprocess.Popen(
            [str(py), "-I", "-B", "-u", str(Path(__file__).resolve()), "--whisper-worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=tmp, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        atexit.register(self.close)
        return proc

    @staticmethod
    def _end(proc):
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _discard(self, proc):
        with self._state:
            if self._proc is not proc:
                return
            self._proc = None
            atexit.unregister(self.close)
        self._end(proc)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._end(proc)
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def _request(self, pcm, rate):
        with self._io:
            if self._closed.is_set():
                return ""
            with self._state:
                if self._closed.is_set():
                    return ""
                if self._proc is None:
                    try:
                        self._proc = self._launch()
                    except OSError:
                        raise RuntimeError("The local speech worker could not start.") from None
                proc = self._proc
            deadline = threading.Timer(_TIMEOUT, self._end, args=(proc,))
            deadline.daemon = True
            deadline.start()
            try:
                proc.stdin.write(_HEADER.pack(len(pcm), rate))
                proc.stdin.write(pcm)
                proc.stdin.flush()
                line = proc.stdout.readline(20000)
                if not line.endswith(b"\n"):
                    raise ValueError
                reply = json.loads(line)
                if type(reply) is not str:
                    raise ValueError
                return "" if self._closed.is_set() else reply
            except (OSError, ValueError):
                self._discard(proc)
                if self._closed.is_set():
                    return ""
                raise RuntimeError("Offline speech failed. Check the local Whisper model and try again.") from None
            finally:
                deadline.cancel()

    def warm(self) -> None:
        """Optional preload. A zero-length request verifies startup without decoding."""
        self._request(b"", 16000)

    def transcribe(self, pcm: bytes, rate: int) -> str:
        """Return English text, or an empty string for silence or cancellation."""
        if self._closed.is_set():
            return ""
        _check(pcm, rate)
        if len(pcm) < 2 * rate * .16 or not any(pcm):
            return ""
        return self._request(pcm, rate)

    def close(self):
        """Cancel even if ONNX is busy. Create a new Ear to resume."""
        self._closed.set()
        with self._state:
            proc = self._proc
        if proc is not None:
            self._discard(proc)


if __name__ == "__main__" and sys.argv[1:] == ["--whisper-worker"]:
    _worker()
