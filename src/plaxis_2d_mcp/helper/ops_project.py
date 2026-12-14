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
        from .ops_calc import model_state, last_mesh
        out.update(model_state(s.g))
        try:
            mesh = last_mesh(s.g)
        except Exception:
            mesh = None
        if mesh:
            out["last_mesh"] = mesh
        extents = model_extents(s.g)
        if extents:
            out["extents"] = extents
    try:
        out["phase_count"] = len(list(s.g.Phases))
    except Exception:
        out["phase_count"] = None
        out["phase_note"] = ("PLAXIS lists phases only in staged construction mode, and a project has none before "
                             "its first mesh; the phase tools switch modes themselves.")
    return out


def model_extents(g):
    """The model's box {xmin, xmax, ymin, ymax}: the soil contour's, else the box around the soils (the soil
    contour is readable only in soil mode; staged soil clusters take their box from their soil volume)."""

    from .ops_inspect import bounding_box
    # the soil itself first: the soil contour may reach above the ground (empty space over the soil layers)
    boxes = [bounding_box(item) for name in ("SoilVolumes", "Soils") for item in list(v.get(g, name) or [])]
    boxes = [b for b in boxes if b]
    source = "soil"
    if not boxes:
        contour = v.get(g, "SoilContour")
        boxes = [b for b in ([bounding_box(contour)] if contour is not None else []) if b]
        source = "soil contour"
        levels = _layer_levels(g)  # soil/structures mode: the soil's top and bottom from the borehole layers
        if boxes and levels:
            boxes = [dict(boxes[0], ymax=levels[1], ymin=levels[0])]
            source = "soil layers (x from the soil contour)"
    if not boxes:
        return None
    return {"xmin": min(b["xmin"] for b in boxes), "xmax": max(b["xmax"] for b in boxes),
            "ymin": min(b["ymin"] for b in boxes), "ymax": max(b["ymax"] for b in boxes), "from": source}


def open_project(s, args):
    path = args.get("path")
    if not path or not os.path.isfile(path):
        raise HelperError("NOT_FOUND", "No project file at %s." % path)

    def runner(server, g, job):
        job.current = {"opening": path}
        if s.program == "output":
            # Seen live (2024.2): a project opened while Output shows a structure plot gets a structure plot as
            # its model plot (it refuses soil results); with the shown project closed first it gets a model plot
            try:
                server.close()
            except Exception:
                pass
        previous = None
        if s.program == "input":
            try:
                previous = v.plain(v.get(v.get(g, "Project"), "Filename"))
            except Exception:
                previous = None
        try:
            reply = server.open(path)
            s.refresh_pending = True  # the main connection's proxies belong to the old project
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS %s could not open %s." % (s.program.title(), os.path.basename(path)))
        s.state.clear()  # plots and other per-project memory belong to the previous project
        out = {"opened": path, "reply": v.plain(reply)}
        if s.program == "input":
            if previous and os.path.normcase(previous) == os.path.normcase(path):
                out["reopened"] = True
                out["replaced_note"] = ("%s was already open; PLAXIS reopened it from disk without asking to save, "
                                        "so changes made since it was last saved, if any, are lost."
                                        % os.path.basename(path))
            elif previous:
                out["replaced"] = previous
                out["replaced_note"] = ("PLAXIS Input had %s open; PLAXIS closed it without asking to save, so "
                                        "changes made since it was last saved, if any, are lost; what was saved is "
                                        "unaffected." % os.path.basename(previous))
            try:
                actual = v.plain(v.get(v.get(g, "Project"), "Filename"))
            except Exception:
                actual = None
            if actual and os.path.normcase(actual) != os.path.normcase(path):
                out["file_open"] = actual
                if "_converted" in os.path.basename(actual).lower():
                    out["converted_note"] = ("PLAXIS opened a converted copy (%s): the project came from another "
                                             "PLAXIS version, and a converted project usually has no results until "
                                             "it is calculated again. Check list_phases before using results."
                                             % os.path.basename(actual))
        return out

    return s.start_job("open_project", {"path": path}, runner, exclusive=True)


def new_project(s, args):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "New projects are made in PLAXIS Input.")
    try:
        reply = s.server.new()
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS Input could not start a new project.")
    s.state.clear()
    out = {"new_project": True, "reply": v.plain(reply)}
    extents = args.get("extents")
    if extents is not None:
        try:
            xmin, ymin, xmax, ymax = (float(n) for n in extents)
        except (TypeError, ValueError):
            raise HelperError("INVALID_ARGUMENT", "extents is [xmin, ymin, xmax, ymax] in metres.")
        if not (xmax > xmin and ymax > ymin):
            raise HelperError("INVALID_ARGUMENT", "extents needs xmax > xmin and ymax > ymin.")
        try:
            s.g.SoilContour.initializerectangular(xmin, ymin, xmax, ymax)
        except Exception as exc:
            raise from_plaxis(exc, "The new project is open, but PLAXIS refused the model extents.")
        out["extents"] = [xmin, ymin, xmax, ymax]
    return out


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
            if path:
                s.refresh_pending = True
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


def _layer_levels(g):
    """(lowest bottom, highest top) of the borehole soil layers' zones, or None."""

    tops, bottoms = [], []
    for layer in list(v.get(g, "Soillayers") or []):
        for zone in list(v.get(layer, "Zones") or []):
            top, bottom = v.plain(v.get(zone, "Top")), v.plain(v.get(zone, "Bottom"))
            if isinstance(top, (int, float)) and not isinstance(top, bool):
                tops.append(float(top))
            if isinstance(bottom, (int, float)) and not isinstance(bottom, bool):
                bottoms.append(float(bottom))
    return (min(bottoms), max(tops)) if tops and bottoms else None
