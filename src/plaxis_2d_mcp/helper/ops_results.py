"""Results in PLAXIS Output: result types, values per node or at points, steps, curves, structures, exports.

Seen live (2024.2):
- Output names structures as whole features (Input's Plate_1_1 ... Plate_1_31 are Output's Plate_1).
- getresults returns a PlxValues list (convert with list()); for an element that is not active it returns a
  sentence (a str) instead.
- A phase that was never calculated (or failed before its first step) is listed with 0 steps, and getresults
  then answers with zeros that look real: such phases are refused here.
- Only stored steps have results (Phase.MaxStepsStored; usually only the last step).
- Output loads a phase on its first read (2-4 s).
- Design approach: Phase.InputSettings.DesignApproachID.
"""

import csv
import fnmatch
import math
import os
import re
import time

from .errors import HelperError, from_plaxis
from .session import READ, WRITE
from . import values as v
from .ops_inspect import find_phase

# kind, Output collection, result-type group
STRUCTURES = (("plate", "Plates", "Plate"), ("anchor", "NodeToNodeAnchors", "NodeToNodeAnchor"),
              ("fixed_end_anchor", "FixedEndAnchors", "FixedEndAnchor"),
              ("embedded_beam", "EmbeddedBeams", "EmbeddedBeam"), ("embedded_beam", "EmbeddedBeamRows", "EmbeddedBeam"),
              ("geogrid", "Geogrids", "Geogrid"), ("interface", "Interfaces", "Interface"))
GROUP_BY_PREFIX = (("NodeToNodeAnchor", "NodeToNodeAnchor"), ("FixedEndAnchor", "FixedEndAnchor"),
                   ("EmbeddedBeam", "EmbeddedBeam"), ("Geogrid", "Geogrid"), ("Plate", "Plate"),
                   ("Interface", "Interface"))
# the columns of PLAXIS's own structure tables: header -> result type (envelopes are PLAXIS's own results)
LAYOUTS = {
    "forces": {"Plate": (("N", "Nx2D"), ("N_min", "NxEnvelopeMin2D"), ("N_max", "NxEnvelopeMax2D"),
                         ("Q", "Q2D"), ("Q_min", "QEnvelopeMin2D"), ("Q_max", "QEnvelopeMax2D"),
                         ("M", "M2D"), ("M_min", "MEnvelopeMin2D"), ("M_max", "MEnvelopeMax2D")),
               "NodeToNodeAnchor": (("N", "N"), ("N_min", "NEnvelopeMin"), ("N_max", "NEnvelopeMax")),
               "Geogrid": (("N", "Nx2D"),)},
    "displacements": {"*": (("ux", "Ux"), ("uy", "Uy"), ("utot", "Utot"))},
}
LAYOUTS["forces"]["EmbeddedBeam"] = LAYOUTS["forces"]["Plate"]
LAYOUTS["forces"]["FixedEndAnchor"] = LAYOUTS["forces"]["NodeToNodeAnchor"]
UNITS = {"N": "kN/m", "Q": "kN/m", "M": "kNm/m", "X": "m", "Y": "m", "ux": "m", "uy": "m", "utot": "m"}
REACHED = ("SumMstage", "SumMsf", "SumMweight", "SumMarea", "Mstage", "Msf", "GlobalError", "RelativeStiffness",
           "ForceX", "ForceY", "Time", "Pmax")
_NOT_RESULTS = frozenset(("Comments", "Metadata", "Name", "Parent", "TypeName", "UserFeatures"))
LOCATIONS = ("node", "stresspoint", "element", "materialpoint")
MAX_ROWS = 5000
MSTAGE_COMPLETE = 0.9999


def require_output(s):
    if s.program != "output":
        raise HelperError("WRONG_PROGRAM", "Results are read from PLAXIS Output (target=\"output\"); open them "
                                           "with open_results.")


# -- addressing -------------------------------------------------------------------------------------

def result_type(g, text):
    """"Plate.M2D" (or "Plate.M": the 2D name is tried too) -> PLAXIS result type object."""

    if not isinstance(text, str) or "." not in text:
        raise HelperError("INVALID_ARGUMENT", "A result type is \"Group.Name\", e.g. \"Plate.M2D\" or "
                                              "\"Soil.Utot\"; list_result_types shows them.")
    if text.startswith("ResultTypes."):
        text = text[len("ResultTypes."):]
    group_name, _, name = text.partition(".")
    try:
        group = getattr(g.ResultTypes, group_name)
    except Exception:
        raise HelperError("NOT_FOUND", "No result group %r; list_result_types shows the groups." % group_name)
    for candidate in (name, name + "2D"):
        try:
            return getattr(group, candidate)
        except Exception:
            continue
    close = [m for m in v.members(group) if name.lower() in m.lower()][:10]
    raise HelperError("NOT_FOUND", "%s has no result %r%s." % (group_name, name,
                                                                 ("; similar: " + ", ".join(close)) if close else ""))


def group_of_type(text):
    return (text[len("ResultTypes."):] if text.startswith("ResultTypes.") else text).partition(".")[0]


def group_of_object(name):
    for prefix, group in GROUP_BY_PREFIX:
        if name.startswith(prefix):
            return group
    return None


def has_results(target):
    steps = v.get(target, "Steps")
    if steps is None:
        return True  # a step
    try:
        return len(steps) > 0
    except Exception:
        return True


def target_of(g, phase_name, step=None):
    """The phase (its final results) or one of its steps: step "last", a number (Step_377) or a step name."""

    phase = find_phase(g, phase_name)
    if not has_results(phase):
        raise HelperError("NO_RESULTS", "%s has no results in Output (no calculated step): it was not "
                                        "calculated, or failed before its first step." % v.name_of(phase))
    if step in (None, ""):
        return phase
    steps = list(phase.Steps)
    if step in ("last", -1):
        return steps[-1]
    wanted = step if isinstance(step, str) else "Step_%d" % int(step)
    for item in steps:
        if v.name_of(item) == wanted:
            return item
    raise HelperError("NOT_FOUND", "%s has no %s; its steps end with %s." % (
        v.name_of(phase), wanted, ", ".join(v.name_of(x) for x in steps[-5:])))


def objects_matching(g, patterns, missing_ok=False):
    """Output structures by name or wildcard ("Plate_*", "NodeToNodeAnchor_*"); missing_ok skips patterns
    that match nothing (default sets such as anchors of both kinds)."""

    if isinstance(patterns, str):
        patterns = [patterns]
    catalog = []
    for _, collection, _ in STRUCTURES:
        try:
            catalog.extend(list(getattr(g, collection)))
        except Exception:
            continue
    names = [(v.name_of(item), item) for item in catalog]
    out, seen = [], set()
    for pattern in patterns:
        found = [(n, item) for n, item in names if n and fnmatch.fnmatchcase(n, pattern)]
        if not found:
            try:
                found = [(pattern, getattr(g, pattern))]
            except Exception:
                if missing_ok:
                    continue
                raise HelperError("NOT_FOUND", "No structure %r in Output. Output names whole structures "
                                               "(Input's Plate_1_1 ... are Output's Plate_1); list_structures "
                                               "shows them." % pattern)
        for name, item in found:
            if name not in seen:
                seen.add(name)
                out.append((name, item))
    return out


def numbers(raw):
    out = []
    for value in list(raw):
        value = getattr(value, "value", value)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            out.append(v.plain(value))
        else:
            out.append(float(value) if math.isfinite(value) else None)
    return out


def fetch(g, obj, target, rtype, location="node"):
    try:
        raw = g.getresults(target, rtype, location) if obj is None else g.getresults(obj, target, rtype, location)
    except Exception as exc:
        text = str(exc)
        if "not been previewed or calculated" in text:
            raise HelperError("NO_RESULTS", "No stored results for this phase or step: only stored steps have "
                                            "results (usually only the last step of a phase).")
        if "re-opening the project" in text or "Invalid step or phase" in text:
            raise HelperError("OUTPUT_STALE", "PLAXIS Output shows results that no longer match the project (it "
                                              "was changed or saved since). Open the results again with "
                                              "open_results (or open_project target=\"output\").")
        raise from_plaxis(exc, "PLAXIS could not give these results.")
    if isinstance(raw, str):
        raise HelperError("NO_RESULTS", "PLAXIS answered: %s" % raw[:200])
    return numbers(raw)


def stats(columns, rows, skip=("X", "Y", "object", "phase")):
    out = {}
    for index, column in enumerate(columns):
        if column in skip:
            continue
        cells = [(row[index], row) for row in rows if isinstance(row[index], float)]
        if not cells:
            continue
        low = min(cells, key=lambda c: c[0])
        high = max(cells, key=lambda c: c[0])
        entry = {"min": low[0], "max": high[0], "abs_max": high[0] if abs(high[0]) >= abs(low[0]) else low[0]}
        if "X" in columns and "Y" in columns:
            ix, iy = columns.index("X"), columns.index("Y")
            entry["min_at"] = [low[1][ix], low[1][iy]]
            entry["max_at"] = [high[1][ix], high[1][iy]]
        out[column] = entry
    return out


def approach_of(target):
    settings = v.get(target, "InputSettings")
    return v.plain(v.get(settings, "DesignApproachID")) if settings is not None else None


# -- list_result_types ------------------------------------------------------------------------------

def list_result_types(s, args):
    require_output(s)
    group = args.get("group")
    if not group:
        groups = [m for m in v.members(s.g.ResultTypes) if m[:1].isupper() and m not in _NOT_RESULTS]
        return {"groups": groups, "note": "Give group (e.g. \"Plate\") for its result types."}
    try:
        target = getattr(s.g.ResultTypes, group)
    except Exception:
        raise HelperError("NOT_FOUND", "No result group %r." % group)
    names = [m for m in v.members(target) if m[:1].isupper() and m not in _NOT_RESULTS]
    contains = (args.get("contains") or "").lower()
    if contains:
        names = [n for n in names if contains in n.lower()]
    return {"group": group, "count": len(names), "result_types": ["%s.%s" % (group, n) for n in names]}


# -- get_results --------------------------------------------------------------------------------------

def get_results(s, args):
    """Values at nodes (of objects, or all of a kind), at points, along a line, or summarised per phase."""

    require_output(s)
    g = s.g
    types = args.get("result_types") or []
    if isinstance(types, str):
        types = [types]
    if not types:
        raise HelperError("INVALID_ARGUMENT", "result_types is required, e.g. [\"Plate.M2D\", \"Plate.Q2D\"].")
    rtypes = [result_type(g, t) for t in types]
    phases = args.get("phases") or ([args["phase"]] if args.get("phase") is not None else [])
    if not phases:
        raise HelperError("INVALID_ARGUMENT", "phase (or phases) is required.")
    if args.get("at") is not None or args.get("along") is not None:
        return _point_results(g, types, rtypes, phases, args)
    location = args.get("location") or "node"
    if location not in LOCATIONS:
        raise HelperError("INVALID_ARGUMENT", "location is one of %s." % ", ".join(LOCATIONS))
    group = group_of_type(types[0])
    if any(group_of_type(t) != group for t in types):
        raise HelperError("INVALID_ARGUMENT", "All result_types must be of one group (here %s)." % group)
    objects = objects_matching(g, args["objects"]) if args.get("objects") else [(None, None)]
    if len(phases) > 1:
        return _per_phase(g, objects, types, rtypes, phases, location, group, args.get("step"))
    target = target_of(g, phases[0], args.get("step"))
    columns = (["object"] if objects[0][0] else []) + ["X", "Y"] + [t.partition(".")[2] for t in types]
    rows, inactive = [], []
    axis = getattr(g.ResultTypes, group)
    for name, obj in objects:
        try:
            data = []
            for rtype in ([axis.X, axis.Y] if location == "node" or group == "Soil" else []) + rtypes:
                data.append(fetch(g, obj, target, rtype, location))
        except HelperError as exc:
            if exc.code == "NO_RESULTS" and name:
                inactive.append(name)
                continue
            raise
        if location != "node" and group != "Soil":
            columns = [c for c in columns if c not in ("X", "Y")]
        if len(set(len(d) for d in data)) > 1:
            raise HelperError("PLAXIS_ERROR", "PLAXIS returned columns of different lengths; use result types "
                                              "of one family and one location.")
        for row in zip(*data):
            rows.append(([name] if name else []) + list(row))
    out = {"phase": v.name_of(target), "location": location, "columns": columns, "row_count": len(rows),
           "summary": stats(columns, rows)}
    if objects[0][0]:
        out["objects"] = [n for n, _ in objects if n not in inactive]
    if inactive:
        out["inactive"] = inactive
    approach = approach_of(target)
    if approach:
        out["design_approach"] = approach
    if args.get("summary_only"):
        return out
    offset, limit = int(args.get("offset") or 0), min(int(args.get("limit") or 300), MAX_ROWS)
    out["rows"] = rows[offset: offset + limit]
    out["offset"] = offset
    if offset + limit < len(rows):
        out["next_offset"] = offset + limit
    return out


def _per_phase(g, objects, types, rtypes, phases, location, group, step):
    """Min/max of each result type in each phase, and the envelope over the phases."""

    rows, envelope, no_results = [], {}, []
    started = time.time()
    for phase_name in phases:
        if time.time() - started > 40:
            return {"phases": rows, "envelope": envelope, "complete": False,
                    "remaining": phases[phases.index(phase_name):],
                    "note": "Stopped after 40 s (Output loads each phase on first read); ask for the remaining "
                            "phases, or use export_results for many phases."}
        try:
            target = target_of(g, phase_name, step)
        except HelperError as exc:
            if exc.code == "NO_RESULTS":
                no_results.append(phase_name)
                continue
            raise
        row = {"phase": v.name_of(target), "identification": v.plain(v.get(target, "Identification"))}
        approach = approach_of(target)
        if approach:
            row["design_approach"] = approach
        for text, rtype in zip(types, rtypes):
            name = text.partition(".")[2]
            values = []
            for obj_name, obj in objects:
                try:
                    values.extend(x for x in fetch(g, obj, target, rtype, location) if isinstance(x, float))
                except HelperError as exc:
                    if exc.code != "NO_RESULTS":
                        raise
            if not values:
                row[name] = None
                continue
            low, high = min(values), max(values)
            row[name] = {"min": low, "max": high}
            env = envelope.setdefault(name, {"min": low, "max": high, "min_phase": row["phase"],
                                             "max_phase": row["phase"]})
            if low < env["min"]:
                env["min"], env["min_phase"] = low, row["phase"]
            if high > env["max"]:
                env["max"], env["max_phase"] = high, row["phase"]
        rows.append(row)
    out = {"objects": [n for n, _ in objects if n] or "(all %s)" % group, "location": location, "phases": rows,
           "envelope": envelope, "complete": True}
    if no_results:
        out["no_results"] = no_results
    return out


def _point_results(g, types, rtypes, phases, args):
    if args.get("at") is not None:
        at = args["at"]
        points = [at] if isinstance(at[0], (int, float)) else at
    else:
        (x1, y1), (x2, y2) = args["along"]
        count = max(2, min(int(args.get("points") or 21), 500))
        points = [[round(x1 + (x2 - x1) * i / (count - 1), 6), round(y1 + (y2 - y1) * i / (count - 1), 6)]
                  for i in range(count)]
    columns = ["X", "Y"] + [t.partition(".")[2] for t in types]
    tables, missing = [], 0
    started = time.time()
    for phase_name in phases:
        target = target_of(g, phase_name, args.get("step"))
        rows = []
        for x, y in points:
            if time.time() - started > 45:
                break
            row = [float(x), float(y)]
            for rtype in rtypes:
                try:
                    value = g.getsingleresult(target, rtype, (float(x), float(y)))
                    value = getattr(value, "value", value)
                except Exception:
                    value = None
                if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                    row.append(float(value))
                else:
                    row.append(None)
                    missing += 1
            rows.append(row)
        tables.append({"phase": v.name_of(target), "rows": rows, "summary": stats(columns, rows)})
    out = {"columns": columns, "points": len(points)}
    if len(tables) == 1:
        out.update(tables[0])
    else:
        out["phases"] = tables
    if missing:
        out["points_without_value"] = missing
        out["note"] = "Null: the point is outside the soil there (excavated, or outside the mesh)."
    return out


# -- steps, curves, structures --------------------------------------------------------------------------

def _reached(obj):
    reached = v.get(obj, "Reached")
    out = {}
    if reached is not None:
        for member in ("SumMstage", "SumMsf", "SumMweight", "GlobalError"):
            value = v.get(reached, member)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[member] = value
    return out


def list_steps(s, args):
    require_output(s)
    g = s.g
    names = args.get("phases")
    if names:
        phases = list(g.Phases) if names == "all" else [find_phase(g, n) for n in names]
        rows, started = [], time.time()
        for index, phase in enumerate(phases):
            if time.time() - started > 40:
                return {"phases": rows, "complete": False, "remaining": [v.name_of(p) for p in phases[index:]]}
            steps = list(v.get(phase, "Steps") or [])
            row = {"phase": v.name_of(phase), "step_count": len(steps), "has_results": bool(steps)}
            row.update(_reached(phase))
            mstage = row.get("SumMstage")
            if steps and isinstance(mstage, (int, float)) and 0 < mstage < MSTAGE_COMPLETE:
                row["incomplete"] = True
            rows.append(row)
        return {"phases": rows, "complete": True}
    phase = find_phase(g, args.get("phase"))
    steps = list(v.get(phase, "Steps") or [])
    out = {"phase": v.name_of(phase), "identification": v.plain(v.get(phase, "Identification")),
           "step_count": len(steps), "reached": _reached(phase)}
    offset, limit = int(args.get("offset") or 0), min(int(args.get("limit") or 0), 500)
    chosen = steps[offset: offset + limit] if limit else ([steps[0], steps[-1]] if len(steps) > 1 else steps)
    out["steps"] = [dict(step=v.name_of(st), **_reached(st)) for st in chosen]
    if limit and offset + limit < len(steps):
        out["next_offset"] = offset + limit
    if not limit:
        out["note"] = "First and last step only; give limit (and offset) to page through the steps."
    return out


def get_curve(s, args):
    """A load-displacement style curve over steps: x and y each Step, a reached value or a result type."""

    require_output(s)
    g = s.g
    names = args.get("phases") or "all"
    phases = list(g.Phases) if names == "all" else [find_phase(g, n) for n in names]
    point = v.resolve(g, args["point"]) if args.get("point") else None
    coords = args.get("coords")
    quantities = []
    for key in ("x", "y"):
        text = args.get(key)
        if not text:
            raise HelperError("INVALID_ARGUMENT", "x and y are required (\"Step\", a reached value such as "
                                                  "\"SumMstage\", or a result type such as \"Soil.Utot\").")
        if text == "Step" or text in REACHED:
            quantities.append((text, None))
        else:
            if point is None and coords is None:
                raise HelperError("INVALID_ARGUMENT", "A result type on the curve needs point (a curve point) "
                                                      "or coords [x, y].")
            quantities.append((text, result_type(g, text)))
    limit = min(int(args.get("max_points") or 2000), 10000)
    out_points, skipped, started = [], 0, time.time()
    for phase in phases:
        for step in list(v.get(phase, "Steps") or []):
            if len(out_points) >= limit or time.time() - started > 45:
                break
            pair = []
            for text, rtype in quantities:
                if text == "Step":
                    pair.append(int(re.sub(r"\D", "", v.name_of(step) or "0") or 0))
                elif rtype is None:
                    pair.append(v.get(v.get(step, "Reached"), text))
                else:
                    try:
                        value = g.getcurveresults(point, step, rtype) if point is not None else \
                            g.getsingleresult(step, rtype, (float(coords[0]), float(coords[1])))
                        value = getattr(value, "value", value)
                    except Exception:
                        value = None
                    pair.append(value if isinstance(value, (int, float)) and not isinstance(value, bool) else None)
            if any(p is None for p in pair):
                skipped += 1
                continue
            out_points.append({"phase": v.name_of(phase), "step": v.name_of(step), "x": pair[0], "y": pair[1]})
    return {"x": args.get("x"), "y": args.get("y"), "point_count": len(out_points), "points": out_points,
            "steps_without_data": skipped,
            "note": "Results at coordinates exist only for stored steps unless a curve point was chosen before "
                    "calculating; reached values exist for every step."}


def _orientation(dx, dy, nodes):
    if nodes <= 1 or (dx < 1e-6 and dy < 1e-6):
        return "point"
    if dx < 0.1 * dy:
        return "vertical"
    if dy < 0.1 * dx:
        return "horizontal"
    return "inclined"


def list_structures(s, args):
    """Each structure in Output with its extent and orientation in a phase (inactive ones listed apart)."""

    require_output(s)
    g = s.g
    kinds = args.get("kinds")
    if args.get("phase") is None:
        candidates = [p for p in g.Phases if has_results(p)]
        if not candidates:
            raise HelperError("NO_RESULTS", "No phase has results in Output.")
        complete = [p for p in candidates if not isinstance(_reached(p).get("SumMstage"), (int, float))
                    or _reached(p)["SumMstage"] >= MSTAGE_COMPLETE]
        phase = (complete or candidates)[-1]  # the last phase that completed, not one stopped part-way
    else:
        phase = target_of(g, args["phase"])
    structures, inactive = [], []
    for kind, collection, group in STRUCTURES:
        if kinds and kind not in kinds:
            continue
        try:
            items = list(getattr(g, collection))
            axis = getattr(g.ResultTypes, group) if items else None
        except Exception:
            continue
        for item in items:
            name = v.name_of(item)
            try:
                xs = [x for x in fetch(g, item, phase, axis.X) if isinstance(x, float)]
                ys = [y for y in fetch(g, item, phase, axis.Y) if isinstance(y, float)]
            except HelperError as exc:
                if exc.code != "NO_RESULTS":
                    raise  # e.g. OUTPUT_STALE: not the same as "inactive"
                inactive.append(name)
                continue
            if not xs:
                inactive.append(name)
                continue
            dx, dy = max(xs) - min(xs), max(ys) - min(ys)
            structures.append({"name": name, "kind": kind, "x_range": [round(min(xs), 4), round(max(xs), 4)],
                               "y_range": [round(min(ys), 4), round(max(ys), 4)], "nodes": len(xs),
                               "orientation": _orientation(dx, dy, len(xs))})
    return {"phase": v.name_of(phase), "structures": structures, "inactive": inactive}


# -- exports ------------------------------------------------------------------------------------------------

def _layout(kind, group):
    table = LAYOUTS[kind]
    return table.get(group) or table.get("*") or ()


def structure_rows(g, name, obj, target, quantities):
    """PLAXIS's structure table for one structure: X, Y and the force (with envelope) or displacement columns."""

    group = group_of_object(name)
    if group is None:
        raise HelperError("INVALID_ARGUMENT", "%s is not a structure." % name)
    axis = getattr(g.ResultTypes, group)
    headers, data = ["X", "Y"], [fetch(g, obj, target, axis.X), fetch(g, obj, target, axis.Y)]
    for header, member in _layout(quantities, group):
        try:
            data.append(fetch(g, obj, target, getattr(axis, member)))
            headers.append(header)
        except (HelperError, AttributeError):
            continue
    return headers, [list(r) for r in zip(*data)]


def export_results(s, args):
    """CSV files (paths chosen and checked by the server). kind:
    table: any result types (one group), objects or all of a kind, per phase, one file;
    structures: PLAXIS's structure tables (forces with envelopes, or displacements), one file per
                phase x structure x quantity (or combined), with a summary and an envelope over phases;
    anchors: X, Y, N of every anchor in each phase, one file."""

    require_output(s)
    kind = args.get("kind") or "table"
    if kind not in ("table", "structures", "anchors"):
        raise HelperError("INVALID_ARGUMENT", "kind is table, structures or anchors.")
    folder = args.get("folder")
    if not folder:
        raise HelperError("INVALID_ARGUMENT", "folder is required.")
    phase_spec = args.get("phases") or []
    if not phase_spec:
        raise HelperError("INVALID_ARGUMENT", "phases is required (a list, or \"all\").")
    overwrite = bool(args.get("overwrite"))
    prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", args.get("prefix") or "export").strip("_") or "export"

    def path_for(*parts):
        name = "_".join(re.sub(r"[^A-Za-z0-9_.-]+", "_", str(p)).strip("_") for p in (prefix,) + parts) + ".csv"
        path = os.path.join(folder, name)
        if os.path.exists(path) and not overwrite:
            raise HelperError("FILE_EXISTS", "%s exists; pass overwrite=true to replace it." % path)
        return path

    def runner(server, g, job):
        if not os.path.isdir(folder):
            os.makedirs(folder)
        phases = list(g.Phases)[1:] if phase_spec == "all" else [find_phase(g, p) for p in phase_spec]
        files, inactive, no_results, summary, envelope = [], {}, [], {}, {}
        if kind == "table":
            types = args.get("result_types") or []
            if not types:
                raise HelperError("INVALID_ARGUMENT", "result_types is required for kind=table.")
            rtypes = [result_type(g, t) for t in types]
            group = group_of_type(types[0])
            axis = getattr(g.ResultTypes, group)
            objects = objects_matching(g, args["objects"]) if args.get("objects") else [(None, None)]
            path = path_for("table")
            count = 0
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["phase", "identification", "object", "X", "Y"] + [t.partition(".")[2] for t in types])
                for phase in phases:
                    if not has_results(phase):
                        no_results.append(v.name_of(phase))
                        continue
                    for name, obj in objects:
                        job.check_cancel()
                        job.current = {"phase": v.name_of(phase), "object": name, "rows": count}
                        try:
                            cols = [fetch(g, obj, phase, axis.X), fetch(g, obj, phase, axis.Y)] + \
                                   [fetch(g, obj, phase, r) for r in rtypes]
                        except HelperError as exc:
                            if exc.code == "NO_RESULTS":
                                inactive.setdefault(v.name_of(phase), []).append(name)
                                continue
                            raise
                        for row in zip(*cols):
                            writer.writerow([v.name_of(phase), v.plain(v.get(phase, "Identification")),
                                             name or "(all)"] + list(row))
                            count += 1
            files.append({"file": os.path.basename(path), "rows": count})
        elif kind == "anchors":
            patterns = args.get("objects") or ["NodeToNodeAnchor_*", "FixedEndAnchor_*"]
            anchors = [(n, o) for n, o in objects_matching(g, patterns, missing_ok=not args.get("objects"))
                       if group_of_object(n) in ("NodeToNodeAnchor", "FixedEndAnchor")]
            path = path_for("anchors")
            count = 0
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["phase", "anchor", "X", "Y", "N"])
                for phase in phases:
                    if not has_results(phase):
                        no_results.append(v.name_of(phase))
                        continue
                    for name, obj in anchors:
                        job.check_cancel()
                        job.current = {"phase": v.name_of(phase), "anchor": name}
                        axis = getattr(g.ResultTypes, group_of_object(name))
                        try:
                            cols = [fetch(g, obj, phase, axis.X), fetch(g, obj, phase, axis.Y),
                                    fetch(g, obj, phase, axis.N)]
                        except HelperError:
                            writer.writerow([v.name_of(phase), name, "", "", ""])
                            inactive.setdefault(v.name_of(phase), []).append(name)
                            continue
                        for row in zip(*cols):
                            writer.writerow([v.name_of(phase), name] + list(row))
                            count += 1
            files.append({"file": os.path.basename(path), "rows": count})
        else:
            objects = objects_matching(g, args.get("objects") or ["Plate_*"])
            quantities = args.get("quantities") or ["forces", "displacements"]
            combined = bool(args.get("combined"))
            writers = {}
            try:
                for phase in phases:
                    pname = v.name_of(phase)
                    if not has_results(phase):
                        no_results.append(pname)
                        continue
                    for name, obj in objects:
                        for quantity in quantities:
                            job.check_cancel()
                            job.current = {"phase": pname, "object": name, "quantity": quantity,
                                           "files": len(files)}
                            try:
                                headers, rows = structure_rows(g, name, obj, phase, quantity)
                            except HelperError as exc:
                                if exc.code == "NO_RESULTS":
                                    inactive.setdefault(pname, []).append(name)
                                    break
                                raise
                            if combined:
                                key = quantity
                                if key not in writers:
                                    path = path_for(quantity, "all")
                                    handle = open(path, "w", newline="", encoding="utf-8")
                                    writer = csv.writer(handle)
                                    writer.writerow(["phase", "object"] + headers)
                                    writers[key] = [handle, writer, path, 0]
                                for row in rows:
                                    writers[key][1].writerow([pname, name] + row)
                                writers[key][3] += len(rows)
                            else:
                                path = path_for(pname, name, quantity)
                                with open(path, "w", newline="", encoding="utf-8") as handle:
                                    writer = csv.writer(handle)
                                    writer.writerow(headers)
                                    writer.writerows(rows)
                                files.append({"file": os.path.basename(path), "rows": len(rows)})
                            cols = stats(headers, rows)
                            keys = ("M", "Q", "N") if quantity == "forces" else ("ux", "uy", "utot")
                            entry = {"phase": pname}
                            for k in keys:
                                if k in cols:
                                    entry[k] = [cols[k]["min"], cols[k]["max"]]
                                    env = envelope.setdefault(name, {}).setdefault(k, {
                                        "min": cols[k]["min"], "max": cols[k]["max"], "min_phase": pname,
                                        "max_phase": pname})
                                    if cols[k]["min"] < env["min"]:
                                        env["min"], env["min_phase"] = cols[k]["min"], pname
                                    if cols[k]["max"] > env["max"]:
                                        env["max"], env["max_phase"] = cols[k]["max"], pname
                            summary.setdefault(name, {}).setdefault(quantity, []).append(entry)
            finally:
                for handle, _, path, rows in writers.values():
                    handle.close()
                    files.append({"file": os.path.basename(path), "rows": rows})
        out = {"kind": kind, "folder": folder, "files": files, "units": UNITS}
        if inactive:
            out["inactive"] = inactive
        if no_results:
            out["no_results"] = no_results
            out["no_results_note"] = "Phases without results in Output are not exported (they would read as zeros)."
        if summary:
            out["per_phase"] = summary
            out["per_phase_columns"] = "[min, max] per phase"
            out["envelope"] = envelope
        return out

    return s.start_job("export_results", {"kind": kind, "folder": folder}, runner, exclusive=True)


def register(s):
    for name, func in (("list_result_types", list_result_types), ("get_results", get_results),
                       ("list_steps", list_steps), ("get_curve", get_curve), ("list_structures", list_structures)):
        s.register(name, func, READ)
    s.register("export_results", export_results, WRITE)
