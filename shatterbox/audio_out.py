"""Audio output for Linux without extra Python dependencies.

Raw PCM is streamed into whichever player is installed (PipeWire, PulseAudio
or ALSA command-line tools). A writer thread feeds it in small chunks, so a
loop can be swapped for a freshly rendered one without a gap.

Set $SHATTERBOX_PLAYER to a shell command that reads s16le / 44100 Hz / stereo
from stdin to use something else (JACK, a file, a remote sink).
"""
from __future__ import annotations

import fcntl
import os
import shlex
import shutil
import subprocess
import threading
import time

import numpy as np

from .dsp import SR

BACKENDS = [
    ("pacat", ["pacat", "--playback", "--raw", "--format=s16le", f"--rate={SR}", "--channels=2",
               "--latency-msec=40", "--client-name=Shatterbox", "--stream-name=Shatterbox"]),
    # PipeWire 1.4+ wants --raw for headerless stdin; older releases treat "-" as raw and reject the flag.
    ("pw-cat", ["pw-cat", "--playback", "--raw", "--format", "s16", "--rate", str(SR), "--channels", "2",
                "--latency", "40ms", "-"]),
    ("pw-cat (legacy)", ["pw-cat", "--playback", "--format", "s16", "--rate", str(SR), "--channels", "2",
                         "--latency", "40ms", "-"]),
    ("aplay", ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(SR), "-c", "2", "--buffer-time=80000", "-"]),
    ("ffplay", ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-f", "s16le", "-ar", str(SR),
                "-ch_layout", "stereo", "-i", "-"]),
]
CHUNK = 1024           # frames per write
PIPE_BYTES = 8192      # small pipe = low latency
LATENCY = int(0.11 * SR)


def available_backends() -> list[tuple[str, list[str] | str]]:
    custom = os.environ.get("SHATTERBOX_PLAYER")
    out: list[tuple[str, list[str] | str]] = []
    if custom:
        out.append(("custom", custom))
    out += [(n, c) for n, c in BACKENDS if shutil.which(c[0])]
    return out


def to_pcm(audio: np.ndarray) -> np.ndarray:
    a = audio if audio.ndim == 2 else np.stack([audio, audio], axis=1)
    return np.ascontiguousarray((np.clip(a, -1.0, 1.0) * 32767.0).astype("<i2"))


class Player:
    """Gapless, hot-swappable PCM streamer."""

    def __init__(self):
        self._lock = threading.Lock()
        self._buf = np.zeros((0, 2), "<i2")
        self._pos = 0
        self._loop = True
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._skip: set[str] = set()   # backends that failed to start
        self.backend = ""
        self.error = ""

    # -- control -----------------------------------------------------------
    @property
    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def play(self, audio: np.ndarray, loop: bool = True, start: int = 0) -> bool:
        self.stop()
        pcm = to_pcm(audio)
        if len(pcm) == 0:
            return False
        with self._lock:
            self._buf, self._loop = pcm, loop
            self._pos = int(start) % len(pcm)
        if not self._spawn():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="shatterbox-audio", daemon=True)
        self._thread.start()
        return True

    def swap(self, audio: np.ndarray, offset: int | None = None) -> None:
        """Replace what is playing. Position is kept (wrapped) unless offset is given."""
        pcm = to_pcm(audio)
        if len(pcm) == 0:
            return
        with self._lock:
            self._buf = pcm
            self._pos = (self._pos if offset is None else int(offset)) % len(pcm)

    def stop(self) -> None:
        self._stop.set()
        proc, self._proc = self._proc, None
        if proc is not None:
            _kill(proc)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._thread = None
        if proc is not None:
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def position(self) -> int:
        """Estimated frame currently audible."""
        with self._lock:
            n = len(self._buf)
            if n == 0:
                return 0
            p = self._pos - LATENCY
            return p % n if self._loop else max(0, min(p, n - 1))

    def wait(self) -> None:
        t = self._thread
        while t is not None and t.is_alive():
            t.join(timeout=0.2)

    # -- internals ---------------------------------------------------------
    def _spawn(self) -> bool:
        self.error = ""
        for name, cmd in available_backends():
            if name in self._skip:
                continue
            try:
                proc = subprocess.Popen(cmd if isinstance(cmd, list) else ["sh", "-c", cmd], stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
            except OSError:
                self._skip.add(name)
                continue
            time.sleep(0.12)
            if proc.poll() is not None:      # died immediately: wrong flags or no server
                self._skip.add(name)
                continue
            try:
                fcntl.fcntl(proc.stdin.fileno(), 1031, PIPE_BYTES)   # F_SETPIPE_SZ
            except OSError:
                pass
            self._proc, self.backend = proc, name
            return True
        self.error = ("No audio player found. Install pipewire-pulse / pulseaudio-utils (pacat), "
                      "pipewire (pw-cat) or alsa-utils (aplay), or set $SHATTERBOX_PLAYER.")
        return False

    def _run(self) -> None:
        proc = self._proc
        started = time.time()
        try:
            while not self._stop.is_set() and proc is not None:
                with self._lock:
                    buf, pos, n = self._buf, self._pos, len(self._buf)
                    if pos >= n and not self._loop:
                        break
                    end = min(pos + CHUNK, n)
                    chunk = buf[pos:end]
                    if end >= n and self._loop:
                        rest = CHUNK - len(chunk)
                        chunk = np.concatenate([chunk, buf[:rest]]) if rest and n > rest else chunk
                        self._pos = rest if n > rest else 0
                    else:
                        self._pos = end
                    data = chunk.tobytes()
                try:
                    proc.stdin.write(data)
                    proc.stdin.flush()
                except (BrokenPipeError, OSError, ValueError):
                    if self._stop.is_set():
                        return
                    if time.time() - started < 2.5:
                        # the player gave up straight away (no server, wrong flags): try the next one
                        self._skip.add(self.backend)
                        _kill(proc)
                        if self._spawn():
                            proc, started = self._proc, time.time()
                            with self._lock:
                                self._pos = 0
                            continue
                    else:
                        self.error = f"audio player '{self.backend}' stopped unexpectedly"
                    return
            if not self._stop.is_set() and proc is not None:
                try:
                    proc.stdin.close()
                    proc.wait(timeout=30)
                except Exception:
                    pass
        finally:
            if proc is not None and proc.poll() is None and self._stop.is_set():
                _kill(proc)


def _kill(proc: subprocess.Popen) -> None:
    """Stop the player and anything it spawned (custom commands run under a shell)."""
    import signal as _signal

    try:
        os.killpg(proc.pid, _signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.stdin.close()
    except Exception:
        pass


def describe_backend() -> str:
    b = available_backends()
    return b[0][0] if b else "none"


def quote(cmd) -> str:
    return cmd if isinstance(cmd, str) else " ".join(shlex.quote(c) for c in cmd)
