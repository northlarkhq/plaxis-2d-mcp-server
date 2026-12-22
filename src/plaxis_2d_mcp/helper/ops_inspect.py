"""Reading the model: phases, materials, objects, any property, at any phase."""

import re

from .errors import HelperError
from .session import READ
from . import values as v

# PLAXIS's default geometry names (Line_3, Polygon_2, Point_7) carry one number; their staged pieces a second one
# (Line_3_1). A user-named line (Exc_OE) gets pieces Exc_OE_1.
_DEFAULT_GEOMETRY = re.compile(r"^(Line|Polygon|Point|Soil|BoundaryLine)_\d+$")
_PIECE_NAME = re.compile(r"^(.+?)_(\d+)$")


def piece_base(name):
    """The geometry name a staged-construction piece name belongs to (Line_3_1 -> Line_3, Exc_OE_1 -> Exc_OE), or
    None for a name that is not a piece's."""

    if not name or _DEFAULT_GEOMETRY.match(name):
        return None
    match = _PIECE_NAME.match(name)
    return match.group(1) if match else None

# kind -> PLAXIS collections holding it (anchors and embedded beams come in two collections each)
COLLECTIONS = {
    "point": ("Points",),
    "line": ("Lines",),
    "polygon": ("Polygons",),
    "borehole": ("Boreholes",),
    "soil_layer": ("Soillayers",),
    "soil": ("Soils",),
    "plate": ("Plates",),
    "geogrid": ("Geogrids",),
    "anchor": ("NodeToNodeAnchors", "FixedEndAnchors"),
    "embedded_beam": ("EmbeddedBeamRows", "EmbeddedBeams"),
    "interface": ("Interfaces",),
    "line_load": ("LineLoads",),
    "point_load": ("PointLoads",),
    "flow_bc": ("GroundwaterFlowBCs",),
    "line_displacement": ("LineDisplacements",),
    "line_contraction": ("LineContractions",),
    "water_level": ("UserWaterLevels", "BoreholeWaterLevels"),  # WaterLevels holds only these two groups
}
STAGED_HINT = ("Active", "Material", "Conditions", "Behaviour", "Href", "LoadFactorLabel")
_PHASE_STATUS = {0: "not calculated", 1: "calculated", 2: "failed"}


def _items(g, collections):
    for collection in collections:
        try:
            items = list(getattr(g, collection))
        except Exception:
            continue
        for index, item in enumerate(items):
            yield collection, index, item


def soil_water(g):
    """(index, soil cluster, its water conditions) for every cluster. Water conditions are not a collection: each
    cluster holds its own (soil.WaterConditions). Their names usually follow the cluster's (Soil_a_b ->
    WaterConditions_a_b) but not always: a polygon merged into a layer gives Soil_2_Soil_8_1 with
    WaterConditions_2_WaterConditions_8_1, so the name is only a fallback."""

    for index, soil in enumerate(list(v.get(g, "Soils") or [])):
        water = None
        try:
            water = soil.WaterConditions
        except Exception:
            water = None
        if water is None:
            name = v.name_of(soil) or ""
            if name.startswith("Soil_"):
                try:
                    water = getattr(g, "WaterConditions_" + name[len("Soil_"):])
                except Exception:
                    water = None
        if water is not None:
            yield index, soil, water


def water_conditions(g):
    for index, _soil, water in soil_water(g):
        yield "Soils->WaterConditions", index, water


def objects_of(g, kind):
    if kind == "water_conditions":
        return list(water_conditions(g))
    if kind not in COLLECTIONS:
        raise HelperError("INVALID_ARGUMENT", "Unknown kind %r; use one of %s, water_conditions."
                          % (kind, ", ".join(sorted(COLLECTIONS))))
    return list(_items(g, COLLECTIONS[kind]))


def bounding_box(obj):
    """{xmin, xmax, ymin, ymax}. PLAXIS 2024 gives an object with xMin..yMax; older builds a text."""

    box = v.get(obj, "BoundingBox")
    if box is None:
        for parent_name in ("Parent", "CutObject"):
            parent = v.get(obj, parent_name)
            if parent is not None and not isinstance(parent, (str, int, float, bool)):
                box = v.get(parent, "BoundingBox")
                if box is not None:
                    break
    if box is None:
        x, y = v.get(obj, "x"), v.get(obj, "y")
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            return {"xmin": float(x), "xmax": float(x), "ymin": float(y), "ymax": float(y)}
        return None
    if isinstance(box, str):
        numbers = [float(n) for n in __import__("re").findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", box)]
        if len(numbers) >= 4:
            return {"xmin": numbers[0], "ymin": numbers[1], "xmax": numbers[-2], "ymax": numbers[-1]}
        return None
    parts = getattr(box, "value", None) if not isinstance(box, (list, tuple)) else box
    if isinstance(parts, (list, tuple)):
        # a name standing for several objects (a tunnel in staged construction: its cut polycurves) reads a list
        boxes = [b for b in (_one_box(part) for part in parts) if b]
        if not boxes:
            return None
        return {"xmin": min(b["xmin"] for b in boxes), "xmax": max(b["xmax"] for b in boxes),
                "ymin": min(b["ymin"] for b in boxes), "ymax": max(b["ymax"] for b in boxes)}
    return _one_box(box)


def _one_box(box):
    out = {}
    for key, name in (("xmin", "xMin"), ("xmax", "xMax"), ("ymin", "yMin"), ("ymax", "yMax")):
        value = v.get(box, name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        out[key] = float(value)
    return out


def _within(box, x_range, y_range, mode):
    if not x_range and not y_range:
        return True
    if not box:
        return False
    tolerance = 1e-3
    for (lo, hi), (bmin, bmax) in ((x_range or (None, None), (box["xmin"], box["xmax"])),
                                   (y_range or (None, None), (box["ymin"], box["ymax"]))):
        if lo is None:
            continue
        lo, hi = min(lo, hi), max(lo, hi)
        if mode == "inside" and (bmin < lo - tolerance or bmax > hi + tolerance):
            return False
        if mode == "intersects" and (bmax < lo - tolerance or bmin > hi + tolerance):
            return False
    return True


def find_phase(g, name):
    if isinstance(name, int):
        try:
            return list(g.Phases)[name]
        except Exception:
            raise HelperError("NOT_FOUND", "There is no phase number %d in the list." % name)
    try:
        return getattr(g, name)
    except Exception:
        pass
    for phase in list(g.Phases):
        if v.name_of(phase) == name or v.plain(v.get(phase, "Identification")) == name:
            return phase
    raise HelperError("NOT_FOUND", "No phase %r. list_phases shows the names." % name)


def list_phases(s, args):
    phases = []
    for index, phase in enumerate(list(s.g.Phases)):
        row = {"index": index, "name": v.name_of(phase), "identification": v.plain(v.get(phase, "Identification")),
               "number": v.plain(v.get(phase, "Number"))}
        if s.program == "input":
            parent = v.get(phase, "PreviousPhase")
            code = v.plain(v.get(phase, "CalculationResult"))
            row.update({"previous_phase": v.name_of(parent), "calculation_result": code,
                        "status": _PHASE_STATUS.get(code, code),
                        "should_calculate": v.plain(v.get(phase, "ShouldCalculate"))})
            approach = v.get(phase, "DesignApproach")
            if approach is not None:
                row["design_approach"] = v.name_of(approach)
        else:
            try:
                steps = len(phase.Steps)
            except Exception:
                steps = None
            row.update({"step_count": steps, "has_results": bool(steps)})
            settings = v.get(phase, "InputSettings")
            if settings is not None:
                approach = v.plain(v.get(settings, "DesignApproachID"))
                if approach:
                    row["design_approach"] = approach
        phases.append(row)
    out = {"count": len(phases), "phases": phases}
    if s.program == "output":
        out["note"] = ("PLAXIS Output does not expose a phase's parent or calculation status; use target \"input\" "
                       "for the phase chain.")
    return out


def list_materials(s, args):
    rows = []
    for material in list(v.get(s.g, "Materials") or []):
        row = {"name": v.name_of(material), "identification": v.plain(v.get(material, "Identification")),
               "type": v.plain(v.get(material, "TypeName"))}
        for key, name in (("model", "SoilModel"), ("drainage", "DrainageType")):
            value = v.shown(material, name)
            if value is not None:
                row[key] = value
        rows.append(row)
    return {"count": len(rows), "materials": rows}


def inspect(s, args):
    path = args.get("path") or ""
    target = s.g if not path else v.resolve(s.g, path)
    out = v.describe(target, limit=int(args.get("limit") or 80))
    if path and out["ref"] is None and (v.is_staged(target) or set(out["properties"]) <= {"value"}):
        # the path ends at a property (e.g. "GWFlowBaseBC_3.h_start"), not at an object
        out = v.describe_value(target)
    out["path"] = path or "(the model)"
    return out


def list_members(s, args):
    path = args.get("path") or ""
    target = s.g if not path else v.resolve(s.g, path)
    if not path:  # the model: thousands of objects; its members split by case as PLAXIS names them
        names = v.members(target)
        return {"path": "(the model)", "properties": [n for n in names if n[:1].isupper()],
                "commands": [n for n in names if n[:1].islower()]}
    properties, commands, staged = v.split_members(target)
    out = {"path": path, "properties": properties, "commands": commands}
    if staged:
        out["staged"] = staged
        out["staged_note"] = v.STAGED_NOTE
    return out


def read_values(s, args):
    """Several properties of several objects, optionally at one or more phases (staged values)."""

    paths = args.get("paths") or []
    properties = args.get("properties") or []
    phase_names = args.get("phases") or []
    if not paths or not properties:
        raise HelperError("INVALID_ARGUMENT", "paths and properties are both required.")
    phases = [find_phase(s.g, p) for p in phase_names]
    rows, staged = [], False
    for path in paths:
        row = {"path": path}
        try:
            obj = v.resolve(s.g, path)
        except HelperError as exc:
            row["error"] = exc.message
            rows.append(row)
            continue
        values = {}
        for prop in properties:
            try:
                if phases:
                    values[prop] = [v.staged_value(obj, prop, ph) for ph in phases]
                    if any(isinstance(x, list) for x in values[prop]):
                        # a feature's own name reads one value per staged piece: label them
                        from .ops_edit import _pieces
                        pieces = _pieces(s.g, obj)
                        if pieces:
                            values[prop] = {v.name_of(p): [v.staged_value(p, prop, ph) for ph in phases]
                                            for p in pieces}
                else:
                    target = v.resolve(obj, prop, base=path)
                    if v.is_staged(target):  # its value without a phase is no phase's value (e.g. Active)
                        values[prop] = {"staged": True}
                        staged = True
                    else:
                        values[prop] = v.plain(target)
            except HelperError as exc:
                values[prop] = {"error": exc.message}
        if phases:
            unused = _not_used(obj, properties, phases)
            if unused:
                row["not_used"] = unused
        row["values"] = values
        rows.append(row)
    out = {"properties": properties, "rows": rows}
    if staged:
        out["staged_note"] = ("{\"staged\": true}: the property has a value per phase; read it again with phases=[...]. "
                              "PLAXIS's value without a phase is not any phase's value, so it is not shown.")
    if phases:
        out["phases"] = [v.name_of(p) for p in phases]
        out["note"] = ("A null staged value is not set in that phase: PLAXIS uses the value of the phase's "
                       "PreviousPhase.")
    return out


def _not_used(obj, properties, phases):
    """{phase: [properties]} that the object's Behaviour/Conditions/Distribution in that phase does not use (e.g.
    Pref of water conditions on Global level): PLAXIS keeps old values in them."""

    from . import staging
    out = {}
    below = {}
    for prop in properties:
        if "." in prop:  # "WaterConditions.Pref" of a soil cluster: judged on the object it belongs to
            below.setdefault(prop.rsplit(".", 1)[0], []).append(prop.rsplit(".", 1)[1])
    for path, names in below.items():
        try:
            owner = v.resolve(obj, path)
        except HelperError:
            continue
        for name, unused in _not_used(owner, names, phases).items():
            out.setdefault(name, []).extend("%s.%s" % (path, n) for n in unused)
    kind = staging.kind_of(obj)
    if kind is None:
        return out
    for phase in phases:
        try:
            mode = staging.mode_at(kind, obj, phase)
        except HelperError:
            continue
        names = [p for p in properties if not staging.governs(kind, p) and not staging.used(kind, p, mode)
                 and v.member(obj, p)[0]]
        if names:
            out.setdefault(v.name_of(phase), []).extend(names)
    return out


def list_objects(s, args):
    kind = args.get("kind")
    phase = find_phase(s.g, args["phase"]) if args.get("phase") is not None else None
    x_range, y_range = args.get("x_range"), args.get("y_range")
    mode = args.get("mode") or "inside"
    offset, limit = int(args.get("offset") or 0), int(args.get("limit") or 200)
    compact = bool(args.get("compact"))
    rows, parents = [], {}
    windowed = bool(x_range or y_range)

    owners = {v.name_of(water): soil for _, soil, water in soil_water(s.g)} if kind == "water_conditions" else {}

    def box_of(item):
        if kind == "water_conditions":  # no geometry of their own: the soil cluster they belong to
            soil = owners.get(v.name_of(item))
            try:
                return bounding_box(soil) if soil is not None else None
            except Exception:
                return None
        return bounding_box(item)

    for collection, index, item in objects_of(s.g, kind):
        box = box_of(item) if windowed else None  # without a window, boxes only for the page shown
        if windowed and not _within(box, x_range, y_range, mode):
            continue
        rows.append((collection, index, item, box))
    page = [(c, i, item, box if (windowed or compact) else box_of(item))
            for c, i, item, box in rows[offset: offset + limit]]
    objects = []
    for collection, index, item, box in page:
        entry = {"name": v.name_of(item)}
        if kind == "water_conditions" and owners.get(entry["name"]) is not None:
            entry["soil"] = v.name_of(owners[entry["name"]])  # the cluster it belongs to (names need not match)
        if not compact:
            entry["collection"] = collection
            ident = v.plain(v.get(item, "Identification"))
            if ident and ident != entry["name"]:
                entry["identification"] = ident
        if box and not compact:
            entry["bbox"] = box
        if phase is not None:
            entry.update(staged_entry(kind, item, phase, parents))
        elif not compact:
            material = v.get(item, "Material")
            if material is not None:
                entry["material"] = v.plain(material)
        objects.append(entry)
    more = offset + len(objects) < len(rows)
    out = {"kind": kind, "count": len(rows), "offset": offset, "returned": len(objects), "objects": objects,
           "next_offset": offset + len(objects) if more else None}
    if phase is not None:
        out["phase"] = v.name_of(phase)
        out["note"] = ("Staged values set in this phase; null = not set here, PLAXIS uses the PreviousPhase's value "
                       "(calculated phases usually hold explicit values, so nulls are rare there). Values the "
                       "object's Behaviour or Distribution does not use are left out.")
        if kind == "water_conditions":
            out["water_note"] = ("Active here is the water conditions' own Active, not the soil cluster's: an active "
                                 "backfill cluster can have an inactive Dry water condition. Use "
                                 "list_objects(kind=\"soil\", phase=...) for the clusters' Active.")
        if kind == "flow_bc":
            out["flow_note"] = ("start/end give the segment's start and end points: h_start applies at start, "
                                "h_end at end (Distribution \"Start/end values\").")
    if kind in ("line", "polygon") and any(piece_base(o["name"]) for o in objects):
        out["pieces_note"] = ("Names ending in _1, _2 ... (e.g. Line_3_1) are the pieces PLAXIS makes in mesh and "
                              "staged construction modes. Geometry commands (move, delete ...) need the geometry "
                              "names: set_mode(\"structures\") and list again.")
    if kind == "flow_bc":
        out["flow_bc_note"] = ("PLAXIS makes a flow boundary (GWFlowBaseBC_n) on every geometry line segment, inside "
                               "the model too; they do nothing until made active in a phase (activating a line "
                               "activates the one on it, as seepage). The model's outer boundaries are set "
                               "separately (GroundwaterFlow BoundaryXMin/XMax/YMin/YMax per phase); an active flow "
                               "boundary on an outer line takes precedence there.")
    if not rows:
        out["note"] = ("None found. Some collections exist only in certain modes (e.g. boreholes in soil mode) "
                       "or once the model has such an object.")
    return out


def staged_entry(kind, item, phase, parents):
    """The staged values list_objects shows for one object at one phase: the staging catalogue's values for kinds
    it covers (only those the object's Behaviour/Distribution uses), else the common ones; flow boundaries that use
    values also get their segment's start and end points."""

    from . import staging  # late import: staging imports this module
    out = {}
    props = staging.props_for_kind(kind)
    catalogued = staging.props_of(item, props) if props is not None else []
    for prop in STAGED_HINT:
        if prop not in catalogued and (props is None or prop not in [p.rstrip("?") for p in props]) and \
                v.member(item, prop)[0]:
            try:
                out[prop] = v.staged_value(item, prop, phase)
            except HelperError:
                pass
    mode = {}
    for prop in catalogued:
        governing = staging.governs(kind, prop)
        if not governing and not staging.used(kind, prop, mode):
            continue
        try:
            value = staging.cell(item, prop, phase)[0]
        except HelperError:
            continue
        out[prop] = value
        if governing:
            mode[prop] = value if value is not None else staging.effective(item, prop, phase, parents)[0]
    if kind == "flow_bc" and staging.uses_values(mode):
        for end in ("start", "end"):
            point = {}
            for axis in ("x", "y"):
                try:
                    point[axis] = staging.cell(item, "%s_%s" % (axis, end), phase)[0]
                except HelperError:
                    point = None
                    break
            if point:
                out[end] = point
    return out


def register(s):
    for name, func in (("list_phases", list_phases), ("list_materials", list_materials), ("inspect", inspect),
                       ("list_members", list_members), ("read_values", read_values),
                       ("list_objects", list_objects)):
        s.register(name, func, READ)
