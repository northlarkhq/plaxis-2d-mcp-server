"""The water part of the phase chain check: soil clusters and Head boundaries that do not fit a phase's excavation.

Everything is worked out along x (PLAXIS 2D's section), cut at every soil edge and boundary end, so that a level dug in
steps (berms, benches) is judged piece by piece."""

from . import staging
from . import values as v

NOTE = (
    "Checked for: active_dry_clusters (active soil clusters whose water conditions are Dry, with their extent: Dry "
    "is right only above the phase's water level or excavation head; an active cluster at or below it should be "
    "Global level or Head). A phase that takes its pore pressures from the previous phase still uses Dry on active "
    "clusters: it lists those set Dry in it. In "
    "phases that calculate pore pressures also: excavated_clusters_not_dry (dug clusters that still hold water). In "
    "phases that calculate groundwater flow also: head_not_at_segment_level (active horizontal "
    "Head boundaries whose head, at either end, is not their own level, or that have an increment, which is not "
    "worked out: right for an excavation surface only when the head equals the excavation level, so check each one; "
    "a water table below the ground surface is a valid reason); head_inside_active_soil (active horizontal Head "
    "boundaries with active soil on more than half of them: usually a level's boundary switched on before it is "
    "dug). The open excavation surfaces are checked for: no_head_at_excavation_level (no active Head boundary on the "
    "surface), head_covers_part_of_excavation (a Head boundary on only part of it) and head_above_excavation_level "
    "(active Head boundaries over it at a higher level, e.g. the previous excavation surface's boundary left on). "
    "Surfaces dug in an earlier phase (dug_earlier) are left out of the first two under a "
    "slab or on refilled soil. Soil dug under active soil (a tunnel) is not an open excavation and is left out; "
    "sloping and vertical boundaries and surfaces are not judged. The values these checks need are read even when "
    "kinds leaves their kind out. The details are in each phase's entry.")
PLACED_NOTE = ("Soil switched on Dry in this phase (backfill): it has no pore pressure until a phase calculates it. Right "
               "above the water level; at or below it, check that it is meant. Not counted in water_check.")
# what the check reads of each kind, also when the kinds filter leaves the kind out
PROPS = {"soil": ("Active",), "water_conditions": ("Conditions",),
         "flow_bc": ("Active", "Behaviour", "Distribution", "Href", "Hinc", "h_start", "h_end")}
_SLAB = 0.6  # a horizontal plate this close to an excavation surface (a slab's centreline) covers it
_TOLERANCE = 0.01
_PROBE = 0.05  # how far above or below a level the soil there is looked up
_COVERED = 0.95  # a head boundary on less of an excavation surface than this is reported as partial


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def pore_type(phase):
    return str(v.shown(phase, "PorePresCalcType") or "").replace(" ", "").lower()


def calculates_flow(phase):
    text = pore_type(phase)
    return "steady" in text or "transient" in text


def outline(item, box):
    """The corner points of a soil cluster's polygon, or None when it is its bounding box (or cannot be told).

    PLAXIS gives each edge only as a bounding box: the corners are the points that consecutive edges share. The area
    they enclose must match PLAXIS's own, else (arcs, holes) the bounding box is used."""

    from .ops_inspect import bounding_box
    parent = v.get(item, "Parent")
    area = v.get(parent, "Area") if parent is not None else None
    full = (box["xmax"] - box["xmin"]) * (box["ymax"] - box["ymin"])
    if not number(area) or abs(area - full) <= 0.002 * full:
        return None
    try:
        edges = [bounding_box(edge) for edge in list(parent.Geometry.Segments)]
    except Exception:
        return None
    if len(edges) < 3 or None in edges:
        return None
    points = []
    for before, edge in zip(edges[-1:] + edges[:-1], edges):
        shared = [(x, y) for x in {edge["xmin"], edge["xmax"]} for y in {edge["ymin"], edge["ymax"]}
                  if min(abs(x - before["xmin"]), abs(x - before["xmax"])) <= 1e-6
                  and min(abs(y - before["ymin"]), abs(y - before["ymax"])) <= 1e-6]
        if len(shared) != 1:
            return None
        points.append(shared[0])
    doubled = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    return points if abs(abs(doubled) / 2.0 - area) <= 0.01 * area else None


def _inside(points, x, y):
    found = False
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            found = not found
    return found


def _length(spans):
    return sum(b - a for a, b in spans)


def _joined(spans):
    """Touching intervals as one, rounded for the reply."""

    out = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] <= 1e-6:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [[round(a, 4), round(b, 4)] for a, b in out]


def build(g, cells, value, by_name, parent_of):
    """check(phase name) -> {finding: details} for one phase.

    cells: [(kind, object, property)]; value(phase name, cell index): the value that applies there."""

    from .ops_inspect import soil_water, bounding_box
    soil_cell, water_cell, flow = {}, {}, {}
    for index, (kind, item, prop) in enumerate(cells):
        if kind == "soil" and prop == "Active":
            soil_cell[v.name_of(item)] = (item, index)
        elif kind == "water_conditions" and prop == "Conditions":
            water_cell[v.name_of(item)] = index
        elif kind == "flow_bc" and prop in PROPS["flow_bc"]:
            flow.setdefault(v.name_of(item), [item, {}])[1][prop] = index
    pairs = []
    if soil_cell and water_cell:
        pairs = [(v.name_of(soil), soil_cell[v.name_of(soil)][1], water_cell[v.name_of(water)])
                 for _, soil, water in soil_water(g)
                 if v.name_of(soil) in soil_cell and v.name_of(water) in water_cell]
    shapes, segments = {}, {}

    def soils():
        """[(name, Active cell, box, outline or None)], smallest box first: where boxes nest (a tunnel in a layer)
        the smallest one holding a point is the soil there."""

        if not shapes:
            rows = []
            for name, (item, index) in soil_cell.items():
                try:
                    box = bounding_box(item)
                except Exception:
                    box = None
                if box:
                    rows.append((name, index, box, outline(item, box)))
            rows.sort(key=lambda r: (r[2]["xmax"] - r[2]["xmin"]) * (r[2]["ymax"] - r[2]["ymin"]))
            shapes["rows"] = rows
        return shapes["rows"]

    def box_of(name):
        return next((box for n, _, box, _ in soils() if n == name), {})

    def soil_at(x, y):
        """(name, Active cell) of the soil cluster at a point, or None outside every cluster."""

        for name, index, box, points in soils():
            if box["xmin"] <= x <= box["xmax"] and box["ymin"] <= y <= box["ymax"] and \
                    (points is None or _inside(points, x, y)):
                return name, index
        return None

    def active_at(phase, x, y):
        """True/False for an active/inactive cluster at the point, None where there is no cluster."""

        found = soil_at(x, y)
        return None if found is None else value(phase, found[1]) is True

    def segment(name, item, phase):
        if name not in segments:
            try:
                segments[name] = tuple(staging.effective(item, end, by_name[phase])[0]
                                       for end in ("x_start", "x_end", "y_start", "y_end"))
            except Exception:
                segments[name] = (None,)
        return segments[name]

    def end_heads(phase, idx):
        """(head at the start, head at the end) of a boundary; (None, None) when it has an increment or is unknown."""

        get = lambda prop: value(phase, idx[prop]) if prop in idx else None
        distribution = staging._norm(get("Distribution"))
        if "start" in distribution:
            heads = get("h_start"), get("h_end")
        elif "incr" in distribution:
            heads = (get("Href"),) * 2 if number(get("Hinc")) and abs(get("Hinc")) <= 1e-12 else (None, None)
        else:
            heads = (get("Href"),) * 2 if "uniform" in distribution else (None, None)
        return heads if number(heads[0]) and number(heads[1]) else (None, None)

    def shown_head(heads):
        return heads[0] if heads[0] == heads[1] else list(heads)

    def horizontal(phase, behaviour):
        """[{flow_bc, y, x: (from, to), heads: (start, end)}] for the active horizontal boundaries with this Behaviour."""

        out = []
        for name, (item, idx) in flow.items():
            if "Active" not in idx or "Behaviour" not in idx or value(phase, idx["Active"]) is not True or \
                    not staging.same(value(phase, idx["Behaviour"]), behaviour):
                continue
            ends = segment(name, item, phase)
            if not all(number(c) for c in ends) or abs(ends[2] - ends[3]) > 1e-6 or abs(ends[0] - ends[1]) < 1e-6:
                continue
            out.append({"flow_bc": name, "y": ends[2], "x": (min(ends[:2]), max(ends[:2])),
                        "heads": end_heads(phase, idx) if behaviour == "head" else (None, None)})
        return out

    def cut(start, end, levels, more=()):
        """The x intervals between start and end, cut wherever a soil edge, or one of more, lies: at the given
        levels each interval is then wholly one cluster."""

        xs = {start, end}
        xs.update(more)
        for _, _, box, points in soils():
            xs.update((box["xmin"], box["xmax"]))
            for (x1, y1), (x2, y2) in zip(points or [], (points or [])[1:] + (points or [])[:1]):
                xs.add(x1)
                xs.update(x1 + (y - y1) * (x2 - x1) / (y2 - y1) for y in levels if (y1 > y) != (y2 > y))
        xs = sorted(x for x in xs if start <= x <= end)
        return [(a, b) for a, b in zip(xs, xs[1:]) if b - a > 1e-6]

    def open_above(phase, x, level):
        """Whether no active soil lies above a level at x (an open cut, not a tunnel)."""

        for _, _, box, _ in soils():
            if box["xmin"] <= x <= box["xmax"] and box["ymax"] > level + _PROBE:
                y = (max(box["ymin"], level) + box["ymax"]) / 2.0
                if active_at(phase, x, y) is True:
                    return False
        return True

    def surfaces(phase, dug, heads):
        """[(level, clusters, [x intervals])]: the open, level bottoms of the dug clusters: the cluster right above
        is dug, the one right below is not (or there is none)."""

        levels, reach = [], []
        for name, _, box, points in soils():
            if name in dug:
                reach += [box["xmin"], box["xmax"]]
                levels.append(box["ymin"])
                levels += [a[1] for a, b in zip(points or [], (points or [])[1:] + (points or [])[:1])
                           if abs(a[1] - b[1]) <= 1e-6]
        out, done = [], []
        for level in sorted(levels):
            if any(abs(level - other) <= _TOLERANCE for other in done):
                continue
            done.append(level)
            found, names = [], []
            for a, b in cut(min(reach), max(reach), (level - _PROBE, level + _PROBE), [x for h in heads for x in h["x"]]):
                x = (a + b) / 2.0
                above = soil_at(x, level + _PROBE)
                if above and above[0] in dug and active_at(phase, x, level - _PROBE) is not False and \
                        open_above(phase, x, level):
                    found.append((a, b))
                    if above[0] not in names:
                        names.append(above[0])
            if _length(found) > _TOLERANCE:
                out.append((level, names, found))
        return out

    def covered(spans, by):
        """The part of spans under any of the boundaries in by (spans are already cut at their ends)."""

        return [s for s in spans if any(h["x"][0] <= (s[0] + s[1]) / 2.0 <= h["x"][1] for h in by)]

    def before(name):
        """The phases before this one in its chain, the nearest first."""

        out, walk = [], parent_of.get(name)
        while walk and walk not in out:
            out.append(walk)
            walk = parent_of.get(walk)
        return out

    def dug_out(name):
        """{cluster: whether it is dug in this phase itself}, for the clusters inactive in this phase and active in an
        earlier one."""

        earlier = before(name)
        return dict((soil, value(earlier[0], i) is True) for soil, (_, i) in soil_cell.items()
                    if value(name, i) is False and any(value(p, i) is True for p in earlier))

    def slabs(name):
        """[(from, to, level)] of the active horizontal plates."""

        out = []
        for plate in list(v.get(g, "Plates") or []):
            try:
                box = bounding_box(plate)
                if box and box["ymax"] - box["ymin"] <= 1e-6 and \
                        staging.effective(plate, "Active", by_name[name])[0] is True:
                    out.append((box["xmin"], box["xmax"], box["ymin"]))
            except Exception:
                continue
        return out

    def excavation(name, heads, dug, found):
        seepage = horizontal(name, "seepage")
        earlier, plates = before(name), None
        missing, partial, above = [], [], {}
        for level, clusters, spans in surfaces(name, dug, heads + seepage):
            for h in heads:
                over = covered(spans, [h]) if h["y"] > level + _TOLERANCE and h["flow_bc"] not in above else []
                if any(active_at(name, (a + b) / 2.0, h["y"] - _PROBE) is not True for a, b in over):
                    above[h["flow_bc"]] = {"flow_bc": h["flow_bc"], "segment_y": h["y"], "x": list(h["x"]),
                                           "head": shown_head(h["heads"]), "above_level": level}
            fresh = any(dug[soil] for soil in clusters)
            if not fresh:  # dug and drained earlier: a slab or fill placed on it since takes the head's place
                plates = slabs(name) if plates is None else plates
                kept = []
                for a, b in spans:
                    x = (a + b) / 2.0
                    under = soil_at(x, level - _PROBE)
                    refilled = under and any(value(p, under[1]) is False for p in earlier)
                    if not refilled and not any(x1 <= x <= x2 and abs(y - level) <= _SLAB for x1, x2, y in plates):
                        kept.append((a, b))
                spans = kept
                if _length(spans) <= _TOLERANCE:
                    continue
            here = [h for h in heads if abs(h["y"] - level) <= _TOLERANCE]
            with_head = covered(spans, here)
            entry = {"level": level, "excavated": clusters}
            if not fresh:
                entry["dug_earlier"] = True
            share = _length(with_head) / _length(spans)
            bare = [s for s in spans if s not in with_head]
            drains = [h["flow_bc"] for h in seepage if abs(h["y"] - level) <= _TOLERANCE and covered(bare, [h])]
            if drains:
                entry["seepage_boundaries"] = drains
            if not with_head:
                missing.append(dict(entry, x=_joined(spans)))
            elif share < _COVERED:
                partial.append(dict(entry, covered_fraction=round(share, 3), x_without_head=_joined(bare),
                                    boundaries=[h["flow_bc"] for h in here if covered(spans, [h])]))
        drained = " seepage_boundaries: active Seepage boundaries there, which drain the surface without a head."
        if missing:
            found["no_head_at_excavation_level"] = {
                "levels": missing,
                "note": "No active Head boundary on these excavation surfaces: they get no head in this phase's flow "
                        "calculation.%s" % (drained if any("seepage_boundaries" in m for m in missing) else "")}
        if partial:
            found["head_covers_part_of_excavation"] = {
                "levels": partial,
                "note": "Active Head boundaries cover only part of these excavation surfaces: check that "
                        "x_without_head gets a head (a boundary switched off, or one missing).%s" % (drained if any(
                            "seepage_boundaries" in p for p in partial) else "")}
        if above:
            found["head_above_excavation_level"] = {
                "boundaries": list(above.values()),
                "note": "Active Head boundaries above this phase's excavation surface, over it: usually the previous "
                        "excavation surface's boundary left switched on. Switch it off unless it is meant to act "
                        "here."}

    def dry_clusters(name):
        dry = []
        for soil, si, wi in pairs:
            if value(name, si) is True and staging.same(value(name, wi), "dry"):
                box = box_of(soil)
                dry.append({"soil": soil, "y": [box.get("ymin"), box.get("ymax")],
                            "x": [box.get("xmin"), box.get("xmax")]})
        return dry

    def check(name):
        found = {}
        dry = dry_clusters(name)
        previous_pressures = v.get(by_name[name], "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS
        if previous_pressures and dry and parent_of.get(name):
            known = [d["soil"] for d in dry_clusters(parent_of[name])]
            dry = [d for d in dry if d["soil"] not in known]
            placed = [d for d in dry if value(parent_of[name], soil_cell[d["soil"]][1]) is False]
            if placed:
                dry = [d for d in dry if d not in placed]
                found["placed_dry"] = {"soils": placed, "note": PLACED_NOTE}
        if dry:
            found["active_dry_clusters"] = dry
        if previous_pressures:
            return found
        dug = dug_out(name)
        wet = [soil for soil, _, wi in pairs if soil in dug and value(name, wi) is not None and
               not staging.same(value(name, wi), "dry")]
        if wet:
            found["excavated_clusters_not_dry"] = {
                "soils": wet, "note": "Dug clusters whose water conditions are not Dry: the pit keeps its water there. "
                                      "Set them Dry unless the excavation is meant to be flooded."}
        if not calculates_flow(by_name[name]):
            return found  # a phreatic phase does not use the flow boundaries
        heads = horizontal(name, "head")
        off = []
        for h in heads:
            if None in h["heads"]:
                off.append({"flow_bc": h["flow_bc"], "head": None, "segment_y": h["y"], "x": list(h["x"]),
                            "distribution": value(name, flow[h["flow_bc"]][1]["Distribution"])
                            if "Distribution" in flow[h["flow_bc"]][1] else None, "judge_by_hand": True})
            elif any(abs(head - h["y"]) > _TOLERANCE for head in h["heads"]):
                off.append({"flow_bc": h["flow_bc"], "head": shown_head(h["heads"]), "segment_y": h["y"],
                            "x": list(h["x"])})
        if off:
            found["head_not_at_segment_level"] = off
        buried = []
        for h in heads:
            spans = cut(h["x"][0], h["x"][1], (h["y"] - _PROBE, h["y"] + _PROBE))
            # with no cluster below, the boundary is the model's base (e.g. a head in an aquifer under it)
            under = [s for s in spans if active_at(name, (s[0] + s[1]) / 2.0, h["y"] + _PROBE) is True
                     and active_at(name, (s[0] + s[1]) / 2.0, h["y"] - _PROBE) is not None]
            if spans and _length(under) > 0.5 * _length(spans):
                buried.append({"flow_bc": h["flow_bc"], "segment_y": h["y"], "head": shown_head(h["heads"]),
                               "x": list(h["x"]), "under_active_soil": round(_length(under) / _length(spans), 3)})
        if buried:
            found["head_inside_active_soil"] = {
                "boundaries": buried,
                "note": "Active Head boundaries with active soil on them: a head inside the ground, usually an "
                        "excavation level's boundary switched on before that level is dug, or left on under backfill. "
                        "Switch it on only once the soil above it is dug, unless the head is meant (e.g. a pumped "
                        "layer)."}
        if dug:
            excavation(name, heads, dug, found)
        return found

    return check
