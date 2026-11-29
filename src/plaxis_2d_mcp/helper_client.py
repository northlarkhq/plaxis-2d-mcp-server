"""The MCP server's side of one helper process (one per PLAXIS program)."""

from __future__ import annotations

import collections
import itertools
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

HELPER_MAIN = Path(__file__).resolve().parent / "helper" / "main.py"
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class HelperFailure(Exception):
    """An error reply from the helper, or the helper itself failing."""

    def __init__(self, code: str, message: str, details: Any = None, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.details, self.retryable = code, message, details, retryable

    def as_dict(self) -> dict:
        out = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.details is not None:
            out["details"] = self.details
        return out


class HelperClient:
    """Starts the helper on first use, sends one request at a time, restarts it after a time-out."""

    def __init__(self, program: str, python: str | Path, startup_timeout: float = 30.0,
                 extra_env: dict[str, str] | None = None, helper_main: Path | None = None):
        self.program = program
        self.helper_main = Path(helper_main or HELPER_MAIN)
        self.python = str(python)
        self.startup_timeout = startup_timeout
        self.extra_env = extra_env or {}
        self.hello: dict | None = None
        self.restarts = 0
        self.last_failure: str | None = None
        self._process: subprocess.Popen | None = None
        self._replies: queue.Queue = queue.Queue()
        self._stderr: collections.deque[str] = collections.deque(maxlen=60)
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    # -- process ------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> dict:
        if self.running and self.hello is not None:
            return self.hello
        self.stop()
        env = dict(os.environ)
        env.update(self.extra_env)
        for name in list(env):  # the helper gets its password over stdin only
            if name.upper().endswith("_PASSWORD"):
                env.pop(name)
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            process = subprocess.Popen([self.python, "-I", str(self.helper_main), self.program],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
                                       creationflags=_NO_WINDOW)
        except OSError as exc:
            raise HelperFailure("HELPER_START_FAILED", f"PLAXIS's Python ({self.python}) could not be started: "
                                                       f"{exc}.") from None
        self._process = process
        self._replies = queue.Queue()
        threading.Thread(target=self._read_stdout, args=(process, self._replies), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(process,), daemon=True).start()
        try:
            first = self._replies.get(timeout=self.startup_timeout)
        except queue.Empty:
            self.stop()
            raise HelperFailure("HELPER_START_FAILED", f"The {self.program} helper did not start within "
                                                       f"{self.startup_timeout:.0f} s.{self._stderr_tail()}") from None
        if not isinstance(first, dict) or "hello" not in first:
            self.stop()
            raise HelperFailure("HELPER_START_FAILED", f"The {self.program} helper did not start properly."
                                                       f"{self._stderr_tail()}")
        self.hello = first["hello"]
        return self.hello

    def stop(self) -> None:
        process, self._process, self.hello = self._process, None, None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
            process.wait(timeout=2)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=5)
            except Exception:
                pass

    def _read_stdout(self, process: subprocess.Popen, replies: queue.Queue) -> None:
        for line in process.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if not line:
                continue
            try:
                replies.put(json.loads(line))
            except ValueError:
                self._stderr.append("(unreadable line) " + line[:300])
        replies.put(None)  # the helper ended

    def _read_stderr(self, process: subprocess.Popen) -> None:
        for line in process.stderr:  # type: ignore[union-attr]
            self._stderr.append(line.rstrip())

    def _stderr_tail(self, lines: int = 8) -> str:
        tail = [line for line in list(self._stderr)[-lines:] if line]
        return (" Helper output: " + " | ".join(tail)) if tail else ""

    # -- requests -----------------------------------------------------------------------------

    def request(self, op: str, args: dict | None = None, timeout: float = 45.0) -> Any:
        if not self._lock.acquire(timeout=timeout):
            raise HelperFailure("BUSY", f"Another request to PLAXIS {self.program.title()} is still waiting for an "
                                        f"answer; try again shortly.", retryable=True)
        try:
            return self._request(op, args, timeout)
        finally:
            self._lock.release()

    def _request(self, op: str, args: dict | None, timeout: float) -> Any:
        self.start()
        request_id = next(self._ids)
        line = json.dumps({"id": request_id, "op": op, "args": args or {}}, separators=(",", ":"))
        try:
            self._process.stdin.write(line + "\n")  # type: ignore[union-attr]
            self._process.stdin.flush()  # type: ignore[union-attr]
        except (OSError, ValueError):
            self._died()
            raise HelperFailure("HELPER_STOPPED", f"The {self.program} helper stopped; it restarts on the "
                                                  f"next call.{self._stderr_tail()}", retryable=True) from None
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            try:
                reply = self._replies.get(timeout=max(remaining, 0.01))
            except queue.Empty:
                self._timed_out(op, timeout)
            if reply is None:
                self._died()
                raise HelperFailure("HELPER_STOPPED", f"The {self.program} helper stopped during {op}."
                                                      f"{self._stderr_tail()}", retryable=True)
            if reply.get("id") == request_id:
                break
        if reply.get("ok"):
            return reply.get("result")
        error = reply.get("error") or {}
        raise HelperFailure(error.get("code", "ERROR"), error.get("message", "Failed."), error.get("details"),
                            bool(error.get("retryable")))

    def _died(self) -> None:
        self.restarts += 1
        self.last_failure = time.strftime("%H:%M:%S") + " helper stopped"
        self.stop()

    def _timed_out(self, op: str, timeout: float) -> None:
        self.restarts += 1
        self.last_failure = time.strftime("%H:%M:%S") + f" {op} timed out"
        process = self._process
        self._process, self.hello = None, None
        if process is not None:
            try:
                process.kill()
            except Exception:
                pass
        raise HelperFailure(
            "TIMEOUT", f"PLAXIS {self.program.title()} did not answer {op} within {timeout:.0f} s. It may be busy, "
                       f"or a dialog may be open in PLAXIS waiting for a click. The connection was reset and "
                       f"the next call reconnects; a background job of this side can no longer be followed (PLAXIS "
                       f"itself carries on with it).",
            retryable=True)
