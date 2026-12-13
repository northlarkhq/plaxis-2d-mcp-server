"""The helper process: runs in PLAXIS's own Python and talks to one PLAXIS program.

Started by the MCP server as ``python -I <this file> input|output``. Protocol: one JSON object per line.

    request   {"id": 7, "op": "list_phases", "args": {...}}
    reply     {"id": 7, "ok": true, "result": {...}}
              {"id": 7, "ok": false, "error": {"code": ..., "message": ..., "retryable": ...}}

The first line the helper writes is {"hello": {...}}. The password arrives only inside a "connect"
request on stdin; it is never on the command line or in the environment, and never logged.
"""

import json
import os
import sys
import traceback

if __package__ in (None, ""):
    # Run as a file: make the package importable and keep this folder off the path, so that its module
    # names (errors, session, values) cannot shadow anything plxscripting imports.
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]
    sys.path.insert(0, os.path.dirname(os.path.dirname(_here)))
    _extra = os.environ.get("PLAXIS_2D_MCP_TEST_PATH")  # tests only: a fake plxscripting package
    if _extra:
        sys.path.insert(0, _extra)

from plaxis_2d_mcp import __version__  # noqa: E402
from plaxis_2d_mcp.helper import errors, session as session_module  # noqa: E402
from plaxis_2d_mcp.helper import ops_calc, ops_check, ops_edit, ops_inspect, ops_plots, ops_project, ops_results, ops_tunnel  # noqa: E402,E501

OPERATION_MODULES = [ops_project, ops_inspect, ops_edit, ops_calc, ops_results, ops_plots, ops_check, ops_tunnel]


def build_session(program, server_factory=None):
    s = session_module.Session(program, server_factory=server_factory)
    always = session_module.ALWAYS
    s.register("connect", lambda s_, a: s_.connect(a), always)
    s.register("disconnect", lambda s_, a: s_.disconnect(), always)
    s.register("status", lambda s_, a: s_.status(), always)
    s.register("job_status", lambda s_, a: s_.job_status(a.get("job_id")), always)
    s.register("cancel_job", lambda s_, a: s_.cancel_job(a.get("job_id")), always)
    for module in OPERATION_MODULES:
        module.register(s)
    return s


def handle_line(s, line):
    """One request line -> one reply dict (never raises)."""

    request_id = None
    try:
        request = json.loads(line)
        request_id = request.get("id")
        result = s.handle(request["op"], request.get("args") or {})
        return {"id": request_id, "ok": True, "result": result}
    except errors.HelperError as exc:
        return {"id": request_id, "ok": False, "error": exc.as_dict()}
    except (ValueError, KeyError, TypeError) as exc:
        return {"id": request_id, "ok": False,
                "error": {"code": "BAD_REQUEST", "message": "Bad request: %s" % exc, "retryable": False}}
    except Exception as exc:
        sys.stderr.write(traceback.format_exc())
        return {"id": request_id, "ok": False, "error": errors.from_plaxis(exc, "Unexpected failure.",
                                                                          code="INTERNAL").as_dict()}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    program = argv[0] if argv else ""
    if program not in ("input", "output"):
        sys.stderr.write("usage: main.py input|output\n")
        return 2
    protocol_out = sys.stdout
    sys.stdout = sys.stderr  # anything PLAXIS's package prints must not corrupt the protocol
    s = build_session(program)

    def send(message):
        protocol_out.write(json.dumps(message, separators=(",", ":")) + "\n")
        protocol_out.flush()

    try:
        import plxscripting  # noqa: F401
        has_plx = True
    except ImportError:
        has_plx = False
    send({"hello": {"program": program, "version": __version__, "python": sys.version.split()[0],
                    "plxscripting": has_plx, "operations": s.operations()}})
    for line in sys.stdin:
        line = line.strip()
        if line:
            send(handle_line(s, line))
    return 0


if __name__ == "__main__":
    sys.exit(main())
