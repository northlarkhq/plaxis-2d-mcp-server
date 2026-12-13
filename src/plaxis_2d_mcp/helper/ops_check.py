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
                    out.append(index)
            return out

        report, flagged = [], []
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
            if not ignore_water:
                source = water_source(parent)
                if source and source != parent and source in effective:
                    found = [i for i in found if cells[i][0] not in WATER_KINDS] + \
                        [i for i in diffs(source, name, False) if cells[i][0] in WATER_KINDS]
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
                                   "previous": effective[parent][i], "value": effective[name][i]}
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
                                                 "PreviousPhase." % best[0]}
                flagged.append(name)
            report.append(row)
        return {"check": "phase_chain", "phases_checked": len(audited), "values_per_phase": len(cells),
                "phases_read_in_full": len(full),
                "older_values_read": sum(1 for (phase_name, _) in cache if phase_name not in full),
                "phases": report, "flagged": flagged,
                "note": "Values compared are those that apply in each phase (own, or inherited through "
                        "PreviousPhase). \"(not used)\": a value the object's Behaviour or Distribution does not "
                        "use in that phase (e.g. Href under start/end values); it is not read."}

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
        if ("C2" in ident.upper() or looks_c2) and not reduces:
            warnings.append("%s (%s) is used, but none of its material factors is above 1: soil strengths are "
                            "not reduced." % (name, ident))
        elif reduces and not links:
            warnings.append("%s has material factors above 1 (%s) but no links were recorded through this server. "
                            "PLAXIS cannot report links: confirm them in PLAXIS (Design approaches > Materials) "
                            "or set them with factor_links. Without links the factors do nothing."
                            % (name, ", ".join(str(m["description"] or m["label"]) for m in reduces)))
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
