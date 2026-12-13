"""Plots in PLAXIS Output: list, create, export as PNG.

Seen live (2024.2):
- A plot's kind of results (model vs structure) is fixed when it is created, for the life of the Output
  process: Plot_1 may be a plate view if Output restored one; scripting cannot open a new model plot.
- A new phase, result type or scale is drawn after the command returns, and that redraw resets a zoom sent
  straight after: a tiny export renders synchronously, so one is made before zooming.
- A structure diagram drawn at a model plot's scale is huge and PLAXIS zooms on it: scale it to the
  structures (15 % of their height for the peak value).
- PLAXIS's max/min box ignores hidden objects.
- Scripting cannot close a plot.
"""

import os
import re
import tempfile

from .errors import HelperError, from_plaxis, plaxis_text
from .session import READ, WRITE
from . import values as v
from .ops_inspect import find_phase
from .ops_results import (fetch, group_of_object, group_of_type, objects_matching, require_output, result_type,
                          target_of)

STRUCTURE_GROUPS = ("Plate", "NodeToNodeAnchor", "FixedEndAnchor", "EmbeddedBeam", "Geogrid")
DRAW = {"legend": "DrawLegend", "title": "DrawTitle", "rulers": "DrawRulers", "axes": "DrawAxes",
        "frame": "DrawFrame", "logo": "DrawLogo"}
# Phase and Step are not put back: switching a large model's plot to another phase reloads its results (tens
# of seconds), and PLAXIS answers them only as text. The reply says which phase the plot now shows.
SAVED = ("PlotType", "LogScaleFactor", "ScaleFactor") + tuple(DRAW.values())


def summary(plot):
    try:
        text = str(plot.echo()).replace("\r", "")
    except Exception:
        text = ""
    out = {"plot": v.name_of(plot)}
    for key, member in (("result_type", "ResultType"), ("plot_type", "PlotType"), ("phase", "Phase"),
                        ("step", "Step"), ("scale_factor", "ScaleFactor")):
        match = re.search(r"^\s*%s:\s*(.*)$" % member, text, re.M)
        if match:
            value = match.group(1).strip()
            named = re.search(r'named "([^"]+)"', value)
            out[key] = named.group(1) if named else value
    return out


def list_plots(s, args):
    require_output(s)
    plots = [summary(p) for p in s.g.Plots]
    return {"plots": plots, "note": "Scripting cannot close a plot. A plot keeps the kind of results it was "
                                    "created for (model or structure)."}


def create_plot(s, args):
    require_output(s)
    g = s.g
    kind = args.get("kind")
    before = set(v.name_of(p) for p in g.Plots)
    base = getattr(g, args.get("base_plot") or "Plot_1", None)
    try:
        if kind == "structure":
            objects = objects_matching(g, args.get("objects") or [])
            if not objects:
                raise HelperError("INVALID_ARGUMENT", "objects is required for a structure plot.")
            g.structureplot(*[o for _, o in objects])
        elif kind == "cross_section":
            (x1, y1), (x2, y2) = args["start"], args["end"]
            g.linecrosssectionplot(base, (float(x1), float(y1)), (float(x2), float(y2)))
        elif kind == "structural_forces":
            g.structuralforcesplot(base)
        else:
            raise HelperError("INVALID_ARGUMENT", "kind is structure, cross_section or structural_forces.")
    except HelperError:
        raise
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not create the plot.")
    s._reset_caches()
    created = [p for p in g.Plots if v.name_of(p) not in before]
    memory = s.state.setdefault("plot_objects", {})
    kinds = s.state.setdefault("plot_kinds", {})
    for plot in created:
        kinds[v.name_of(plot)] = kind
        if kind == "structure":
            memory[v.name_of(plot)] = [n for n, _ in objects]
    return {"kind": kind, "created": [summary(p) for p in created],
            "note": "Scripting cannot close plots, nor add a structure to an existing structure plot."}


def staging_same(a, b):
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return a == b


def _render_now(plot):
    handle, path = tempfile.mkstemp(suffix=".png")
    os.close(handle)
    try:
        plot.export(path, 200, 150)
    except Exception:
        pass
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _extent(g, name, obj, phase):
    group = group_of_object(name)
    axis = getattr(g.ResultTypes, group)
    xs = [x for x in fetch(g, obj, phase, axis.X) if isinstance(x, float)]
    ys = [y for y in fetch(g, obj, phase, axis.Y) if isinstance(y, float)]
    return min(xs), max(xs), min(ys), max(ys)


def plot_phase(plot):
    phase = getattr(plot, "Phase", None)
    return getattr(phase, "value", phase)


def _auto_scale(g, plot, objects, rtype):
    phase = plot_phase(plot)
    peak, height = 0.0, 0.0
    for name, obj in objects:
        try:
            values = [abs(x) for x in fetch(g, obj, phase, rtype) if isinstance(x, float)]
            x0, x1, y0, y1 = _extent(g, name, obj, phase)
        except Exception:
            continue
        if values:
            peak = max(peak, max(values))
        height = max(height, y1 - y0, x1 - x0)
    if peak <= 0 or height <= 0:
        return None
    return float("%.3g" % (0.15 * height / peak))


def normalise_zoom(zoom):
    """None, "full", or {"box"|"object"|"point": ...}; a plain name means the object of that name."""

    if not zoom:
        return None
    if isinstance(zoom, str):
        return "full" if zoom.lower() == "full" else {"object": zoom}
    if isinstance(zoom, dict) and len([k for k in ("box", "object", "point") if zoom.get(k)]) == 1:
        return zoom
    raise HelperError("INVALID_ARGUMENT", "zoom is \"full\", an object name, or one of {\"box\": [[x1, y1], "
                                          "[x2, y2]]}, {\"object\": \"Plate_1\"}, {\"point\": [x, y]}.")


def _restore_result_type(g, plot, shown_text, structure_groups=()):
    """Fallback: set the plot's result type back by matching the text it showed (e.g. "|u|"), Soil first. The
    text alone is ambiguous: "|u|" exists for soil and for every structure type, and setting a structure's result
    type on a model plot makes PLAXIS treat it as a structure plot; PLAXIS refuses soil results on a structure
    plot, so trying Soil first is safe."""

    # Only these groups: Soil, then the groups this plot is known to take. Scanning every group costs thousands of
    # requests on a large model (each result type's text is one request).
    order = []
    for group in ["Soil"] + list(structure_groups):
        if group and group not in order:
            order.append(group)
    for group in order:
        try:
            members = v.members(getattr(g.ResultTypes, group))
        except Exception:
            continue
        hits = []
        for member in members:
            if not member[:1].isupper() or member in ("Comments", "Metadata", "Name", "TypeName", "UserFeatures"):
                continue
            try:
                text = str(getattr(getattr(g.ResultTypes, group), member).echo()).split(":", 1)[-1].strip()
            except Exception:
                continue
            if text == shown_text:
                hits.append(getattr(getattr(g.ResultTypes, group), member))
        if len(hits) == 1:
            try:
                plot.ResultType = hits[0]
                return True
            except Exception:
                continue  # this plot does not take this group's results: try the next group
    return False


def export_plot(s, args):
    """Set up a plot (phase, step, result type, plot type, scale, zoom, hidden objects, frame), export it as
    a PNG to the path the server chose, and put the plot back as it was."""

    require_output(s)
    g = s.g
    path = args.get("path")
    if not path:
        raise HelperError("INVALID_ARGUMENT", "path is required.")
    plot_name = args.get("plot") or "Plot_1"
    try:
        plot = getattr(g, plot_name)
    except Exception:
        raise HelperError("NOT_FOUND", "No plot %r; list_plots shows them." % plot_name)
    width, height = int(args.get("width") or 1600), int(args.get("height") or 1000)
    restore = args.get("restore", True)
    saved = {}
    for member in SAVED:
        present, _ = v.member(plot, member)
        if present:
            try:
                saved[member] = getattr(plot, member).value
            except Exception:
                pass
    before = summary(plot)
    try:
        saved_type = plot.ResultType.value  # the result type object itself, where PLAXIS gives it
    except Exception:
        saved_type = None
    if isinstance(saved_type, str):  # PLAXIS 2024.2 answers just the text "ResultType"
        saved_type = None
    zoom = normalise_zoom(args.get("zoom"))
    applied, notes, hidden, zoomed = [], [], [], False
    zoom_box = None
    out, not_restored = None, []
    memory = s.state.get("plot_objects", {}).get(plot_name)
    rtype, group = None, None
    try:
        if args.get("phase") is not None:
            plot.Phase = target_of(g, args["phase"])
            applied.append("phase")
        if args.get("step") is not None:
            plot.Step = target_of(g, args.get("phase") or v.name_of(plot_phase(plot)), args["step"])
            applied.append("step")
        if args.get("result_type"):
            rtype = result_type(g, args["result_type"])
            group = group_of_type(args["result_type"])
            made_as = s.state.get("plot_kinds", {}).get(plot_name)
            if group != "Soil" and memory is None and made_as is None and not args.get("convert_plot"):
                # PLAXIS turns a model plot given a structure result into a structure plot for the rest of the
                # Output process: soil results are refused on it from then on, even after reopening the project
                raise HelperError("STRUCTURE_PLOT_NEEDED", (
                    "%s is the model plot: a %s result would turn it into a structure plot for as long as PLAXIS "
                    "Output runs, and it could no longer show soil results (closing and reopening the project does "
                    "not undo it). Make a structure plot instead: create_plot(kind=\"structure\", objects=[the "
                    "plates/anchors ...]) and export that one. Pass convert_plot=true only if soil plots are no "
                    "longer needed in this Output session.") % (plot_name, group))
            try:
                plot.ResultType = rtype
            except Exception as exc:
                text = plaxis_text(exc)
                hint = ""
                if "requires" in text:
                    hint = (" This plot takes only %s results: a plot keeps its kind of results for the life of the "
                            "Output process (a model plot given a structure result becomes a structure plot, and "
                            "plots made from it, such as cross sections, inherit that). For structure results make a "
                            "structure plot (create_plot kind=\"structure\"). Soil results need a model plot: the "
                            "PLAXIS Output program has to be closed (closing the project is not enough) - ask the "
                            "user to close it - and then open_results again."
                            % ("structure" if "Structure" in text or "Plate" in text else "other"))
                raise HelperError("PLOT_REFUSED", "PLAXIS refused result type %s: %s.%s"
                                  % (args["result_type"], text, hint))
            applied.append("result_type")
        plot_type = args.get("plot_type")
        if not plot_type and group == "Soil" and str(saved.get("PlotType", "")).lower().startswith(("none", "0")):
            plot_type = "shadings"  # a plot showing only the deformed mesh would not show the soil result
            notes.append("Shown as shadings (the plot was set to show the deformed mesh only).")
        if plot_type:
            try:
                plot.PlotType = plot_type
                applied.append("plot_type")
            except Exception as exc:
                raise HelperError("PLOT_REFUSED", "PLAXIS refused plot type %r: %s" % (plot_type, plaxis_text(exc)))
        scale = args.get("scale_factor")
        if scale is None and rtype is not None and group in STRUCTURE_GROUPS:
            objects = objects_matching(g, memory) if memory else [(v.name_of(p), p) for p in g.Plates]
            scale = _auto_scale(g, plot, objects, rtype)
            if scale:
                notes.append("Diagram scaled to the structures (scale factor %s)." % scale)
        if scale is not None:
            plot.ScaleFactor = float(scale)
            applied.append("scale_factor")
        frame = {k: bool(on) for k, on in (args.get("frame") or {}).items() if k in DRAW}
        for key, on in frame.items():
            setattr(plot, DRAW[key], on)
        if frame:
            applied.append("frame")
        for name in args.get("hide") or []:
            plot.hide(v.resolve(g, name))
            hidden.append(name)
        for name in args.get("show") or []:
            plot.show(v.resolve(g, name))
        if not zoom and memory:  # a structure plot: show its structures, not the whole model around them
            zoom = {"objects": list(memory)}
            notes.append("Zoomed to the plot's structures (zoom=\"full\" shows the whole model).")
        if zoom:
            if rtype is not None or scale is not None or args.get("phase") is not None:
                _render_now(plot)
            plot.zoom()
            _render_now(plot)
            zoomed = True
            applied.append("zoom")
            if zoom == "full":
                pass
            elif zoom.get("box"):
                (x1, y1), (x2, y2) = zoom["box"]
                zoom_box = [[float(x1), float(y1)], [float(x2), float(y2)]]
                plot.zoom((float(x1), float(y1)), (float(x2), float(y2)))
                summary(plot)
                plot.zoom((float(x1), float(y1)), (float(x2), float(y2)))  # again, after any pending redraw
            elif zoom.get("object") or zoom.get("objects"):
                found = objects_matching(g, zoom["object"])[:1] if zoom.get("object") else \
                    objects_matching(g, zoom["objects"])
                extents = []
                for name, obj in found:
                    try:
                        extents.append(_extent(g, name, obj, plot_phase(plot)))
                    except HelperError as exc:
                        if exc.code == "OUTPUT_STALE":
                            raise
                        continue  # inactive in this phase: no place to zoom to
                    except ValueError:
                        continue
                if not extents:
                    raise HelperError("NO_RESULTS", "No results to zoom to for %s in this phase." % ", ".join(
                        n for n, _ in found))
                x0, x1 = min(e[0] for e in extents), max(e[1] for e in extents)
                y0, y1 = min(e[2] for e in extents), max(e[3] for e in extents)
                margin = max(2.0, 0.1 * max(x1 - x0, y1 - y0))
                zoom_box = [[x0 - margin, y0 - margin], [x1 + margin, y1 + margin]]
                plot.zoom((x0 - margin, y0 - margin), (x1 + margin, y1 + margin))
                summary(plot)
                plot.zoom((x0 - margin, y0 - margin), (x1 + margin, y1 + margin))
            elif zoom.get("point"):
                plot.zoom((float(zoom["point"][0]), float(zoom["point"][1])))
        folder = os.path.dirname(path)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        try:
            plot.export(path, width, height)
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS could not export the plot (a step that is not stored, or a phase "
                                   "preview, cannot be exported).")
        out = {"path": path, "size_bytes": os.path.getsize(path) if os.path.isfile(path) else None,  # noqa
               "width": width, "height": height, "plot": summary(plot), "applied": applied}
        if zoom_box:
            out["zoom_requested"] = zoom_box
            out["zoom_note"] = ("PLAXIS centres the picture on this area and shows at least all of it, often much more "
                                "(it keeps the picture's proportions and adds its own margin). Turn the rulers on "
                                "(frame={\"rulers\": true}) to see the extent actually shown.")
        if args.get("phase") is not None or args.get("step") is not None:
            notes.append("The plot now shows %s (it was on %s)." % (summary(plot).get("phase"), before.get("phase")))
        if notes:
            out["notes"] = notes
        if hidden:
            out["extremes_note"] = ("PLAXIS's max/min box ignores hidden objects; shown_min_max gives the values "
                                    "of the structures shown.")
        if rtype is not None and group in STRUCTURE_GROUPS:
            if memory:
                plotted = objects_matching(g, memory)
            elif isinstance(zoom, dict) and zoom.get("object"):
                plotted = objects_matching(g, zoom["object"])
            else:
                plotted = []
            if plotted:
                shown = {}
                for name, obj in plotted:
                    try:
                        values = [x for x in fetch(g, obj, plot_phase(plot), rtype) if isinstance(x, float)]
                        if values:
                            shown[name] = [min(values), max(values)]
                    except Exception:
                        continue
                out["shown_min_max"] = shown
        return out
    finally:
        if restore:
            for name in hidden:
                try:
                    plot.show(v.resolve(g, name))
                except Exception:
                    pass
            if zoomed:
                try:
                    plot.zoom()
                except Exception:
                    pass
            if args.get("result_type"):
                restored = False
                if saved_type is not None:
                    try:
                        plot.ResultType = saved_type
                        restored = True
                    except Exception:
                        restored = False
                if not restored and before.get("result_type"):
                    own = [group] + [group_of_object(n) for n in (memory or [])]  # the plot took `group`
                    if not _restore_result_type(g, plot, before["result_type"], [x for x in own if x]):
                        not_restored.append("result type (%s)" % before["result_type"])
            for member in SAVED:
                if member in saved and member not in ("LogScaleFactor", "ScaleFactor"):
                    try:
                        setattr(plot, member, saved[member])
                    except Exception:
                        done = False
                        if member == "PlotType" and isinstance(saved[member], str):
                            try:
                                plot.PlotType = re.sub(r"\s*\(\d+\)$", "", saved[member]).lower().replace(" ", "")
                                done = True
                            except Exception:
                                pass
                        if not done:
                            not_restored.append(member)
            if zoomed or "ScaleFactor" in saved:
                _render_now(plot)  # let the redraw from zooming back finish: it rescales a structure diagram
            for member in ("LogScaleFactor", "ScaleFactor"):  # last, and read back
                if member in saved:
                    try:
                        setattr(plot, member, saved[member])
                        if member == "ScaleFactor" and not staging_same(plot.ScaleFactor.value, saved[member]):
                            _render_now(plot)
                            setattr(plot, member, saved[member])
                        if member == "ScaleFactor" and not staging_same(plot.ScaleFactor.value, saved[member]):
                            not_restored.append(member)
                    except Exception:
                        not_restored.append(member)
            if out is not None and not_restored:
                out["not_restored"] = not_restored
                out["restore_note"] = "These plot settings could not be put back; the plot keeps the export's."


def register(s):
    s.register("list_plots", list_plots, READ)
    s.register("create_plot", create_plot, WRITE)
    s.register("export_plot", export_plot, WRITE)
