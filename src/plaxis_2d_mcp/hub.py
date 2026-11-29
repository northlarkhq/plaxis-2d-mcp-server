"""Both PLAXIS programs behind one object: helper processes, connecting, calling, waiting for jobs."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

import os
import shutil

from . import __version__, plaxis_python, windows
from .config import Settings
from .helper_client import HelperClient, HelperFailure
from .paths import Workspace

PROGRAMS = ("input", "output")
_OUTPUT_READS = frozenset(("project_info", "list_phases", "get_results", "list_steps", "list_structures",
                           "get_curve", "export_plot"))
_RECONNECT_CODES = frozenset(("NOT_CONNECTED", "HELPER_STOPPED"))
_JOB_STATES_DONE = frozenset(("done", "failed", "cancelled"))


def shows_view(title: str, expected: str) -> bool:
    """Whether Output's title shows the expected "<project> - Calculation results, <phase> [Phase_n]". PLAXIS
    cuts long titles short, so a title that is the start of the expected text counts."""

    if " - [" not in title:
        return False
    shown = title.split(" - [", 1)[1].rstrip("]").strip()
    return bool(shown) and (expected.startswith(shown) or shown.startswith(expected)) and         len(shown) >= min(len(expected), 20)


def _hide(path: Path) -> None:
    """Mark a folder hidden in Windows (a leading dot hides it only on macOS and Linux)."""

    if os.name != "nt":
        return
    try:
        import ctypes
        FILE_ATTRIBUTE_HIDDEN = 0x2
        attributes = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attributes != -1 and not attributes & FILE_ATTRIBUTE_HIDDEN:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), attributes | FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass  # cosmetic only


def output_view(title: str | None) -> dict:
    """What Output shows, from its window title: "... - [<project> - Calculation results, <phase> [Phase_n] ...".
    PLAXIS cuts long titles short, so parts may be missing."""

    import re
    if not title or " - [" not in title:
        return {}
    shown = title.split(" - [", 1)[1]
    out = {}
    project = re.match(r"(.+?) - Calculation results", shown)
    if project:
        out["project"] = project.group(1)
        phase = re.search(r"Calculation results, (.*?) \[(Phase_\d+|InitialPhase)\]", shown)
        if phase:
            out["phase_shown"] = phase.group(2)
            out["phase_identification"] = phase.group(1)
    return out


def targets(target: str) -> tuple[str, ...]:
    target = (target or "both").lower()
    if target == "both":
        return PROGRAMS
    if target in PROGRAMS:
        return (target,)
    raise HelperFailure("INVALID_ARGUMENT", f"target must be 'input', 'output' or 'both', not {target!r}.")


class Hub:
    def __init__(self, settings: Settings, client_factory: Callable[[str, str], Any] | None = None,
                 diagnose: Callable[[str, int], dict | None] | None = windows.diagnose,
                 output_title: Callable[[int], str | None] | None = windows.output_title):
        self.settings = settings
        self.workspace = Workspace(settings.workdir)
        self._client_factory = client_factory
        self._diagnose = diagnose
        self._output_title = output_title
        self._clients: dict[str, Any] = {}
        self._connected: dict[str, dict | None] = {p: None for p in PROGRAMS}
        self._python: tuple[Path, str] | None = None
        self._python_error: str | None = None
        self._lock = threading.Lock()
        self.output_loading_until = 0.0
        self.input_file: str | None = None  # the project open in Input, as last seen
        self.output_opened_at: float | None = None  # when results were last opened in Output through this server
        self._marked_jobs: set[str] = set()

    # -- helpers ------------------------------------------------------------------------------

    def _python_path(self) -> str:
        if self._python is None:
            try:
                self._python = plaxis_python.find(self.settings.plaxis_python)
                self._python_error = None
            except plaxis_python.PythonNotFound as exc:
                self._python_error = str(exc)
                raise HelperFailure("PLAXIS_PYTHON_NOT_FOUND", str(exc)) from None
        return str(self._python[0])

    def client(self, program: str):
        with self._lock:
            if program not in self._clients:
                if self._client_factory is not None:
                    self._clients[program] = self._client_factory(program, "")
                else:
                    self._clients[program] = HelperClient(program, self._python_path(),
                                                          helper_main=self.helper_main())
            return self._clients[program]

    def helper_main(self) -> Path:
        """Where PLAXIS's Python finds the helper. Inside Claude Desktop's extension folder (which on the
        Microsoft Store version of Claude is a virtual folder other programs may not see) it is copied first
        to <working folder>/.plaxis-2d-mcp/<version>/ when PLAXIS_2D_MCP_COPY_HELPER is set."""

        from .helper_client import HELPER_MAIN
        if os.environ.get("PLAXIS_2D_MCP_COPY_HELPER") not in ("1", "true", "yes"):
            return HELPER_MAIN
        package = HELPER_MAIN.parent.parent
        root = self.workspace.workdir / ".plaxis-2d-mcp"
        target = root / __version__ / "plaxis_2d_mcp"
        try:
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            _hide(root)
            shutil.copy2(package / "__init__.py", target / "__init__.py")
            shutil.copytree(package / "helper", target / "helper",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        except OSError:
            return HELPER_MAIN  # the copy is a precaution; fall back to the original place
        return target / "helper" / "main.py"

    # -- connection ---------------------------------------------------------------------------

    def connect_one(self, program: str) -> dict:
        ps = self.settings.program(program)
        if not ps.password:
            raise HelperFailure("PASSWORD_NOT_SET", f"No password is set for PLAXIS {program.title()} in the "
                                                    f"extension settings.")
        client = self.client(program)
        args = {"host": ps.host, "port": ps.port, "password": ps.password,
                "request_timeout": self.settings.request_timeout}
        try:
            result = client.request("connect", args, timeout=self.settings.request_timeout + 15)
        except HelperFailure as exc:
            self._connected[program] = None
            advice = self._diagnose(program, ps.port) if self._diagnose else None
            if advice and exc.code not in ("AUTHENTICATION_FAILED", "WRONG_PROGRAM", "PLAXIS_PYTHON_NOT_FOUND"):
                raise HelperFailure(advice["code"], advice["message"] + f" (Connecting said: {exc.message})",
                                    retryable=True) from None
            raise
        self._connected[program] = {"since": time.time(), "program": result.get("program")}
        if program == "input":
            self._remember_open_project()
        out = {"connected": True, "program": result.get("program"), "port": ps.port}
        if self._python:
            out["python"] = str(self._python[0])
        return out

    def _remember_open_project(self) -> None:
        try:
            info = self.client("input").request("project_info", {}, timeout=self.settings.request_timeout)
        except HelperFailure:
            return
        if info.get("file"):
            self.workspace.remember_project(info["file"])
            self.input_file = info["file"]

    def connect_output_after_view(self, attempts: int = 6, pause: float = 2.0,
                                  ready_seconds: float = 35.0, expect_view: str | None = None) -> dict:
        """Output may still be starting after Input's view: try to connect for a little while."""

        # Seen live (2024.2): Output takes a while to switch to the project Input hands it, and a connection
        # made before it has switched hangs afterwards. So: first wait until Output's window title names the
        # project and phase, then connect afresh, then check that a cheap request comes back.
        deadline = time.monotonic() + ready_seconds
        self.output_loading_until = time.monotonic() + 180.0
        port = self.settings.output.port
        title_seen = None
        if self._output_title and expect_view:
            while time.monotonic() < deadline:
                title_seen = self._output_title(port)
                if title_seen is None or shows_view(title_seen, expect_view):
                    break
                time.sleep(pause)
        last = None
        for _ in range(attempts):
            try:
                self._connected["output"] = None
                connected = self.connect_one("output")
                # list_phases, not project_info: while Output loads, light requests answer and heavier ones wait
                remaining = max(15.0, min(25.0, deadline - time.monotonic()))
                info = self.client("output").request("list_phases", {}, timeout=remaining)
                if info.get("count"):
                    connected.update(ready=True, phase_count=info["count"])
                    self.mark_output_opened()
                    self.output_loading_until = 0.0
                    return connected
            except HelperFailure as exc:
                last = exc
                if exc.code in ("AUTHENTICATION_FAILED", "PASSWORD_NOT_SET", "WRONG_PROGRAM"):
                    return {"connected": False, "error": exc.as_dict()}
            if time.monotonic() >= deadline:
                break
            time.sleep(pause)
        out = {"connected": self._connected["output"] is not None, "ready": False,
               "note": "PLAXIS Output is still opening the results (a large model can take a minute or two); "
                       "use the Output tools in a moment."}
        if last is not None and last.code not in ("TIMEOUT", "HELPER_STOPPED", "NOT_CONNECTED"):
            out["error"] = last.as_dict()  # a real problem, not just "still loading"
        return out

    def connect(self, target: str = "both") -> dict:
        out = {}
        for program in targets(target):
            try:
                out[program] = self.connect_one(program)
            except HelperFailure as exc:
                out[program] = {"connected": False, "error": exc.as_dict()}
        return out

    def disconnect(self, target: str = "both") -> dict:
        out = {}
        for program in targets(target):
            client = self._clients.get(program)
            self._connected[program] = None
            if client is None or not client.running:
                out[program] = {"connected": False}
                continue
            try:
                client.request("disconnect", {}, timeout=10)
                out[program] = {"connected": False}
            except HelperFailure as exc:
                out[program] = {"connected": False, "note": exc.message}
        return out

    def status(self) -> dict:
        out: dict[str, Any] = {"server": {"name": "plaxis-2d", "version": __version__},
                               "workdir": str(self.workspace.workdir),
                               "writable_folders": [str(p) for p in self.workspace.writable_roots]}
        if self._python is None and self._client_factory is None:
            try:
                self._python_path()
            except HelperFailure:
                pass
        if self._python:
            out["plaxis_python"] = {"path": str(self._python[0]), "version": self._python[1]}
        elif self._python_error:
            out["plaxis_python"] = {"error": self._python_error}
        for program in PROGRAMS:
            ps = self.settings.program(program)
            side: dict[str, Any] = {"settings": ps.public()}
            client = self._clients.get(program)
            if client is not None and client.running:
                try:
                    side.update(client.request("status", {}, timeout=5))
                except HelperFailure as exc:
                    side["error"] = exc.as_dict()
            else:
                side["connected"] = False
            if client is not None and getattr(client, "restarts", 0):
                side["helper_restarts"] = client.restarts
                side["last_failure"] = client.last_failure
            if not side.get("connected") and self._diagnose:
                advice = self._diagnose(program, ps.port)
                if advice:
                    side["advice"] = advice
            out[program] = side
        return out

    # -- calling ------------------------------------------------------------------------------

    def call(self, program: str, op: str, args: dict | None = None, timeout: float | None = None) -> Any:
        """One operation on one program; connects first when needed and once more if the connection was lost."""

        try:
            result = self._call(program, op, args, timeout or self.settings.request_timeout)
            if program == "input" and op == "project_info" and isinstance(result, dict) and result.get("file"):
                self.input_file = result["file"]
            if program == "output" and op in _OUTPUT_READS and isinstance(result, dict):
                notice = self.output_notice()
                if notice:
                    result["output_notice"] = notice
            return result
        except HelperFailure as exc:
            if exc.code == "TIMEOUT" and program == "output" and time.monotonic() < self.output_loading_until:
                raise HelperFailure("OUTPUT_LOADING", "PLAXIS Output is still opening the results sent from Input "
                                                      "(a large model can take a minute or two) and did not "
                                                      "answer. Wait a moment and try again.", retryable=True) from None
            raise

    def mark_output_opened(self) -> None:
        self.output_opened_at = time.time()

    def output_notice(self) -> str | None:
        """Why Output's results may not be those of the project in Input: another project shown, or the project
        saved in Input after Output opened it (after a recalculation Output keeps the old results until reopened)."""

        notes = []
        shown = output_view(self._output_title(self.settings.output.port)).get("project") if self._output_title else None
        if shown and self.input_file:
            stem = os.path.splitext(os.path.basename(self.input_file))[0]
            if shown != stem and not stem.startswith(shown) and not shown.startswith(stem):
                notes.append(f"PLAXIS Output shows '{shown}', but Input has '{stem}' open: these results are not "
                             f"those of the project in Input.")
        if self.input_file and self.output_opened_at:
            try:
                saved = os.path.getmtime(self.input_file)
            except OSError:
                saved = None
            if saved and saved > self.output_opened_at + 2:
                notes.append("The project was saved in Input after Output opened its results. If phases were "
                             "recalculated since, Output still shows the old results: open them again (open_results).")
        return " ".join(notes) or None

    def _call(self, program: str, op: str, args: dict | None, timeout: float) -> Any:
        client = self.client(program)
        if self._connected[program] is None or not client.running:
            self.connect_one(program)
        try:
            return client.request(op, args or {}, timeout=timeout)
        except HelperFailure as exc:
            if exc.code not in _RECONNECT_CODES:
                raise
        self.connect_one(program)
        return client.request(op, args or {}, timeout=timeout)

    def call_many(self, target: str, op: str, args: dict | None = None) -> dict:
        """The same operation on each targeted program: per-side results, one side failing does not fail the other."""

        out = {}
        for program in targets(target):
            try:
                out[program] = self.call(program, op, args)
            except HelperFailure as exc:
                out[program] = {"error": exc.as_dict()}
        return out

    def run_job(self, program: str, op: str, args: dict, wait_seconds: float) -> dict:
        """Start a background job and wait up to wait_seconds for it; returns its final or current view."""

        job = self.call(program, op, args)
        if not isinstance(job, dict) or "job_id" not in job:
            return job
        return self.wait_job(program, job["job_id"], wait_seconds)

    def wait_job(self, program: str, job_id: str, wait_seconds: float) -> dict:
        deadline = time.monotonic() + max(0.0, min(wait_seconds, 50.0))
        delay = 0.2
        while True:
            view = self.call(program, "job_status", {"job_id": job_id})
            if view.get("state") in _JOB_STATES_DONE or time.monotonic() >= deadline:
                break
            time.sleep(min(delay, max(0.05, deadline - time.monotonic())))
            delay = min(delay * 1.5, 2.0)
        view["target"] = program
        if view.get("kind") in ("open_results", "open_project") and view.get("state") == "done" and                 (program == "output" or view.get("kind") == "open_results") and job_id not in self._marked_jobs:
            # results were (re)opened in Output, also when the job was followed with job_status afterwards
            self._marked_jobs.add(job_id)
            self.mark_output_opened()
        if view.get("state") not in _JOB_STATES_DONE and view.get("elapsed_seconds", 0) > 20 and self._diagnose:
            for side in PROGRAMS:  # a long job may be waiting on a dialog in either program
                advice = self._diagnose(side, self.settings.program(side).port)
                if advice and advice.get("code", "").endswith("_DIALOG"):
                    view.setdefault("advice", []).append(advice)
        if view.get("state") not in _JOB_STATES_DONE:
            view["note"] = (f"Still running. Follow it with job_status(job_id='{job_id}'); other reads of PLAXIS "
                            f"{program.title()} may be refused as BUSY until it ends.")
        return view

    def list_jobs(self, target: str = "both") -> dict:
        out = {}
        for program in targets(target):
            client = self._clients.get(program)
            if client is None or not client.running:
                out[program] = {"jobs": [], "note": "not started yet"}
                continue
            try:
                out[program] = client.request("job_status", {}, timeout=10)
            except HelperFailure as exc:
                out[program] = {"error": exc.as_dict()}
        return out

    def find_job(self, job_id: str) -> str:
        for program in PROGRAMS:
            client = self._clients.get(program)
            if client is None or not client.running:
                continue
            try:
                client.request("job_status", {"job_id": job_id}, timeout=5)
                return program
            except HelperFailure:
                continue
        raise HelperFailure("NOT_FOUND", f"No job {job_id!r} on either program (jobs are lost when a helper "
                                         f"restarts).")

    def shutdown(self) -> None:
        for client in self._clients.values():
            try:
                client.stop()
            except Exception:
                pass
