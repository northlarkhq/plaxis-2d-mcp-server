"""Checks in PLAXIS Input: the phase chain (staging against each phase's parent) and the design approaches
(partial factors, their material links, which phases use them, unlabelled loads); material-factor links."""

import json
import os

from .errors import HelperError, from_plaxis
from .session import READ, WRITE
from . import staging
from . import values as v
from .ops_inspect import find_phase

LINKS_KEY = "plaxis_2d_mcp_material_links"
OLDER_LINKS_KEYS = ("plaxis_mcp_material_links",)  # links recorded by earlier tools are shown too
WATER_KINDS = staging.WATER_KINDS


def _require_input(s):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "Checks run in PLAXIS Input (target=\"input\").")


# -- phase chain -----------------------------------------------------------------------------------------

def _tree_order(phases, parent_of):
    """{phase name: position} in depth-first order of the phase tree (each phase right after its parent's line),
    children in list order."""

    names = [v.name_of(p) for p in phases]
    children = {}
    for name in names:
        children.setdefault(parent_of.get(name), []).append(name)
    order, stack = [], [n for n in reversed(children.get(None, []))]
    while stack:
        name = stack.pop()
        if name in order:
            continue
        order.append(name)
        stack.extend(reversed(children.get(name, [])))
    order += [n for n in names if n not in order]
    return dict((n, i) for i, n in enumerate(order))


def _phase_chain(s, args):
    names = args.get("phases") or "all"
    chosen = staging.selection(args.get("kinds"))
    shown = int(args.get("max_differences") or 25)

    def runner(server, g, job):
        phases = list(g.Phases)
        audited = phases[1:] if names == "all" else [find_phase(g, n) for n in names]
        by_name = dict((v.name_of(p), p) for p in phases)
        parent_of = dict((v.name_of(p), v.name_of(v.get(p, "PreviousPhase"))) for p in phases)
        tree = _tree_order(phases, parent_of)
        audited = sorted(audited, key=lambda p: tree.get(v.name_of(p), 1e9))
        cells = []  # (kind, item, prop)
        governed_by = {}  # cell index -> {governing property: its cell index} (same object)
        for kind, collections, props in chosen:
            for item in staging.objects(g, kind, collections):
                governing = {}
                for prop in staging.props_of(item, props):
                    if staging.governs(kind, prop):
                        governing[prop] = len(cells)
                    elif governing:
                        governed_by[len(cells)] = dict(governing)
                    cells.append((kind, item, prop))
        cache, unreadable, applied = {}, {}, {}

        def own(name, index):
            key = (name, index)
            if key not in cache:
                job.check_cancel()
                kind, item, prop = cells[index]
                try:
                    cache[key] = staging.cell(item, prop, by_name[name])[0]
                except HelperError:
                    cache[key] = None
                    unreadable[name] = unreadable.get(name, 0) + 1
            return cache[key]

        def value(name, index):
            """The value that applies: own, else inherited through PreviousPhase (not the phase list order);
            NOT_USED (and not read) when the object's Behaviour/Distribution there does not use it."""
            key = (name, index)
            if key in applied:
                return applied[key]
            governing = governed_by.get(index)
            if governing:
                mode = dict((prop, value(name, i)) for prop, i in governing.items())
                if not staging.used(cells[index][0], cells[index][2], mode):
                    applied[key] = staging.NOT_USED
                    return staging.NOT_USED
            found, walk, seen = None, name, 0
            while walk and seen < 500:
                found = own(walk, index)
                if found is not None:
                    break
                walk, seen = parent_of.get(walk), seen + 1
            applied[key] = found
            return found

        # the audited phases and their parents are read in full; older phases only where a value is inherited
        full = []
        for phase in audited:
            for name in (v.name_of(phase), parent_of.get(v.name_of(phase))):
                if name and name not in full:
                    full.append(name)
        effective = {}
        for position, name in enumerate(full):
            job.current = {"reading": name, "phase": "%d of %d" % (position + 1, len(full)), "values": len(cells)}
            effective[name] = [value(name, i) for i in range(len(cells))]
        own_unset = dict((name, sum(1 for i in range(len(cells)) if (name, i) in cache and cache[(name, i)] is None))
                         for name in full)

        def uses_previous_pressures(name):
            return v.get(by_name[name], "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS

        def water_source(name):
            seen = 0
            while name and uses_previous_pressures(name) and seen < 200:
                name, seen = parent_of.get(name), seen + 1
            return name

        def values_of(name):
            if name not in effective:
                effective[name] = [value(name, i) for i in range(len(cells))]
            return effective[name]

        def diffs(a, b, ignore_water):
            out = []
            first, second = values_of(a), values_of(b)
            for index, (kind, item, prop) in enumerate(cells):
                if ignore_water and kind in WATER_KINDS:
                    continue
                if not staging.same(first[index], second[index]):
                    off = active_of.get(index)
                    if off is not None and first[off] is False and second[off] is False:
                        continue  # flow boundary inactive in both: its Behaviour/Distribution act on nothing
                    out.append(index)
            return out

        active_of = {}  # Behaviour/Distribution cell of a flow boundary -> its Active cell
        _flow_active = dict((v.name_of(item), i) for i, (kind, item, prop) in enumerate(cells)
                            if kind == "flow_bc" and prop == "Active")
        for i, (kind, item, prop) in enumerate(cells):
            if kind == "flow_bc" and prop in ("Behaviour", "Distribution") and v.name_of(item) in _flow_active:
                active_of[i] = _flow_active[v.name_of(item)]

        # active soil clusters whose water conditions are Dry: wrong below the water level or excavation head
        soil_cell, water_cell = {}, {}
        for index, (kind, item, prop) in enumerate(cells):
            if kind == "soil" and prop == "Active":
                soil_cell[v.name_of(item)] = index
            elif kind == "water_conditions" and prop == "Conditions":
                water_cell[v.name_of(item)] = index
        pairs = []
        if soil_cell and water_cell:
            from .ops_inspect import soil_water, bounding_box
            for _, soil, water in soil_water(g):
                if v.name_of(soil) in soil_cell and v.name_of(water) in water_cell:
                    pairs.append((soil, soil_cell[v.name_of(soil)], water_cell[v.name_of(water)]))
        boxes = {}

        def dry_active(name):
            out = []
            for soil, si, wi in pairs:
                if values_of(name)[si] is True and staging.same(values_of(name)[wi], "dry"):
                    key = v.name_of(soil)
                    if key not in boxes:
                        try:
                            boxes[key] = bounding_box(soil)
                        except Exception:
                            boxes[key] = None
                    box = boxes[key] or {}
                    out.append({"soil": key, "y": [box.get("ymin"), box.get("ymax")],
                                "x": [box.get("xmin"), box.get("xmax")]})
            return out

        # horizontal Head boundaries whose head differs from their own level (e.g. an excavation surface left at an
        # old level after its line moved, or set to the wrong level)
        flow_cells = {}
        for index, (kind, item, prop) in enumerate(cells):
            if kind == "flow_bc" and prop in ("Active", "Behaviour", "Distribution", "Href"):
                flow_cells.setdefault(v.name_of(item), [item, {}])[1][prop] = index
        levels = {}

        def head_level(name):
            out = []
            for bc, (item, idx) in flow_cells.items():
                if len(idx) < 4:
                    continue
                current = values_of(name)
                if current[idx["Active"]] is not True or not staging.same(current[idx["Behaviour"]], "head") or \
                        not staging.same(current[idx["Distribution"]], "uniform"):
                    continue
                href = current[idx["Href"]]
                if not isinstance(href, (int, float)):
                    continue
                if bc not in levels:
                    try:
                        ys = [staging.cell(item, end, by_name[name])[0] for end in ("y_start", "y_end")]
                        xs = [staging.cell(item, end, by_name[name])[0] for end in ("x_start", "x_end")]
                        levels[bc] = (ys, xs)
                    except Exception:
                        levels[bc] = None
                if not levels[bc]:
                    continue
                ys, xs = levels[bc]
                if None in ys or abs(ys[0] - ys[1]) > 1e-6 or abs(href - ys[0]) <= 0.01:
                    continue
                out.append({"flow_bc": bc, "Href": href, "segment_y": ys[0], "x": xs})
            return out

        soil_items = {}
        for index, (kind, item, prop) in enumerate(cells):
            if kind == "soil" and prop == "Active":
                soil_items[v.name_of(item)] = (item, index)

        def box_of(name):
            if name not in boxes:
                try:
                    from .ops_inspect import bounding_box as _box
                    boxes[name] = _box(soil_items[name][0])
                except Exception:
                    boxes[name] = None
            return boxes[name] or {}

        def segment(bc, item, phase_name):
            if bc not in levels:
                try:
                    ys = [staging.cell(item, end, by_name[phase_name])[0] for end in ("y_start", "y_end")]
                    xs = [staging.cell(item, end, by_name[phase_name])[0] for end in ("x_start", "x_end")]
                    levels[bc] = (ys, xs)
                except Exception:
                    levels[bc] = None
            return levels[bc]

        def excavation_heads(name, parent):
            """For a steady-state phase that excavates clusters: (no Head boundary at the new level, Head boundaries
            still active above it within the excavated width)."""
            phase = by_name[name]
            if "steady" not in str(v.shown(phase, "PorePresCalcType") or "").lower():
                return None, None
            dug = [s for s, (_, i) in soil_items.items() if values_of(parent)[i] is True and values_of(name)[i] is False]
            dug_boxes = [box_of(s) for s in dug]
            bottoms = [b.get("ymin") for b in dug_boxes if isinstance(b.get("ymin"), (int, float))]
            if not bottoms:
                return None, None
            level = min(bottoms)
            xs_dug = [x for b in dug_boxes for x in (b.get("xmin"), b.get("xmax")) if isinstance(x, (int, float))]
            current = values_of(name)
            at_level, above = False, []
            for bc, (item, idx) in flow_cells.items():
                if "Active" not in idx or "Behaviour" not in idx:
                    continue
                if current[idx["Active"]] is not True or not staging.same(current[idx["Behaviour"]], "head"):
                    continue
                seg = segment(bc, item, name)
                if not seg or None in seg[0]:
                    continue
                ys, xs = seg
                if abs(ys[0] - level) <= 0.01 and abs(ys[1] - level) <= 0.01:
                    at_level = True
                elif xs_dug and None not in xs and min(ys) > level + 0.01 and \
                        min(xs) < max(xs_dug) - 0.01 and max(xs) > min(xs_dug) + 0.01:
                    href = current[idx["Href"]] if "Href" in idx else None
                    above.append({"flow_bc": bc, "segment_y": ys, "x": xs, "Href": href})
            missing = None if at_level else {
                "excavated": dug, "level": level,
                "note": "No active Head boundary on the new excavation level: the excavation surface gets no head "
                        "in this steady-state phase."}
            stale = {"level": level, "boundaries": above,
                     "note": "Active Head boundaries above this phase's excavation level, within the excavated width: "
                             "usually the previous excavation surface's boundary left switched on. Switch it off "
                             "unless it is meant to act here."} if above else None
            return missing, stale

        report, flagged, water_flagged = [], [], []
        for phase in audited:
            name = v.name_of(phase)
            parent = parent_of.get(name)
            row = {"phase": name, "identification": v.plain(v.get(phase, "Identification")), "previous_phase": parent}
            if parent is None or parent not in effective:
                row["note"] = "No previous phase."
                report.append(row)
                continue
            ignore_water = uses_previous_pressures(name)
            found = diffs(parent, name, ignore_water)
            water_from = parent
            if not ignore_water:
                source = water_source(parent)
                if source and source != parent:
                    values_of(source)
                    water_from = source
                    found = [i for i in found if cells[i][0] not in WATER_KINDS] + \
                        [i for i in diffs(source, name, False) if cells[i][0] in WATER_KINDS]
                    row["water_compared_with"] = source
                    row["water_compared_note"] = (
                        "%s takes its pore pressures from the previous phase, so water values (water conditions, flow "
                        "boundaries) are compared with %s, the last phase that calculated them; \"previous\" for "
                        "those is %s's value." % (parent, source, source))
                dry = dry_active(name)
                if dry:
                    row["active_dry_clusters"] = dry
                levels_off = head_level(name)
                if levels_off:
                    row["head_not_at_segment_level"] = levels_off
                missing, stale = excavation_heads(name, parent)
                if missing:
                    row["no_head_at_excavation_level"] = missing
                if stale:
                    row["head_above_excavation_level"] = stale
                if dry or levels_off or missing or stale:
                    water_flagged.append(name)
            else:
                row["water_note"] = "Takes its pore pressures from the previous phase: water values not compared."
            row["inherited"] = own_unset.get(name, 0)
            if unreadable.get(name):
                row["unreadable"] = unreadable[name]
            row["difference_count"] = len(found)
            by_kind = {}
            for i in found:
                by_kind[cells[i][0]] = by_kind.get(cells[i][0], 0) + 1
            row["differences_by_kind"] = by_kind
            try:  # calculation settings that differ from the parent (e.g. PorePresCalcType, Deform.ResetDisplacementsToZero)
                from .ops_edit import settings_differences
                changed = settings_differences(by_name[parent], phase,
                                               skip=("Identification", "Name", "Number", "PreviousPhase",
                                                     "CalculationResult", "ShouldCalculate", "LogInfo"))
                if changed:
                    row["settings_changed"] = [{"setting": c["setting"], "previous": c[parent], "value": c[name]}
                                               for c in changed]
            except Exception:
                pass
            row["differences"] = [{"kind": cells[i][0], "object": v.name_of(cells[i][1]), "property": cells[i][2],
                                   "previous": values_of(water_from if cells[i][0] in WATER_KINDS else parent)[i],
                                   "value": values_of(name)[i]}
                                  for i in found[:shown]]
            if len(found) > shown:
                row["differences_shown"] = "%d of %d (max_differences)" % (shown, len(found))
            # a parent that looks wrong: another phase read here is much closer (water and flow values left out:
            # they differ for reasons of their own, e.g. pressures taken from the previous phase)
            dry = len(diffs(parent, name, True))
            descendants = set()
            for other in full:
                walk = other
                while walk:
                    if walk == name:
                        descendants.add(other)
                        break
                    walk = parent_of.get(walk)
            best = None
            if dry >= 3:
                for other in full:
                    if other in descendants or other == parent:
                        continue
                    count = len(diffs(other, name, True))
                    if best is None or count < best[1]:
                        best = (other, count)
            if best and best[1] * 2 <= dry and dry - best[1] >= 3:
                row["parent_suspect"] = {"closer_phase": best[0], "differences_vs_closer": best[1],
                                         "differences_vs_previous": dry,
                                         "note": "Staged like %s rather than like its previous phase: check "
                                                 "PreviousPhase. A phase that removes or deactivates many "
                                                 "objects (e.g. a wall with its interfaces) can look like a phase "
                                                 "before they were installed: then the flag is expected." % best[0]}
                flagged.append(name)
            report.append(row)
        return {"check": "phase_chain", "phases_checked": len(audited), "values_per_phase": len(cells),
                "phases_read_in_full": len(full),
                "older_values_read": sum(1 for (phase_name, _) in cache if phase_name not in full),
                "phases": report, "flagged": flagged,
                "water_check": water_flagged,
                "water_check_note": ("Phases that calculate pore pressures with active soil clusters set Dry "
                                     "(active_dry_clusters, with their x and y extent). Dry is right only for soil "
                                     "above the phase's water level or excavation head; an active cluster at or "
                                     "below it should be Global level (or Head). head_not_at_segment_level: active "
                                     "horizontal Head boundaries (uniform) whose head is not their own level; right "
                                     "for an excavation surface only when the head equals the excavation level, so "
                                     "check each one (a water table below the ground surface is a valid reason). "
                                     "no_head_at_excavation_level: a steady-state phase that excavates clusters "
                                     "without an active Head boundary at the new excavation level. "
                                     "head_above_excavation_level: in such a phase, active Head boundaries above the "
                                     "new level within the excavated width (e.g. the previous excavation surface's "
                                     "boundary left on). water_check names "
                                     "the phases; the details are in each phase's entry."),
                "note": "Values compared are those that apply in each phase (own, or inherited through "
                        "PreviousPhase). \"(not used)\": a value the object does not use in that phase: one its "
                        "Behaviour or Distribution does not use (e.g. Href under start/end values), or any value of "
                        "an inactive flow boundary; it is not compared."}

    return s.start_job("check_phase_chain", {"phases": names}, runner, exclusive=True)


# -- design approaches ------------------------------------------------------------------------------------

def _table(approach, name):
    """A factor table is a list property whose own .value is a number: iterate the property itself."""
    try:
        return list(getattr(approach, name))
    except Exception:
        return []


def _factor_table(table):
    rows = []
    for entry in list(table or []):
        label = v.get(entry, "Description")
        factor = v.get(entry, "Factor")
        row = {"label": v.name_of(label), "description": v.plain(v.get(label, "Identification")) if label is not None
               else None, "factor": factor}
        if factor == -1:
            row["not_set"] = True
        rows.append(row)
    return rows


def recorded_links(approach):
    raw = v.get(approach, "Metadata")
    try:
        data = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        return []
    out = []
    for key in (LINKS_KEY,) + OLDER_LINKS_KEYS:
        links = data.get(key) if isinstance(data, dict) else None
        try:
            links = json.loads(links) if isinstance(links, str) else (links or [])
        except ValueError:
            links = []
        out.extend(tuple(link) for link in links if isinstance(link, (list, tuple)) and len(link) == 3)
    return out


def _active_in(item, prop, phase, parents):
    value, _, _ = staging.effective(item, prop, phase, parents)
    return value


def _design_approach(s, args):
    g = s.g
    project = v.plain(v.get(v.get(g, "Project"), "Filename")) or ""
    approaches = list(v.get(g, "DesignApproaches") or [])
    phases = list(g.Phases)
    tree = _tree_order(phases, dict((v.name_of(p), v.name_of(v.get(p, "PreviousPhase"))) for p in phases))
    phases = phases[:1] + sorted(phases[1:], key=lambda p: tree.get(v.name_of(p), 1e9))  # in chain order
    used = {}
    without = []
    for phase in phases[1:]:
        approach = v.get(phase, "DesignApproach")
        if approach is None:
            without.append(v.name_of(phase))
        else:
            used.setdefault(v.name_of(approach), []).append(v.name_of(phase))
    looks_c2 = "C2" in os.path.basename(project).upper() or any(
        "C2" in (v.plain(v.get(a, "Identification")) or "").upper() for a in approaches if v.name_of(a) in used)
    details, warnings = {}, []
    for approach in approaches:
        name = v.name_of(approach)
        ident = v.plain(v.get(approach, "Identification")) or ""
        materials = _factor_table(_table(approach, "MaterialFactorTable"))
        loads = _factor_table(_table(approach, "LoadFactorTable"))
        links = recorded_links(approach)
        details[name] = {"identification": ident, "material_factors": materials, "load_factors": loads,
                         "recorded_links": len(links), "used_by": used.get(name, [])}
        if name not in used:
            continue
        reduces = [m for m in materials if isinstance(m["factor"], (int, float)) and m["factor"] > 1]
        if not materials:
            warnings.append("%s (%s): its material factor table read as empty, so whether it reduces soil "
                            "strengths is unknown (not a finding). Read the rows with read_values or inspect "
                            "(%s.MaterialFactorTable[0], [1], ...) before reporting." % (name, ident, name))
        elif ("C2" in ident.upper() or looks_c2) and not reduces:
            warnings.append("%s (%s) is used, but none of its material factors is above 1: soil strengths are "
                            "not reduced." % (name, ident))
        elif reduces and not links:
            warnings.append("%s has material factors above 1 (%s) but no links were recorded through this server. "
                            "PLAXIS cannot report links: confirm them in PLAXIS (Design approaches > Materials) "
                            "or set them with factor_links. Without links the factors do nothing."
                            % (name, ", ".join(str(m["description"] or m["label"]) for m in reduces)))
    initial_approach = v.get(phases[0], "DesignApproach") if phases else None
    if initial_approach is not None:
        entry = details.setdefault(v.name_of(initial_approach), {})
        entry["set_on_initial_phase"] = True
        if isinstance(entry.get("used_by"), list) and v.name_of(phases[0]) not in entry["used_by"]:
            entry["used_by"].insert(0, v.name_of(phases[0]))
        warnings.append("The initial phase %s has design approach %s. An initial phase (K0 procedure or gravity "
                        "loading) normally has none: report it to the engineer."
                        % (v.name_of(phases[0]), v.name_of(initial_approach)))
    if looks_c2 and not used:
        warnings.append("The model looks like a C2 case, but no phase uses a design approach: every result is "
                        "unfactored.")
    elif looks_c2 and without:
        warnings.append("Phases without a design approach: %s (fine for an initial or 'nil' phase)."
                        % ", ".join(without[:20]))
    unlabelled, parents = [], {}
    factored = [p for p in phases[1:] if v.get(p, "DesignApproach") is not None]
    for collection in ("LineLoads", "PointLoads"):
        for item in list(v.get(g, collection) or []):
            for phase in factored:
                try:
                    if _active_in(item, "Active", phase, parents) and _active_in(item, "LoadFactorLabel", phase,
                                                                                 parents) is None:
                        unlabelled.append({"load": v.name_of(item), "phase": v.name_of(phase)})
                except HelperError:
                    continue
    if unlabelled:
        warnings.append("%d active load(s) in factored phases have no load factor label, so no load factor "
                        "applies to them." % len(unlabelled))
    return {"check": "design_approach", "project": project, "looks_like_c2": looks_c2,
            "design_approaches": details, "phases_without_design_approach": without,
            "unlabelled_loads": unlabelled[:50], "verdict": "check" if warnings else "ok", "warnings": warnings,
            "cannot_check": "Whether factors reach the results: after calculating, compare a factored phase's wall "
                            "forces with the unfactored case; identical values mean the factors were not applied."}


def check_model(s, args):
    _require_input(s)
    check = args.get("check")
    if check == "phase_chain":
        return _phase_chain(s, args)
    if check == "design_approach":
        return _design_approach(s, args)
    raise HelperError("INVALID_ARGUMENT", "check is phase_chain or design_approach.")


# -- material factor links ------------------------------------------------------------------------------

def factor_links(s, args):
    """Without `set`: each design approach's factors and the links recorded through this server.
    With `set` {label, materials ("all_soils" or names), parameters, dry_run}: link the parameters."""

    _require_input(s)
    g = s.g
    approaches = list(v.get(g, "DesignApproaches") or [])
    change = args.get("set")
    if not change:
        wanted = args.get("design_approach")
        rows = []
        for approach in approaches:
            if wanted and wanted not in (v.name_of(approach), v.plain(v.get(approach, "Identification"))):
                continue
            grouped = {}
            for material, parameter, label in recorded_links(approach):
                grouped.setdefault(label, []).append("%s.%s" % (material, parameter))
            rows.append({"design_approach": v.name_of(approach),
                         "identification": v.plain(v.get(approach, "Identification")),
                         "material_factors": _factor_table(_table(approach, "MaterialFactorTable")),
                         "load_factors": _factor_table(_table(approach, "LoadFactorTable")),
                         "recorded_links": grouped})
        return {"design_approaches": rows,
                "caveat": "PLAXIS cannot report material links; only links made through this server (recorded in "
                          "the project's metadata) are shown, so an empty list does not prove there are none."}
    approach = None
    for candidate in approaches:
        if args.get("design_approach") in (v.name_of(candidate), v.plain(v.get(candidate, "Identification"))):
            approach = candidate
    if approach is None:
        raise HelperError("NOT_FOUND", "No design approach %r." % args.get("design_approach"))
    label_name = change.get("label")
    label = v.resolve(g, label_name) if label_name else None
    if label is None:
        raise HelperError("INVALID_ARGUMENT", "set.label is required (e.g. \"MaterialFactorLabel_2\").")
    spec = change.get("materials") or "all_soils"
    if spec == "all_soils":
        materials = [m for m in list(g.Materials) if v.plain(v.get(m, "TypeName")) == "SoilMat"]
    else:
        materials = []
        for wanted in spec:
            match = [m for m in list(g.Materials)
                     if wanted in (v.name_of(m), v.plain(v.get(m, "Identification")))]
            if not match:
                raise HelperError("NOT_FOUND", "No material %r." % wanted)
            materials.extend(match)
    parameters = change.get("parameters") or []
    if not parameters:
        raise HelperError("INVALID_ARGUMENT", "set.parameters is required, e.g. [\"cRef\", \"phi\"].")
    triples, links, missing = [], [], []
    for material in materials:
        ident = v.plain(v.get(material, "Identification")) or v.name_of(material)
        for parameter in parameters:
            try:
                prop = getattr(material, parameter)
            except Exception:
                missing.append("%s.%s" % (ident, parameter))
                continue
            triples.extend([approach, prop, label])
            links.append([ident, parameter, label_name])
    out = {"design_approach": v.name_of(approach), "label": label_name,
           "label_description": v.plain(v.get(label, "Identification")), "dry_run": bool(change.get("dry_run")),
           "links": links, "linked_count": len(links)}
    if missing:
        out["skipped_missing_parameters"] = missing
    if change.get("dry_run") or not triples:
        return out
    try:
        g.adddesignapproachmateriallink(*triples)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not link the parameters.")
    merged = dict(((m, p), l) for m, p, l in recorded_links(approach))
    for m, p, l in links:
        merged[(m, p)] = l
    record = sorted([m, p, l] for (m, p), l in merged.items())
    try:
        approach.setmetadata(LINKS_KEY, json.dumps(record))
    except Exception:
        out["record_note"] = "The links were made, but could not be recorded in the project's metadata."
    out["recorded_links_total"] = len(record)
    out["note"] = "PLAXIS cannot remove a link or report links; they are recorded in the project (save it)."
    return out


def register(s):
    s.register("check_model", check_model, READ)
    s.register("factor_links", factor_links, WRITE)
