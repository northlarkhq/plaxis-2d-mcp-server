"""One connection to one PLAXIS program (Input or Output), its operations and background jobs."""

import threading
import time
import uuid

from .errors import HelperError, from_plaxis

READ = "read"          # may run while a non-exclusive job runs
WRITE = "write"        # refused while any job runs
ALWAYS = "always"      # answers at any time, never touches PLAXIS

_NEEDS_NO_CONNECTION = frozenset(("hello", "connect", "disconnect", "status", "job_status", "cancel_job"))
_KEEP_JOBS = 25


# Input operations that work with phases; others need it only when given a phase
_PHASE_OPS = frozenset(("list_phases", "set_active", "copy_staging", "compare_phases", "check_model", "create_phase",
                        "delete_phase", "calculate", "open_results", "calculation_log", "factor_links",
                        "find_phases", "phase_settings"))


def _uses_phases(op, args):
    if op in _PHASE_OPS or any(args.get(k) for k in ("phase", "phases", "reference_phase")):
        return True
    changes = [c for c in (args.get("changes") or []) if isinstance(c, dict)]
    paths = [args.get("path")] + list(args.get("paths") or []) + [c.get("path") for c in changes]
    return any(c.get("phase") for c in changes) or \
        any(isinstance(p, str) and p.startswith(("Phase", "InitialPhase")) for p in paths)


def default_server_factory(host, port, password, request_timeout):
    """Open a connection with PLAXIS's own scripting package."""

    try:
        from plxscripting.easy import new_server
    except ImportError:
        raise HelperError("PLXSCRIPTING_MISSING", "This Python has no plxscripting package; it is not "
                                                  "PLAXIS's Python. Set the PLAXIS Python path in the settings.")
    server, g = new_server(host, port, password=password, timeout=10.0, request_timeout=request_timeout)
    from .enums import patch
    patch(server)  # enumeration tables per value, not per type name (Deformations vs flow BoundaryXMin)
    return server, g


class Job(object):
    """A long task (calculate, save, mesh, open, batch export) running on its own thread."""

    def __init__(self, kind, args, exclusive):
        self.id = "job_" + uuid.uuid4().hex[:10]
        self.kind = kind
        self.args = args
        self.exclusive = exclusive
        self.state = "queued"
        self.created = time.time()
        self.finished = None
        self.current = {}
        self.progress = []
        self.result = None
        self.error = None
        self.cancel_requested = False

    def check_cancel(self):
        if self.cancel_requested:
            raise JobCancelled()

    def view(self, with_result=True):
        out = {"job_id": self.id, "kind": self.kind, "state": self.state, "args": self.args,
               "elapsed_seconds": round((self.finished or time.time()) - self.created, 1)}
        if self.finished:
            out["finished_at"] = self.finished  # epoch seconds: when it really ended, however late it is read
        if self.current:
            out["current"] = self.current
        if self.progress and not (with_result and self.result is not None):
            out["progress"] = list(self.progress)  # a finished job's result already holds it
        if self.cancel_requested:
            out["cancel_requested"] = True
        if self.error is not None:
            out["error"] = self.error
        if with_result and self.result is not None:
            out["result"] = self.result
        return out


class JobCancelled(Exception):
    pass


class Session(object):
    """The helper's state for one PLAXIS program."""

    def __init__(self, program, server_factory=None):
        if program not in ("input", "output"):
            raise ValueError("program must be 'input' or 'output'")
        self.program = program
        self._factory = server_factory or default_server_factory
        self.server = None
        self.g = None
        self.settings = None
        self.connected_at = None
        self.program_name = None
        self.jobs = {}
        self.active_job = None
        self.refresh_pending = False  # a job opened or saved-as the project on its own connection
        self._lock = threading.Lock()
        self._ops = {}
        self.state = {}  # per-session memory for operations (e.g. plots made by this server)

    # -- operations -------------------------------------------------------------------------

    def register(self, name, func, kind=READ):
        self._ops[name] = (func, kind)

    def operations(self):
        return sorted(self._ops)

    def handle(self, op, args):
        if op not in self._ops:
            raise HelperError("UNKNOWN_OPERATION", "%s has no operation %r." % (self.program, op))
        func, kind = self._ops[op]
        if op not in _NEEDS_NO_CONNECTION:
            self._guard_busy(op, kind)
            self.require_connection()
            self._refresh_if_pending()
            self._reset_caches()
            self._ping()
            if self.program == "input" and _uses_phases(op, args or {}):
                self._show_phases()
        try:
            return func(self, args or {})
        except HelperError:
            raise
        except Exception as exc:
            if "no active project" in str(exc).lower():
                raise HelperError("NO_PROJECT", "PLAXIS %s has no project open. %s" % (
                    self.program.title(),
                    "Open the results with open_results (from Input) or open_project(target=\"output\")."
                    if self.program == "output" else "Open one with open_project."))
            raise

    def _show_phases(self):
        """PLAXIS Input lists phases (and staged objects such as water conditions) only in staged construction
        and flow conditions; in soil, structures or mesh mode g.Phases is missing. Switch when it is."""

        g = self.g
        try:
            g.Phases
            return
        except Exception:
            pass
        try:
            g.gotostages()
            g.Phases
        except Exception:
            raise HelperError("NO_PHASES_YET", "PLAXIS Input shows phases only in staged construction, which it opens "
                                               "once the mesh is generated: build the model and run generate_mesh "
                                               "first.")

    def _guard_busy(self, op, kind):
        job = self.active_job
        if job is None or kind == ALWAYS:
            return
        if job.exclusive or kind == WRITE:
            raise HelperError(
                "BUSY", "PLAXIS %s is busy with job %s (%s, %s for %.0f s). Check it with job_status; nothing "
                        "was changed by this call." % (self.program.title(), job.id, job.kind, job.state,
                                                       time.time() - job.created),
                details={"job_id": job.id, "kind": job.kind}, retryable=True)

    # -- connection -------------------------------------------------------------------------

    def connect(self, settings):
        """settings: host, port, password, request_timeout."""

        job = self.active_job
        if job is not None:
            raise HelperError("BUSY", "PLAXIS %s is running job %s (%s); reconnecting now could disturb it. Wait "
                                      "for it with job_status." % (self.program.title(), job.id, job.kind),
                              details={"job_id": job.id}, retryable=True)
        self.disconnect()
        try:
            server, g = self._factory(settings["host"], settings["port"], settings.get("password") or "",
                                      settings.get("request_timeout"))
        except HelperError:
            raise
        except Exception as exc:
            raise from_plaxis(exc, "Could not connect to PLAXIS %s on port %s." % (self.program.title(),
                                                                                   settings["port"]),
                              code="CONNECTION_FAILED")
        if getattr(server, "active", True) is False:
            raise HelperError("SERVER_INACTIVE", "Nothing answers as a PLAXIS scripting server on port %s."
                              % settings["port"])
        full_name = _plain_text(getattr(server, "server_full_name", None))
        expected = "Input" if self.program == "input" else "Output"
        if full_name and expected not in full_name:
            raise HelperError(
                "WRONG_PROGRAM", "Port %s answers as %r, not PLAXIS %s: check the ports in the settings."
                                 % (settings["port"], full_name, expected))
        if not self._authenticated(g):
            raise HelperError("AUTHENTICATION_FAILED", "PLAXIS %s refused the password for port %s: check the "
                                                       "password in the settings (it is the one shown in PLAXIS "
                                                       "under Expert > Configure remote scripting server)."
                              % (expected, settings["port"]))
        self.server, self.g, self.settings = server, g, dict(settings)
        self.connected_at = time.time()
        self.program_name = full_name
        return {"connected": True, "program": full_name}

    @staticmethod
    def _authenticated(g):
        """Connecting succeeds with any password; only a model request is checked by PLAXIS.

        A wrong password is answered with "failed to decrypt the request", an empty one with "missing Code
        key needed for decryption": both name decryption. Any other failure (the member simply not existing
        in this program or project) still means the password was accepted."""

        for name in ("Project", "Phases"):
            try:
                getattr(g, name)
                return True
            except Exception as exc:
                if "decrypt" in str(exc).lower():
                    return False
        return True

    def disconnect(self):
        server = self.server
        self.server = self.g = None
        self.connected_at = None
        if server is not None:
            _close_quietly(server)
        return {"connected": False}

    def require_connection(self):
        if self.server is None or self.g is None:
            raise HelperError("NOT_CONNECTED", "Not connected to PLAXIS %s; call connect." % self.program.title(),
                              retryable=True)

    def _refresh_if_pending(self):
        """Reconnect once after a job opened a project or saved it under a new name on its own connection. This
        connection's proxies still belong to the old project; PLAXIS objects keep their GUIDs across copies of a
        model, so a cached proxy can answer for the new project with stale content (seen in 2025.1: design
        approach factor tables read as empty; after a save-as, "GUID does not refer to object in registry")."""

        if not self.refresh_pending or self.active_job is not None or not self.settings:
            return
        self.refresh_pending = False
        try:
            self.connect(self.settings)
        except HelperError:
            raise
        except Exception as exc:
            raise from_plaxis(exc, "Could not reconnect to PLAXIS %s after the project changed."
                              % self.program.title(), code="CONNECTION_FAILED")

    def _reset_caches(self):
        reset = getattr(self.server, "reset_caches", None)
        if callable(reset):
            try:
                reset()
            except Exception:
                pass

    def _ping(self):
        """One cheap request: a stopped or restarted scripting server otherwise answers with empty objects."""

        try:
            alive = getattr(self.server, "active", True)
        except Exception:
            alive = False
        if alive is False:
            self.disconnect()
            raise HelperError("NOT_CONNECTED", "PLAXIS %s's scripting server stopped answering (closed, restarted "
                                               "or its server switched off). Connect again." % self.program.title(),
                              retryable=True)

    def open_connection(self, request_timeout=None):
        """A second, private connection for a background job (no request time limit)."""

        if not self.settings:
            raise HelperError("NOT_CONNECTED", "Connect first.")
        try:
            return self._factory(self.settings["host"], self.settings["port"], self.settings.get("password") or "",
                                 request_timeout)
        except Exception:
            return None

    def status(self):
        out = {"program": self.program, "connected": self.server is not None, "program_name": self.program_name}
        if self.connected_at:
            out["connected_for_seconds"] = round(time.time() - self.connected_at)
        if self.active_job is not None:
            out["job"] = {"job_id": self.active_job.id, "kind": self.active_job.kind, "state": self.active_job.state}
        return out

    # -- background jobs ----------------------------------------------------------------------

    def start_job(self, kind, args, runner, exclusive=True, request_timeout=None):
        """Run runner(server, g, job) on a thread with its own connection; returns the job's view at once.
        request_timeout limits each PLAXIS request of the job (None: no limit, e.g. a calculation)."""

        self.require_connection()
        with self._lock:
            if self.active_job is not None:
                self._guard_busy(kind, WRITE)
            job = Job(kind, args, exclusive)
            job.request_timeout = request_timeout
            self.jobs[job.id] = job
            for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-_KEEP_JOBS]:
                if old is not job and old.state not in ("queued", "running"):
                    self.jobs.pop(old.id, None)
            self.active_job = job
        thread = threading.Thread(target=self._run_job, args=(job, runner), name="plaxis-job-" + kind)
        thread.daemon = True
        thread.start()
        return job.view(with_result=False)

    def _run_job(self, job, runner):
        own = self.open_connection(request_timeout=getattr(job, "request_timeout", None))
        try:
            job.state = "running"
            server, g = own if own else (self.server, self.g)
            job.result = runner(server, g, job)
            job.state = "done"
        except JobCancelled:
            job.state = "cancelled"
        except HelperError as exc:
            job.state = "failed"
            job.error = exc.as_dict()
        except Exception as exc:
            job.state = "failed"
            job.error = from_plaxis(exc, "The %s job failed." % job.kind).as_dict()
        finally:
            job.finished = time.time()
            job.current = {}
            if own:
                _close_quietly(own[0])
            with self._lock:
                if self.active_job is job:
                    self.active_job = None

    def job_status(self, job_id=None):
        if job_id:
            job = self.jobs.get(job_id)
            if job is None:
                raise HelperError("NOT_FOUND", "No job %r here (the last %d are kept; they are lost when the server "
                                               "restarts)." % (job_id, _KEEP_JOBS))
            return job.view()
        jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        return {"active": self.active_job.id if self.active_job else None,
                "jobs": [j.view(with_result=False) for j in jobs]}

    def cancel_job(self, job_id):
        job = self.jobs.get(job_id)
        if job is None:
            raise HelperError("NOT_FOUND", "No job %r here." % job_id)
        if job.state in ("queued", "running"):
            job.cancel_requested = True
        return job.view(with_result=False)


def _plain_text(value):
    value = getattr(value, "value", value)
    return value if isinstance(value, str) else None


def _close_quietly(server):
    """Release the HTTP session. Never call server.close(): in plxscripting that closes the PROJECT."""

    for name in ("_requests_session", "_session", "session", "_http_session"):
        try:
            candidate = getattr(server, name)
        except Exception:
            continue
        closer = getattr(candidate, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
