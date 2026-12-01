"""Keeps the speech recognizer loaded while the player talks: the plugin's side of asr_worker.py.

Without it every live preview started the command-line recognizer, which loaded the
239 MB model again and recognized the whole recording from the start, and stopping
did it once more. The worker loads the model once per recording session and
recognizes each stretch of speech once. It starts with a recording, so the model
loads while the player is still talking, and ends IDLE_SECONDS after the last one,
since it holds a few hundred MB.

Every method returns None (or False) instead of raising when the worker cannot
help: no system Python, an engine without its C library, a model that would not
load, a crash or an answer that takes too long. The recorder then falls back to
the command-line recognizer, so voice input keeps working either way.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

WORKER = Path(__file__).with_name("asr_worker.py")
LIBRARY = "libsherpa-onnx-c-api.so"
# The worker runs on the system's own Python: Decky's is frozen into its binary.
SYSTEM_PATH = "/usr/bin:/bin"
IDLE_SECONDS = 60.0
# The first answer also waits for the model to load.
LOAD_TIMEOUT = 60.0
REPLY_TIMEOUT = 60.0


def log(message: str, *arguments) -> None:
    try:
        import decky
        decky.logger.warning("speech worker: " + message, *arguments)
    except Exception:  # noqa: BLE001 - logging must never break voice input
        pass


class Worker:
    """One worker process, shared by every recording; one request at a time."""

    def __init__(self, popen=subprocess.Popen, which=shutil.which, idle: float = IDLE_SECONDS,
                 load_timeout: float = LOAD_TIMEOUT, reply_timeout: float = REPLY_TIMEOUT):
        self._popen = popen
        self._which = which
        self._idle = idle
        self._load_timeout = load_timeout
        self._reply_timeout = reply_timeout
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._lines: queue.Queue[str | None] | None = None
        self._config: dict | None = None
        self._ready = False
        # The recording the worker is reading, until finish() or abandon().
        self._active = False
        # A config whose worker failed to start is not tried again until the plugin restarts.
        self._failed: dict | None = None
        self._timer: threading.Timer | None = None

    def begin(self, config: dict, wav: Path) -> bool:
        """Start reading a new recording at `wav`; False when the worker cannot help."""
        with self._lock:
            self._cancel_timer()
            self._active = False
            if config == self._failed or not self._spawn(config):
                return False
            self._active = self._send({"op": "begin", "wav": str(wav)})
            return self._active

    def preview(self) -> dict | None:
        """{"segments": [...], "partial": "..."} for what was said so far."""
        with self._lock:
            return self._ask("preview")

    def finish(self) -> dict | None:
        """{"segments": [...]} for the whole recording, once the recorder has stopped."""
        with self._lock:
            try:
                return self._ask("finish")
            finally:
                self._active = False
                self._start_timer()

    def abandon(self) -> None:
        """Forget the recording (cancelled, or recognized another way)."""
        with self._lock:
            if self._active:
                self._send({"op": "end"})
            self._active = False
            self._start_timer()

    def close(self) -> None:
        with self._lock:
            self._cancel_timer()
            self._stop()

    # Inside the lock ----------------------------------------------------------

    def _alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _spawn(self, config: dict) -> bool:
        if self._alive() and config == self._config:
            return True
        self._stop()
        python = self._which("python3", path=SYSTEM_PATH)
        # Checked on every recording: the library of an older install is added later.
        if not python or not os.path.isfile(os.path.join(config["lib_dir"], LIBRARY)):
            return False
        try:
            process = self._popen(
                [python, "-I", str(WORKER), json.dumps(config)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1, start_new_session=True,
                env={"PATH": SYSTEM_PATH, "HOME": os.environ.get("HOME", "/"), "LANG": "C.UTF-8"})
        except OSError as error:
            log("could not start: %s", error)
            self._failed = config
            return False
        lines: queue.Queue[str | None] = queue.Queue()

        def read(stream=process.stdout) -> None:
            try:
                for line in stream:
                    lines.put(line)
            except (OSError, ValueError):
                pass
            lines.put(None)

        threading.Thread(target=read, name="asr-worker-reader", daemon=True).start()
        self._process, self._lines, self._config, self._ready = process, lines, config, False
        return True

    def _send(self, request: dict) -> bool:
        try:
            self._process.stdin.write(json.dumps(request) + "\n")
            self._process.stdin.flush()
            return True
        except (AttributeError, OSError, ValueError) as error:
            log("could not send %s: %s", request.get("op"), error)
            self._stop()
            return False

    def _next(self, timeout: float) -> dict | None:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            line = None
        if line is None:
            return None
        try:
            message = json.loads(line)
        except ValueError:
            return {"error": f"unreadable answer {line[:200]!r}"}
        return message if isinstance(message, dict) else {"error": f"unexpected answer {line[:200]!r}"}

    def _ask(self, op: str) -> dict | None:
        if not self._active or not self._alive() or not self._send({"op": op}):
            self._active = False
            return None
        if not self._ready:
            ready = self._next(self._load_timeout)
            if not ready or not ready.get("ready"):
                log("did not start: %s", (ready or {}).get("error", "no answer"))
                self._failed = self._config
                self._stop()
                return None
            self._ready = True
        reply = self._next(self._reply_timeout)
        if not reply or "error" in reply:
            log("%s failed: %s", op, (reply or {}).get("error", "no answer in time"))
            self._stop()
            return None
        return reply

    def _stop(self) -> None:
        process, self._process, self._lines, self._config, self._ready, self._active = \
            self._process, None, None, None, False, False
        if process is None:
            return
        try:
            process.stdin.close()
        except (AttributeError, OSError, ValueError):
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def _start_timer(self) -> None:
        self._cancel_timer()
        if self._process is None:
            return
        self._timer = threading.Timer(self._idle, self.close)
        self._timer.daemon = True
        self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


WORKER_PROCESS = Worker()
