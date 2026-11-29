"""Project operations: information, open, new, save, close, recover."""

import os

from .errors import HelperError, from_plaxis
from .session import WRITE, READ
from . import values as v

_SAVE_FAILED_MARKERS = ("not all project files", "could not be saved")


def project_info(s, args):
    out = {"program": s.program_name}
    if s.program == "input":
        project = v.get(s.g, "Project")
        if project is not None:
            for key, member in (("file", "Filename"), ("title", "Title"), ("company", "Company"),
                                ("description", "Description")):
                value = v.plain(v.get(project, member))
                if value not in (None, ""):
                    out[key] = value
            units = {}
            for key, member in (("length", "UnitLength"), ("force", "UnitForce"), ("time", "UnitTime")):
                value = v.shown(project, member)
                if value is not None:
                    units[key] = value
            if units:
                out["units"] = units
        from .ops_calc import model_state
        out.update(model_state(s.g))
    try:
        out["phase_count"] = len(list(s.g.Phases))
    except Exception:
        out["phase_count"] = None
    return out


def open_project(s, args):
    path = args.get("path")
    if not path or not os.path.isfile(path):
        raise HelperError("NOT_FOUND", "No project file at %s." % path)

    def runner(server, g, job):
        job.current = {"opening": path}
        try:
            reply = server.open(path)
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS %s could not open %s." % (s.program.title(), os.path.basename(path)))
        s.state.clear()  # plots and other per-project memory belong to the previous project
        return {"opened": path, "reply": v.plain(reply)}

    return s.start_job("open_project", {"path": path}, runner, exclusive=True)


def new_project(s, args):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "New projects are made in PLAXIS Input.")
    try:
        reply = s.server.new()
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS Input could not start a new project.")
    s.state.clear()
    return {"new_project": True, "reply": v.plain(reply)}


def close_project(s, args):
    try:
        reply = s.server.close()  # plxscripting's server.close() closes the project, not the connection
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS %s could not close the project." % s.program.title())
    s.state.clear()
    return {"closed": True, "reply": v.plain(reply)}


def recover_project(s, args):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "Recover is a PLAXIS Input command.")
    try:
        reply = s.server.recover()
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS Input could not recover the project.")
    return {"recovered": True, "reply": v.plain(reply)}


def save_project(s, args):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "Projects are saved from PLAXIS Input.")
    path = args.get("path")
    current = v.plain(v.get(v.get(s.g, "Project"), "Filename"))
    target = path or current
    if not target:
        raise HelperError("INVALID_ARGUMENT", "This project has never been saved: give a path.")
    if current and (not os.path.isfile(current) or not os.path.isdir(current + "dat")):
        # PLAXIS copies the project's data folder when saving; with it gone it stops on a blocking dialog
        # ("Not all project files could be saved") and the project may be left half written
        raise HelperError("PROJECT_FILES_MISSING", "The project open in PLAXIS Input (%s) no longer has its files on "
                                                   "disk (the .p2dx or its .p2dxdat folder was deleted), so PLAXIS "
                                                   "cannot save it, nor a copy of it. Open an existing project "
                                                   "(open_project) instead." % current)

    def runner(server, g, job):
        job.current = {"saving": target}
        before = os.path.getmtime(target) if os.path.isfile(target) else None
        try:
            reply = g.save(path) if path else g.save()
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS Input could not save the project.")
        text = str(v.plain(reply)).lower()
        if any(marker in text for marker in _SAVE_FAILED_MARKERS):
            raise HelperError("SAVE_INCOMPLETE", "PLAXIS did not save every project file (%s). PLAXIS Output may "
                                                 "hold the result files open: close the project in Output and "
                                                 "save again." % v.plain(reply))
        if not os.path.isfile(target):
            raise HelperError("SAVE_INCOMPLETE", "PLAXIS reported a save, but %s does not exist." % target)
        out = {"saved": target, "size_bytes": os.path.getsize(target)}
        if before is not None and os.path.getmtime(target) <= before:
            out["note"] = "The file's time stamp did not change: nothing had changed, or check the file."
        return out

    return s.start_job("save_project", {"path": target}, runner, exclusive=True)


def register(s):
    s.register("project_info", project_info, READ)
    s.register("open_project", open_project, WRITE)
    s.register("new_project", new_project, WRITE)
    s.register("close_project", close_project, WRITE)
    s.register("recover_project", recover_project, WRITE)
    s.register("save_project", save_project, WRITE)
