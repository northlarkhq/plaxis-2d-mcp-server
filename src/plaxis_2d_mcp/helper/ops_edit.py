"""Changing the model in PLAXIS Input: values, activation, new objects, phases, mode, staging copies."""

import re

from .errors import HelperError, from_plaxis, plaxis_text
from .session import READ, WRITE
from . import staging
from .staging import NOT_USED as NOT_USED_TEXT
from . import values as v
from .ops_inspect import find_phase, piece_base

MODES = {"soil": "gotosoil", "structures": "gotostructures", "mesh": "gotomesh", "flow_conditions": "gotoflow",
         "staged_construction": "gotostages"}
_MODE_FALLBACK = {"gotoflow": "gotowater"}

MATERIAL_COMMANDS = {"soil": "soilmat", "plate": "platemat", "anchor": "anchormat", "geogrid": "geogridmat",
                     "embedded_beam": "embeddedbeammat"}
# kind -> (mode, command, what it is built from)
CREATE = {
    "point": ("structures", "point", "points"),
    "line": ("structures", "line", "points"),
    "polygon": ("structures", "polygon", "points"),
    "borehole": ("soil", "borehole", "x"),
    "soil_layer": ("soil", "soillayer", "thickness"),
    "plate": ("structures", "plate", "line"),
    "geogrid": ("structures", "geogrid", "line"),
    "embedded_beam": ("structures", "embeddedbeam", "line"),
    "anchor": ("structures", "n2nanchor", "line"),
    "fixed_end_anchor": ("structures", "fixedendanchor", "point"),
    "interface": ("structures", None, "line"),
    "line_load": ("structures", "lineload", "line"),
    "point_load": ("structures", "pointload", "point"),
    "line_displacement": ("structures", "linedispl", "line"),
    "water_level": ("flow_conditions", "waterlevel", "points"),
}


def _require_input(s):
    if s.program != "input":
        raise HelperError("WRONG_PROGRAM", "The model is changed in PLAXIS Input (target=\"input\").")


def go_to(g, mode):
    command = MODES[mode]
    try:
        return getattr(g, command)()
    except Exception as exc:
        fallback = _MODE_FALLBACK.get(command)
        if fallback:
            try:
                return getattr(g, fallback)()
            except Exception:
                pass
        raise from_plaxis(exc, "PLAXIS Input could not switch to %s mode." % mode.replace("_", " "))


def _matches(wanted, shown, raw):
    if staging.same(wanted, shown):
        return True
    number = getattr(raw, "value", None)
    return isinstance(wanted, int) and not isinstance(wanted, bool) and number == wanted


def _piece(g, name):
    return getattr(g, name)


# -- set_values ---------------------------------------------------------------------------------

def set_values(s, args):
    """changes: [{path, property, value, phase?}]; value {"ref": name} for objects. Each change is read back."""

    _require_input(s)
    changes = args.get("changes") or []
    if not isinstance(changes, list) or not changes:
        raise HelperError("INVALID_ARGUMENT", "changes must be a non-empty list of {path, property, value, phase}.")
    default_phase = args.get("phase")
    g = s.g
    results, failed = [], 0
    touched = []
    after, final, judge = [], [], []  # read back / judged once every change is made: a later change (Active) can decide it
    start, start_plain = {}, {}  # each value before the call's first change to it: {(object, property, phase): (own,
    # value that applies)} and {path: value} for those without a phase
    plain, row_settled = [], set()
    everywhere = []  # objects (materials ...) changed in a way that is not tied to a phase
    phase_names = {v.name_of(p) for p in list(v.get(g, "Phases") or [])}
    for change in changes:
        row = {k: change.get(k) for k in ("path", "property", "phase") if change.get(k) is not None}
        try:
            prop = change.get("property")
            if not prop or "value" not in change:
                raise HelperError("INVALID_ARGUMENT", "Each change needs path, property and value.")
            parts = prop.split(".")
            owner = v.resolve(g, change["path"]) if change.get("path") else g
            for part in parts[:-1]:
                owner = v.resolve(owner, part)
            name = parts[-1]
            present = v.member(owner, name)[0]
            if not present and v.refresh(owner):  # members appear after some changes (EA once MaterialType set)
                present = v.member(owner, name)[0]
            if not present:
                close = [m for m in v.members(owner) if name.lower()[:6] in m.lower()][:8]
                raise HelperError("NOT_FOUND", "%s has no property %r%s." % (
                    change.get("path") or "The model", prop,
                    ("; similar: " + ", ".join(close)) if close else "; list_members shows its properties"))
            value = v.resolve_argument(g, change["value"])
            phase_name = change.get("phase", default_phase)
            if phase_name is not None:
                phase = find_phase(g, phase_name)
                row["phase"] = v.name_of(phase)
                before = staging.cell(owner, name, phase)[0]
                pieces = _pieces(g, owner) if isinstance(before, list) else []
                if pieces:
                    # a feature's own name (FixedEndAnchor_1) reads a list over its staged pieces
                    # (FixedEndAnchor_1_1 ...), but PLAXIS sets staged values only on the pieces
                    row["before"] = _one(before)
                    for piece in pieces:
                        _remember(start, piece, name, phase)
                    methods = [staging.write(g, piece, name, phase, value) for piece in pieces]
                    row["method"] = methods[0]
                    row["applied_to"] = [v.name_of(piece) for piece in pieces]
                    cells = [staging.cell(piece, name, phase) for piece in pieces]
                    shown = _one([c[0] for c in cells])
                    raw = cells[0][1] if len(cells) == 1 else None
                else:
                    if before is None:  # not set in this phase: the inherited value applied until now
                        applied, _, source = staging.inherited(owner, name, phase)
                        if source:
                            row["inherited_before"] = _one(applied)
                    row["before"] = _one(before)
                    _remember(start, owner, name, phase)
                    row["method"] = staging.write(g, owner, name, phase, value)
                    shown, raw = staging.cell(owner, name, phase)
                    shown = _one(shown)
            elif isinstance(v.get(owner, name), list) and _pieces(g, owner):
                # in mesh/staged modes a model object's name (Polycurve_1) reads a list over its pieces
                # (Polycurve_1_1 ...) and PLAXIS refuses the set on it ("Unknown property"): set the pieces
                pieces = _pieces(g, owner)
                row["before"] = _one(v.get(owner, name))
                methods = [_set_plain(piece, name, value) for piece in pieces]
                row["method"] = methods[0]
                row["applied_to"] = [v.name_of(piece) for piece in pieces]
                shown = _one([v.shown(piece, name) for piece in pieces])
                raw = getattr(pieces[0], name, None) if len(pieces) == 1 else None
            else:
                row["before"] = v.shown(owner, name)  # enumerations as PLAXIS's text, like the readback
                old_name = v.name_of(owner)
                row["method"] = _set_plain(owner, name, value)
                if name in _MATERIAL_FIRST:
                    v.refresh(owner)  # the object's other members change with it
                raw = getattr(owner, name, None)
                shown = v.shown(owner, name)
                new_name = v.name_of(owner)
                if name == "Identification" and old_name and new_name and new_name != old_name:
                    row["renamed"] = new_name
                    row["note"] = ("PLAXIS renamed the object from %s to %s with its Identification: use the new name "
                                   "in later paths." % (old_name, new_name))
            row["value"] = shown
            if not _matches(v.plain(value), shown, raw):
                row["warning"] = "PLAXIS accepted the change but reads back %r." % (shown,)
            if "before" in row and "warning" not in row and row["before"] is not None and \
                    staging.same(row["before"], row.get("value")):
                row["unchanged"] = True  # the same value as before: nothing to recalculate
            water = phase_name is not None and staging.kind_of(owner) == "water_conditions"
            if water and name == "Conditions" and not row.get("unchanged"):
                after.append((row, "Active_after", owner, "Active", phase))
                row["note"] = ("Setting Conditions can change the water conditions' own Active (Active_after, read "
                               "back after every change in this call): Dry switches it off. That is not the soil "
                               "cluster's Active: read <Soil>.Active for that.")
            elif water and name == "Active" and not row.get("unchanged"):
                after.append((row, "Conditions_after", owner, "Conditions", phase))
                row["note"] = ("This is the water conditions' own Active, and changing it changes their Conditions "
                               "(Conditions_after, read back after every change in this call): false makes them Dry. "
                               "To switch the soil cluster off use <Soil>.Active (set_active).")
            elif name in _COUPLED and staging.kind_of(owner) == "interface" and phase_name is not None:
                after.append((row, _COUPLED[name] + "_after", owner, _COUPLED[name], phase))
                row["coupled_note"] = ("PLAXIS can change an interface's ActiveInFlow and Permeable with each other: "
                                       "%s_after is read back after every change in this call." % _COUPLED[name])
            owners = [_piece(g, n) for n in row["applied_to"]] if "applied_to" in row else [owner]
            if phase_name is not None:
                final.append((row, owners, name, phase))
                judge.append((row, owners, name, phase))
            else:
                key = "%s.%s" % (change.get("path") or "", prop)
                start_plain.setdefault(key, row["before"])
                top = str(change.get("path") or "").split(".")[0]
                plain.append((row, owners, name, key, top if top in phase_names else None))
        except HelperError as exc:
            row["error"] = exc.message
            if exc.code == "NEEDS_PHASE":
                row.pop("before", None)  # a staged property's value without a phase is no phase's value
            if "read-only" in exc.message and change.get("property", "").startswith("Deform.") and \
                    "UseDefaultIterationParams" not in change.get("property", ""):
                row["hint"] = ("PLAXIS keeps the iteration settings read-only while the phase uses its defaults: "
                               "set Deform.UseDefaultIterationParams to false first (an earlier change in the "
                               "same list).")
            failed += 1
        except Exception as exc:  # one change must not abort the others
            row["error"] = "PLAXIS refused the change: %s" % plaxis_text(exc)
            failed += 1
        results.append(row)
    for row, key, owner, prop, phase in after:
        try:
            row[key] = staging.cell(owner, prop, phase)[0]
        except Exception:
            row[key] = None
    settled = {}  # id(row) -> [(own, applying) value of each object before the call]
    for row, owners, name, phase in final:
        was = settled[id(row)] = [start[(v.name_of(o), name, v.name_of(phase))] for o in owners]
        try:
            ends = [_one(staging.cell(o, name, phase)[0]) for o in owners]
        except Exception:
            continue
        _ends_at(row, _one(ends) if "applied_to" in row else ends[0],
                 all(own is not None and staging.same(end, own) for (own, _), end in zip(was, ends)))
        if all(applying is not None and staging.same(end, applying) for (_, applying), end in zip(was, ends)):
            row_settled.add(id(row))
    for row, owners, name, key, phase_path in plain:
        try:
            ends = _one([v.shown(o, name) for o in owners])
        except Exception:
            ends = row.get("value")
        first = start_plain[key]
        same = first is not None and staging.same(ends, first)
        if same and (name == "DeformCalcType" or name == "UseDefaultIterationParams" and first is False):
            # PLAXIS may reset other settings with these: there and back is not certain to be the same
            same = bool(row.get("unchanged")) and staging.same(row.get("before"), first)
        _ends_at(row, ends, same)
        if phase_path and name not in ("Identification", "ShouldCalculate") and not row.get("unchanged"):
            touched.append(v.resolve(g, phase_path))
        elif not phase_path and name not in _LABELS and not row.get("unchanged"):
            everywhere.append(row.get("renamed") or str(row.get("path") or "the model"))
    children, water_acts = None, _water_rule(g)
    own_flag = {str(row.get("path")): row.get("value") for row in results
                if row.get("property") == "ShouldCalculate" and "error" not in row}
    for row, owners, name, phase in judge:
        dry = any(_is_dry(name, applying) for _, applying in settled[id(row)]) or \
            any(_is_dry(name, x) for x in _flat(row.get("value")))
        acts = lambda owner, at: water_acts(owner, name, at, dry)
        notes = [_unused_note(owner, name, phase) or (None if acts(owner, phase) else _WAITS % v.name_of(phase))
                 for owner in owners]
        if any(notes):
            row["note"] = next(n for n in notes if n)
        if all(notes):
            row["not_used"] = True
        elif name in ("Conditions", "Active") and staging.kind_of(owners[0]) == "water_conditions" and \
                v.get(phase, "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS:
            row["note"] = (row.get("note", "") + " " + _DRY_ACTS % v.name_of(phase)).strip()
        if row.get("unchanged") or id(row) in row_settled:
            continue  # what applies in the phase is the same as before: nothing to recalculate
        if not all(notes):
            touched.append(phase)
            continue
        children = _children(g) if children is None else children
        later = [p for owner in owners for p in _acts_in(owner, name, phase, children, acts)]
        if later:
            row["used_later"] = sorted({v.name_of(p) for p in later})
            row["note"] += " Phases that inherit it and use it: %s." % ", ".join(row["used_later"])
            touched.extend(later)
    unchanged = sum(1 for row in results if row.get("unchanged"))
    out = {"changed": len(results) - failed - unchanged, "failed": failed, "results": results}
    if unchanged:
        out["unchanged"] = unchanged
        out["unchanged_note"] = ("unchanged: the value is what it was before this call; no phase is marked for it.")
    out.update(mark_for_calculation(g, touched, keep=[n for n, flag in own_flag.items() if flag is False]))
    if everywhere and any(v.get(p, "ShouldCalculate") is False for p in list(v.get(g, "Phases") or [])):
        out["results_warning"] = (
            "%s changed for the whole model (e.g. a material), not in a phase, and no phase was marked for that: "
            "existing results of the phases that use it no longer match the model. Calculate the first phase that uses "
            "it and every phase after it (calculate(phases=[...]))." % ", ".join(sorted(set(everywhere))[:10]))
    return out


_LABELS = ("Identification", "Name", "Comments", "Colour", "Color", "ShouldCalculate")  # no effect on results


def _ends_at(row, value, as_before):
    """Correct a result row to the value at the end of the call; as_before: it equals the one before the call."""

    if not staging.same(value, row.get("value")):
        row["value"] = value
        row["warning"] = ("A later change in this call altered this value again: value is what it is now. Set the "
                          "values that belong together in the right order, or only the one that decides.")
    if as_before:
        row["unchanged"] = True
    else:
        row.pop("unchanged", None)


def _set_should_calculate(g, phase, name):
    """Set ShouldCalculate; None when done, else PLAXIS's message. After a "save as" plxscripting can hold a stale
    handle to the property ("GUID does not refer to object in registry"): fetch the phase again and retry, then
    set it by name."""

    attempts = (lambda: g.set(phase.ShouldCalculate, True),
                lambda: (v.refresh(phase), g.set(phase.ShouldCalculate, True)),
                lambda: g.set(getattr(g, name).ShouldCalculate, True),
                lambda: getattr(g, name).setproperties("ShouldCalculate", True))
    error = None
    for attempt in attempts:
        try:
            attempt()
        except Exception as exc:
            error = plaxis_text(exc)
            continue
        try:
            if v.plain(getattr(g, name).ShouldCalculate) is True:
                return None
        except Exception:
            return None
    return error


def mark_for_calculation(g, phases, keep=()):
    """Mark changed phases, and every phase that continues from them, for calculation.

    PLAXIS's scripting does not do it (seen in 2024.2/2025.1: a calculated phase changed by script keeps
    ShouldCalculate false and its old results, so a later calculation would run its children on them)."""

    wanted = {v.name_of(p) for p in phases if v.name_of(p)}
    if not wanted:
        return {}
    every = list(v.get(g, "Phases") or [])
    grew = True
    while grew:  # the phases that continue from a changed one, at any depth
        grew = False
        for phase in every:
            name, parent = v.name_of(phase), v.name_of(v.get(phase, "PreviousPhase"))
            if name not in wanted and parent in wanted:
                wanted.add(name)
                grew = True
    marked, failed = [], []
    kept = [n for n in keep if n in wanted]  # the same call set their ShouldCalculate false: that stays
    wanted.difference_update(kept)
    for phase in every:
        name = v.name_of(phase)
        if name in wanted and v.get(phase, "ShouldCalculate") is False:
            error = _set_should_calculate(g, phase, name)
            if error is None:
                marked.append(name)
            else:
                failed.append("%s (%s)" % (name, error))
    out = {}
    if marked:
        out["marked_for_calculation"] = marked
        out["calculation_note"] = ("These phases were not marked; they (and the phases that continue from them) are "
                                   "now marked for calculation, so calculate() runs them. Results they already had "
                                   "stay in Output until then and no longer match the model.")
    if kept:
        out["left_unmarked"] = kept
        out["left_unmarked_note"] = ("Changed in this call, or continuing from a changed phase, but left as set with "
                                     "ShouldCalculate false: any results they have no longer match the model.")
    if failed:
        out["mark_failed"] = failed
        out["calculation_note"] = ("Could not mark %s for calculation: calculate them explicitly "
                                   "(calculate(phases=[...]))." % ", ".join(failed))
    return out


_COUPLED = {"ActiveInFlow": "Permeable", "Permeable": "ActiveInFlow"}
_DRY_ACTS = ("%s takes its pore pressures from the previous phase, but Dry on an active soil cluster still acts there "
             "(it changes the calculation).")
_WAITS = ("%s takes its pore pressures from the previous phase: of the water conditions only Dry on an active soil "
          "cluster acts there, so this is stored and waits for a later phase that calculates pore pressures.")


_PARTNERS = dict(_COUPLED, Conditions="Active", Active="Conditions")


def _remember(start, owner, name, phase):
    """Keep the (own, applying) value of a staged property before the call's first change to it, and of the one PLAXIS
    changes together with it."""

    kind = staging.kind_of(owner) if name in _PARTNERS else None
    paired = kind == "water_conditions" or kind == "interface" and name in _COUPLED
    for prop in (name, _PARTNERS[name]) if paired else (name,):
        key = (v.name_of(owner), prop, v.name_of(phase))
        if key not in start:
            try:
                own = _one(staging.cell(owner, prop, phase)[0])
                start[key] = (own, own if own is not None else _one(staging.inherited(owner, prop, phase)[0]))
            except HelperError:
                start[key] = (None, None)


def _is_dry(name, value):
    return value is False if name == "Active" else name == "Conditions" and staging.same(value, "dry")


def _water_rule(g, planned=None):
    """acts(owner, property, phase, dry): whether a water condition's Conditions or Active, going to or from Dry or
    not, acts in the phase. With the previous phase's pore pressures only Dry on active soil does; everything else
    than those two is left to _unused_note (True here). planned: {(soil, phase): Active} of a dry run."""

    soils = {}

    def acts(owner, name, phase, dry):
        if name not in ("Conditions", "Active") or \
                v.get(phase, "PorePresCalcType") != staging.PORE_PRESSURES_FROM_PREVIOUS or \
                staging.kind_of(owner) != "water_conditions":
            return True
        if not dry:
            return False
        if not soils:
            from .ops_inspect import soil_water
            soils.update((v.name_of(water), soil) for _, soil, water in soil_water(g))
        soil = soils.get(v.name_of(owner))
        if (v.name_of(soil), v.name_of(phase)) in (planned or {}):
            return planned[(v.name_of(soil), v.name_of(phase))] is not False
        try:
            return soil is None or staging.effective(soil, "Active", phase)[0] is not False
        except HelperError:
            return True
    return acts


def _phase_ignores(kind, name, phase):
    """Why a phase does not use such a value because of how it gets its pore pressures, or None."""

    in_flow = kind in ("flow_bc", "flow_model_bc") or kind == "interface" and name in ("ActiveInFlow", "Permeable")
    # a consolidation or fully coupled phase calculates flow whatever its pore pressure type
    if in_flow and "consolidation" not in str(v.shown(phase, "DeformCalcType") or "").lower() \
            and "coupled" not in str(v.shown(phase, "DeformCalcType") or "").lower():
        if v.get(phase, "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS:
            return ("%s takes its pore pressures from the previous phase: %s is stored but does not change them "
                    "there." % (v.name_of(phase), name))
        if "phreatic" in str(v.shown(phase, "PorePresCalcType") or "").lower():
            return ("%s has a phreatic pore pressure calculation, which does not use flow boundaries or interfaces "
                    "in flow: %s has no effect there." % (v.name_of(phase), name))
    if kind == "water_conditions" and name not in ("Conditions", "Active") and \
            v.get(phase, "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS:
        return ("%s takes its pore pressures from the previous phase: %s is stored but does not change them there."
                % (v.name_of(phase), name))
    return None


def _unused_note(owner, name, phase):
    """A note when a staged value is not used by the object's Behaviour/Distribution in that phase (e.g. h_start
    while Distribution is uniform), or its flow boundary is inactive, so that writing it has no effect there."""

    kind = staging.kind_of(owner)
    ignored = _phase_ignores(kind, name, phase)
    if ignored:
        return ignored
    if kind is None or name == "Active" or (staging.governs(kind, name) and kind != "flow_bc"):
        return None
    try:
        mode = staging.mode_at(kind, owner, phase)
    except HelperError:
        return None
    if kind == "flow_bc" and mode.get("Active") is False:
        return ("%s is set but not used: the boundary is inactive at %s. Activate it there (set_active) if this "
                "value should act." % (name, v.name_of(phase)))
    if staging.governs(kind, name) or staging.used(kind, name, mode):
        return None
    shown = ", ".join("%s %r" % (k, mode[k]) for k in sorted(mode))
    return "%s is not used while %s at %s; %s" % (name, shown, v.name_of(phase), _use_hint(kind, name, mode))


def _use_hint(kind, name, mode):
    """What to set so that an unused value is used."""

    if kind == "flow_bc":
        behaviour = staging._norm(mode.get("Behaviour"))
        if behaviour in ("seepage", "closed"):
            return "a %s boundary uses no values: set Behaviour (Head, Inflow or Outflow) first." % behaviour
        if name in staging._FLOW_LIMITS:
            return "it limits Behaviour \"Infiltration\" only."
        if name in staging._FLOW_DISCHARGE and behaviour == "head":
            return "discharges are used by Behaviour \"Inflow\" or \"Outflow\": set Behaviour first."
        if name in staging._FLOW_HEAD and behaviour and behaviour != "head":
            return "heads are used by Behaviour \"Head\": set Behaviour first."
        if name in ("h_start", "h_end", "q_start", "q_end"):
            return "set Distribution \"Start/end values\" too."
        if name in ("Hinc", "Qinc", "RefPos"):
            return "set Distribution \"Vertical increment\" (or \"Horizontal increment\") too."
        return "set Distribution \"Uniform\" (or \"Vertical increment\") too."
    if kind == "water_conditions":
        return "set Conditions %s first." % ("\"Head\" or \"Custom level\"" if name == "Level" else
                                             "\"User-defined\"")
    if kind == "anchor":
        return "set AdjustPrestress true too."
    return "set a Distribution other than \"Uniform\" too (e.g. \"Linear\")."


def _children(g):
    """{phase name: [the phases that start from it]}."""

    out = {}
    for phase in list(v.get(g, "Phases") or []):
        out.setdefault(v.name_of(v.get(phase, "PreviousPhase")), []).append(phase)
    return out


def _acts_in(owner, name, phase, children, acts=lambda owner, phase: True):
    """The phases where a staged value written at a phase acts: that phase, or, where it is not used there, the
    first later ones that inherit it and use it. acts(owner, phase): what _water_rule says of the change."""

    if _unused_note(owner, name, phase) is None and acts(owner, phase):
        return [phase]
    out, waiting = [], list(children.get(v.name_of(phase), []))
    while waiting:
        later = waiting.pop()
        try:
            if staging.cell(owner, name, later)[0] is not None:
                continue  # it has its own value from here on
        except HelperError:
            continue
        if _unused_note(owner, name, later) is None and acts(owner, later):
            out.append(later)  # the phases after it are marked with it
        else:
            waiting.extend(children.get(v.name_of(later), []))
    return out


def _set_plain(owner, name, value):
    # Only PLAXIS's own set command: a Python assignment to a member a proxy does not have would only set a
    # local attribute and look like success.
    try:
        owner.setproperties(name, value)
        return "setproperties"
    except Exception as exc:
        if v.is_staged(getattr(owner, name, None)):
            raise HelperError("NEEDS_PHASE", "%s.%s has a value per phase: give the phase (phase on the change or on "
                                             "the call)." % (v.name_of(owner) or "The object", name))
        raise HelperError("PLAXIS_ERROR", "PLAXIS refused %s = %r: %s" % (name, v.plain(value), plaxis_text(exc)))


# -- set_active -------------------------------------------------------------------------------------

def _read_back(obj, props):
    """The properties just set, as PLAXIS reads them back (it may scale or convert some)."""

    v.refresh(obj)
    return {key: v.shown(obj, key) for key in props}


def _pieces(g, feature):
    """The staged pieces of a feature in staged construction (Plate_1 -> Plate_1_1, Plate_1_2 ...)."""

    name = v.name_of(feature)
    if not name:
        return []
    found = []
    for index in range(1, 1000):
        try:
            found.append(getattr(g, "%s_%d" % (name, index)))
        except Exception:
            break
    return found


def _flat(value):
    if isinstance(value, (list, tuple)):
        return [x for item in value for x in _flat(item)]
    return [value]


def _one(value):
    """A read-back that is a list of equal values (a geometric object's features) as that one value."""

    flat = _flat(value)
    return flat[0] if isinstance(value, (list, tuple)) and flat and all(x == flat[0] for x in flat) else value


def _features_inside(g, item, tolerance=1e-3):
    """Staged structural pieces (plates, interfaces, line contractions) inside a geometric object's box (a tunnel,
    which has no features of its own in staged construction)."""

    from .ops_inspect import bounding_box
    box = bounding_box(item)
    if not box:
        return []
    found = []
    for collection in ("Plates", "Interfaces", "LineContractions"):
        for piece in list(v.get(g, collection) or []):
            if not v.member(piece, "Active")[0]:
                continue
            b = bounding_box(piece)
            if b and b["xmin"] >= box["xmin"] - tolerance and b["xmax"] <= box["xmax"] + tolerance and \
                    b["ymin"] >= box["ymin"] - tolerance and b["ymax"] <= box["ymax"] + tolerance:
                found.append(piece)
    return found


def _flow_active(g, phases):
    """{(flow boundary, phase): its own Active value} for every flow boundary."""

    out = {}
    for item in staging.objects(g, "flow_bc", ("GroundwaterFlowBCs",)):
        for phase in phases:
            try:
                out[(v.name_of(item), v.name_of(phase))] = _one(staging.cell(item, "Active", phase)[0])
            except HelperError:
                continue
    return out


def set_active(s, args):
    _require_input(s)
    g = s.g
    items = [v.resolve(g, p) for p in args.get("objects") or []]
    phases = [find_phase(g, p) for p in args.get("phases") or []]
    if not items or not phases:
        raise HelperError("INVALID_ARGUMENT", "objects and phases are both required.")
    active = bool(args.get("active", True))
    command = g.activate if active else g.deactivate
    failures, methods = [], set()
    geometric = [item for item in items if not v.member(item, "Active")[0]]
    flow_before = _flow_active(g, phases) if geometric else None
    before = _active_values(g, items, phases)  # to mark phases for calculation only when something changed
    # PLAXIS refuses some list forms ("Invalid parameters", e.g. one object in 26 phases): one phase at a time,
    # then one object at a time, then the staged Active value itself
    for phase in phases:
        try:
            command(items, phase)
            methods.add("grouped")
            continue
        except Exception:
            pass
        for item in items:
            try:
                command(item, phase)
                methods.add("one by one")
            except Exception as exc:
                if v.member(item, "Active")[0]:
                    try:
                        staging.write(g, item, "Active", phase, active)
                        methods.add("Active value")
                        continue
                    except HelperError:
                        pass
                failures.append({"object": v.name_of(item), "phase": v.name_of(phase),
                                 "error": from_plaxis(exc, "refused").message})
    if failures and len(failures) == len(items) * len(phases):
        raise HelperError("PLAXIS_ERROR", "PLAXIS could not %s any of them: %s"
                          % ("activate" if active else "deactivate", failures[0]["error"]))
    readback = []
    for item in items:
        row = {"object": v.name_of(item)}
        if v.member(item, "Active")[0]:
            row["Active"] = [_one(staging.cell(item, "Active", ph)[0]) for ph in phases]
            wrong = [v.name_of(ph) for ph, value in zip(phases, row["Active"])
                     if any(x is not None and x is not active for x in _flat(value))]
            if wrong:
                row["warning"] = "Active reads back %s in %s." % (not active, ", ".join(wrong))
        else:
            features = [n for n in (v.name_of(f) for f in (v.get(item, "UserFeatures") or [])) if n]
            if features:
                row["features"] = features
            closed = v.member(item, "Area")[0] and v.member(item, "Length")[0]  # a tunnel (closed curve)
            inside = _features_inside(g, item) if closed and not features else []
            if inside:  # a tunnel: its lining pieces, read back
                row["lining"] = {}
                wrong = []
                for piece in inside:
                    values = [_one(staging.cell(piece, "Active", ph)[0]) for ph in phases]
                    row["lining"][v.name_of(piece)] = values[0] if len(values) == 1 else values
                    if any(x is not None and x is not active for x in _flat(values)):
                        wrong.append(v.name_of(piece))
                if wrong:
                    row["warning"] = "Active reads back %s for %s." % (not active, ", ".join(wrong))
                contraction, contraction_state = {}, []
                for piece in inside:  # the contraction that acts now that the line contractions are switched
                    if (v.name_of(piece) or "").startswith("LineContraction") and active:
                        try:
                            c = [_one(staging.effective(piece, "C", ph)[0]) for ph in phases]
                            own = [_one(staging.cell(piece, "C", ph)[0]) for ph in phases]
                        except HelperError:
                            continue
                        contraction[v.name_of(piece)] = c[0] if len(c) == 1 else c
                        set_here = any(o is not None for o in _flat(own))
                        if set_here or any(isinstance(x, (int, float)) and x for x in _flat(c)):
                            contraction_state.append((set_here, c))
                if contraction:
                    row["contraction_C"] = contraction
                    if any(isinstance(x, (int, float)) and x for _, c in contraction_state for x in _flat(c)):
                        row["contraction_note"] = (
                            "C (%) is a total: an inherited C adds no further contraction; a C set or changed in "
                            "this phase contracts the lining now. In a grout pressure lining phase C should be 0.")
            row["note"] = ("A geometric object: PLAXIS switched every feature on it, including any groundwater flow "
                           "boundary (seepage by default) and the interfaces' flow settings. Check "
                           "list_objects(kind=\"flow_bc\", phase=...) and switch the objects themselves instead if "
                           "only some features should change.")
        readback.append(row)
    flow_switched = []
    if flow_before is not None:
        flow_after = _flow_active(g, phases)
        changed = [{"object": key[0], "phase": key[1], "Active": flow_after[key]}
                   for key in sorted(flow_after) if flow_after[key] != flow_before.get(key)]
        flow_switched = changed
    out = {"active": active, "phases": [v.name_of(p) for p in phases], "objects": readback,
           "method": ", ".join(sorted(methods))}
    if flow_switched:
        out["flow_boundaries_switched"] = flow_switched[:100]
        out["flow_note"] = ("%d flow boundary value(s) changed with the geometric objects; switch off any that should "
                            "not act (e.g. inside the model), or set the plate and interfaces (Plate_1, "
                            "PositiveInterface_1 ...) instead of the line." % len(flow_switched))
    if failures:
        out["failures"] = failures
    after = _active_values(g, items, phases)
    changed = [ph for ph in phases if before is None or after is None or flow_switched or
               any(before[key] != after[key] for key in before if key[1] == v.name_of(ph))]
    out.update(mark_for_calculation(g, changed))
    return out


def _active_values(g, items, phases):
    """{(object or piece, phase): Active} for the objects (a tunnel: its lining pieces); None if some other
    geometric object is among them (its features are not read here)."""

    out = {}
    for item in items:
        if v.member(item, "Active")[0]:
            targets = [item]
        else:
            closed = v.member(item, "Area")[0] and v.member(item, "Length")[0]
            own = [f for f in (v.get(item, "UserFeatures") or []) if v.name_of(f)]
            targets = _features_inside(g, item) if closed and not own else []
            if not targets:
                return None
        for target in targets:
            for phase in phases:
                try:
                    out[(v.name_of(target), v.name_of(phase))] = repr(staging.cell(target, "Active", phase)[0])
                except HelperError:
                    return None
    return out


# -- create -----------------------------------------------------------------------------------------

def _vertex(g, vertex):
    if isinstance(vertex, str):
        return v.resolve(g, vertex)
    if isinstance(vertex, dict) and "ref" in vertex:
        return v.resolve(g, vertex["ref"])
    if (isinstance(vertex, (list, tuple)) and len(vertex) == 2
            and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in vertex)):
        return (float(vertex[0]), float(vertex[1]))
    raise HelperError("INVALID_ARGUMENT", "A point is [x, y] or the name of an existing point, not %r." % (vertex,))


def _names(g, collection):
    try:
        return [v.name_of(item) for item in getattr(g, collection)]
    except Exception:
        return []


def _created(reply):
    items = reply if isinstance(reply, (list, tuple)) else [reply]
    return [item for item in items if v.name_of(item)]


def _plate_material_properties(pairs):
    """An isotropic plate's EA2/EI2 are derived and read-only: drop them unless Isotropic is false."""

    if pairs.get("Isotropic", True) is False:
        return pairs, []
    skipped = [k for k in ("EA2", "EI2") if k in pairs]
    return {k: val for k, val in pairs.items() if k not in skipped}, skipped


# Material properties that decide which other properties exist (an anchor's EA only exists once MaterialType is
# Elastic, a soil's parameters follow SoilModel): PLAXIS needs them before the rest.
_MATERIAL_FIRST = ("MaterialType", "SoilModel", "DrainageType", "Isotropic")


def _material_order(props):
    first = [k for k in _MATERIAL_FIRST if k in props]
    return first + [k for k in props if k not in first]


def create(s, args):
    _require_input(s)
    g = s.g
    kind = args.get("kind")
    out = {"kind": kind}
    if kind == "material":
        material_type = args.get("material_type")
        if material_type not in MATERIAL_COMMANDS:
            raise HelperError("INVALID_ARGUMENT", "material_type must be one of %s." % ", ".join(MATERIAL_COMMANDS))
        props = dict(args.get("properties") or {})
        skipped = []
        if material_type == "plate":
            props, skipped = _plate_material_properties(props)
        pairs = []
        for key in _material_order(props):
            pairs.extend([key, v.resolve_argument(g, props[key])])
        try:
            reply = getattr(g, MATERIAL_COMMANDS[material_type])(*pairs)
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS could not create the %s material." % material_type)
        created = _created(reply)
        out["created"] = [v.name_of(c) for c in created]
        if created:
            out["object"] = v.name_of(created[-1])
            out["identification"] = v.plain(v.get(created[-1], "Identification"))
            out["values"] = _read_back(created[-1], props)
            if props.get("Identification") and out["object"] != props["Identification"]:
                out["name_note"] = ("PLAXIS named the object %s (from the Identification %r): use that name in "
                                    "paths and refs." % (out["object"], props["Identification"]))
        if skipped:
            out["skipped_properties"] = skipped
            out["note"] = "EA2/EI2 of an isotropic plate follow from EA/EI; pass Isotropic=false to set them."
        if not props.get("Identification") and not props.get("MaterialName"):
            out["warning"] = "Give the material an Identification: PLAXIS refuses to calculate with a <NoName> one."
        return out
    if kind not in CREATE:
        raise HelperError("INVALID_ARGUMENT", "kind must be one of material, %s." % ", ".join(sorted(CREATE)))
    mode, command, built_from = CREATE[kind]
    go_to(g, mode)
    if built_from == "x":
        call_args = [float(args["x"])]
    elif built_from == "thickness":
        call_args = [float(args.get("thickness", 0))] if args.get("thickness") is not None else []
    elif args.get("on"):
        call_args = [v.resolve(g, p) for p in args["on"]]
    elif args.get("points"):
        call_args = [_vertex(g, p) for p in args["points"]]
    else:
        raise HelperError("INVALID_ARGUMENT", "%s needs `points` (coordinates or point names) or `on` (existing "
                                              "%ss)." % (kind, built_from))
    if kind == "interface":
        command = "neginterface" if args.get("side") == "negative" else "posinterface"
    layers_before = _names(g, "Soillayers") if kind == "soil_layer" else None
    try:
        reply = getattr(g, command)(*call_args)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not create the %s." % kind.replace("_", " "))
    created = _created(reply)
    if layers_before is not None:
        # PLAXIS answers with every borehole polygon; the useful names are the new layer's
        new_layers = [n for n in _names(g, "Soillayers") if n not in layers_before]
        if new_layers:
            layer = v.resolve(g, new_layers[-1])
            out["created"] = new_layers
            out["object"] = new_layers[-1]
            zones = [{"top": v.get(z, "Top"), "bottom": v.get(z, "Bottom")} for z in (v.get(layer, "Zones") or [])]
            out["zones"] = zones
            soil = v.name_of(v.get(layer, "Soil"))
            if soil:
                out["soil"] = soil
            out["note"] = ("Set the levels with set_values on %s.Zones[0] properties Top and Bottom (one zone per "
                           "borehole; each layer's top follows the bottom of the layer above, so set the first top "
                           "and every bottom). Give the soil its material with set_values(path=\"%s\", "
                           "property=\"Material\"); in staged construction it is split into %s_1, %s_2 ..."
                           % (new_layers[-1], soil or "Soil_<n>", soil or "Soil_<n>", soil or "Soil_<n>"))
            out["mode"] = mode
            return out
    if not created:
        out["created"] = []
        out["reply"] = v.plain(reply)
        return out
    main = created[-1]
    if args.get("name"):
        try:
            g.rename(main, args["name"])
        except Exception as exc:
            # PLAXIS names are letters, digits and underscores: "WL_111.5" -> "WL_111_5"
            safe = "".join(c if c.isalnum() or c == "_" else "_" for c in str(args["name"]))
            if safe and safe[0].isdigit():
                safe = "_" + safe
            try:
                if safe == args["name"]:
                    raise exc
                g.rename(main, safe)
                out["name_note"] = ("PLAXIS names take only letters, digits and underscores: named %s instead of "
                                    "%r." % (safe, args["name"]))
            except Exception:
                out["rename_error"] = plaxis_text(exc)
    if args.get("material"):
        try:
            g.setmaterial([main], v.resolve(g, args["material"]))
        except Exception as exc:
            out["material_error"] = plaxis_text(exc)
    if args.get("properties"):
        pairs = []
        for key, val in args["properties"].items():
            pairs.extend([key, v.resolve_argument(g, val)])
        try:
            main.setproperties(*pairs)
            out["values"] = _read_back(main, args["properties"])
        except Exception as exc:
            out["properties_error"] = plaxis_text(exc)
    out["created"] = [v.name_of(c) for c in created]
    out["object"] = v.name_of(main)
    out["mode"] = mode
    return out


# -- phases -----------------------------------------------------------------------------------------

def create_phase(s, args):
    _require_input(s)
    g = s.g
    reference = find_phase(g, args.get("reference_phase") if args.get("reference_phase") is not None
                           else list(g.Phases)[-1].Name.value)
    position = args.get("position") or "after"
    if position not in ("after", "before"):
        raise HelperError("INVALID_ARGUMENT", "position is \"after\" or \"before\".")
    before = set(v.name_of(p) for p in g.Phases)
    go_to(g, "staged_construction")
    try:
        getattr(g, "phase" if position == "after" else "insertphase")(reference)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not add a phase %s %s." % (position, v.name_of(reference)))
    s._reset_caches()
    created = [p for p in g.Phases if v.name_of(p) not in before]
    if not created:
        raise HelperError("PLAXIS_ERROR", "PLAXIS reported no new phase.")
    phase = created[0]
    out = {"phase": v.name_of(phase), "previous_phase": v.name_of(v.get(phase, "PreviousPhase")),
           "position": position, "reference_phase": v.name_of(reference)}
    if args.get("identification"):
        try:
            phase.setproperties("Identification", args["identification"])
            out["identification"] = args["identification"]
        except Exception as exc:
            out["identification_error"] = plaxis_text(exc)
    ref_name = v.name_of(reference)
    if position == "before":
        out["chain_note"] = "%s now follows the new phase and must be recalculated." % ref_name
    else:
        children = [v.name_of(p) for p in g.Phases if v.name_of(v.get(p, "PreviousPhase")) == ref_name
                    and v.name_of(p) != out["phase"]]
        if children:
            out["chain_note"] = ("%s's other children (%s) still start from %s, not from the new phase; use "
                                 "position=\"before\" with a child to insert into the chain."
                                 % (ref_name, ", ".join(children), ref_name))
    out["staging_note"] = ("The new phase's staged values are null (unset): it uses its PreviousPhase's state. "
                           "Change only what differs.")
    parent = v.get(phase, "PreviousPhase")
    if parent is not None:
        # PLAXIS starts a new phase with default settings, not its parent's: say which ones differ
        differing = settings_differences(parent, phase, skip=("PreviousPhase", "ShouldCalculate",
                                                              "DesignApproach"))
        if differing:
            out["settings_not_copied"] = differing
            out["settings_note"] = ("PLAXIS gives a new phase default calculation settings, not those of %s. "
                                    "Set the ones that should carry over with set_values." % v.name_of(parent))
    parent_approach = v.get(parent, "DesignApproach") if parent is not None else None
    if parent_approach is not None and v.get(phase, "DesignApproach") is None:
        out["design_approach_warning"] = (
            "The new phase has no design approach, while %s uses %s: PLAXIS does not copy it. Set it with "
            "set_values([{\"path\": \"%s\", \"property\": \"DesignApproach\", \"value\": {\"ref\": \"%s\"}}]) "
            "if the phase belongs to the same calculation case."
            % (v.name_of(parent), v.name_of(parent_approach), out["phase"], v.name_of(parent_approach)))
    return out


def delete_phase(s, args):
    _require_input(s)
    g = s.g
    phase = find_phase(g, args.get("phase"))
    phases = list(g.Phases)
    name = v.name_of(phase)
    if name == v.name_of(phases[0]):
        raise HelperError("INVALID_ARGUMENT", "The initial phase cannot be deleted.")
    children = [p for p in phases if v.name_of(v.get(p, "PreviousPhase")) == name]
    moved = []
    if children:
        target_name = args.get("reparent_children_to")
        if target_name is None:
            raise HelperError("HAS_CHILDREN", "%s has child phases (%s). Give reparent_children_to (e.g. its own "
                                              "previous phase, %s) so they are moved first."
                              % (name, ", ".join(v.name_of(c) for c in children),
                                 v.name_of(v.get(phase, "PreviousPhase"))),
                              details={"children": [v.name_of(c) for c in children]})
        target = find_phase(g, target_name)
        for child in children:
            try:
                child.setproperties("PreviousPhase", target)
            except Exception as exc:
                raise from_plaxis(exc, "%s could not be moved to %s; nothing was deleted."
                                  % (v.name_of(child), v.name_of(target)))
            moved.append(v.name_of(child))
    try:
        g.delete(phase)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not delete %s." % name)
    out = {"deleted": name}
    if moved:
        out["reparented"] = {"phases": moved, "to": v.name_of(target),
                             "note": "Moved phases must be recalculated."}
    return out


def set_mode(s, args):
    _require_input(s)
    mode = args.get("mode")
    if mode not in MODES:
        raise HelperError("INVALID_ARGUMENT", "mode must be one of %s." % ", ".join(MODES))
    go_to(s.g, mode)
    out = {"mode": mode}
    if args.get("phase") is not None:
        phase = find_phase(s.g, args["phase"])
        try:
            s.g.setcurrentphase(phase)
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS could not show %s." % v.name_of(phase))
        out["current_phase"] = v.name_of(phase)
    return out


# -- run_command --------------------------------------------------------------------------------------

_GEOMETRY_COMMANDS = frozenset(("move", "movepoint", "delete", "split", "intersect", "mergeequivalents", "rotate",
                                "mirror", "array", "decompose", "combine", "extend", "polycurve", "point", "line",
                                "polygon"))
_GEOMETRY_CHANGES = frozenset(("move", "movepoint", "delete", "split", "intersect", "rotate", "mirror", "array",
                                "extend", "combine", "decompose"))


def _refs_in(value):
    if isinstance(value, dict) and isinstance(value.get("ref"), str):
        return [value["ref"]]
    if isinstance(value, (list, tuple)):
        return [name for item in value for name in _refs_in(item)]
    return []


def _geometry_hint(args):
    """Why a geometry command can fail: the mode, or a staged piece's name, named for the objects passed."""

    text = ("Geometry commands work in structures or soil mode on the geometry names: set_mode(\"structures\"), "
            "then list_objects there.")
    pieces = []
    for name in _refs_in(args.get("arguments") or []):
        base = piece_base(name)
        if base:
            pieces.append("%s (perhaps a staged piece of %s)" % (name, base))
    if pieces:
        text += " Names that look like staged-construction pieces, which are refused: %s." % ", ".join(pieces)
    return text


_GEOMETRY_NOTE = ("Geometry changed. Regenerate the mesh with the same factor (project_info -> last_mesh), then "
                  "re-check the staging in the changed zone in every phase: soil clusters (Active, Material, water "
                  "conditions), structures split by a moved line (plates, interfaces, anchors: their pieces move "
                  "with it), the heads of flow boundaries on moved lines, and phase names that state an old level.")


def run_command(s, args):
    """Any PLAXIS command on any object (or the model): the way to reach what no other tool covers."""

    command = args.get("command") or ""
    if not command or command.startswith("_") or not command[:1].islower():
        raise HelperError("INVALID_ARGUMENT", "command is a PLAXIS command name in lower case, e.g. \"echo\".")
    target = v.resolve(s.g, args["path"]) if args.get("path") else s.g
    try:
        func = getattr(target, command)
    except Exception:
        raise HelperError("NOT_FOUND", "%s has no command %r; list_members shows its commands.%s"
                          % (args.get("path") or "The model", command,
                             " " + _geometry_hint(args) if command in _GEOMETRY_COMMANDS else ""))
    try:
        arguments = [v.resolve_argument(s.g, a) for a in args.get("arguments") or []]
    except HelperError as exc:
        if exc.code == "NOT_FOUND" and command in _GEOMETRY_COMMANDS:
            exc.message += " " + _geometry_hint(args)
        raise
    try:
        reply = func(*arguments)
    except Exception as exc:
        if len(arguments) == 1 and isinstance(arguments[0], list) and len(arguments[0]) > 1:
            # a list given as one argument where PLAXIS wants one object per call (e.g. delete)
            return _run_for_each(command, func, arguments[0], args, exc)
        error = from_plaxis(exc, "%s failed." % command)
        if command in _GEOMETRY_COMMANDS:
            error.message += " " + _geometry_hint(args)
        raise error
    out = {"command": command, "path": args.get("path") or "(the model)", "result": v.plain(reply)}
    if command in _GEOMETRY_CHANGES:
        out["note"] = _GEOMETRY_NOTE
    return out


def _run_for_each(command, func, items, args, first_error):
    try:
        reply = func(*items)  # the list as separate arguments
        return {"command": command, "path": args.get("path") or "(the model)", "result": v.plain(reply),
                "note": "PLAXIS refused the list as one argument; it was passed as separate arguments."}
    except Exception:
        pass
    results, failures = [], []
    for item in items:
        name = v.name_of(item) or v.plain(item)
        try:
            results.append({"argument": name, "result": v.plain(func(item))})
        except Exception as exc:
            failures.append({"argument": name, "error": from_plaxis(exc, "%s failed." % command).message})
    if not results:
        raise from_plaxis(first_error, "%s failed for the list and for each item." % command)
    out = {"command": command, "path": args.get("path") or "(the model)", "results": results,
           "note": "PLAXIS refused the list in one call; the command ran once per item."}
    if failures:
        out["failures"] = failures
    return out


# -- copy_staging and compare_phases -------------------------------------------------------------------

def _wanted_object(item, names):
    return not names or v.name_of(item) in names


def _named(g, paths):
    """The objects' own names for the paths given ("Soil_2_2.WaterConditions" -> "WaterConditions_2_2")."""

    out = set()
    for path in paths or []:
        name = path
        if "." in str(path):
            try:
                name = v.name_of(v.resolve(g, path)) or path
            except HelperError:
                pass
        out.add(name)
    return out


def _with_water(g, names, chosen):
    """Add to names the water conditions of the soil clusters named, when water conditions are among the kinds
    chosen (they are objects of their own, with names that need not match); returns {soil: its water conditions}."""

    if not names or "water_conditions" not in [kind for kind, _, _ in chosen]:
        return {}
    from .ops_inspect import soil_water
    added = {v.name_of(soil): v.name_of(water) for _, soil, water in soil_water(g)
             if v.name_of(soil) in names and v.name_of(water) not in names}
    names.update(added.values())
    return added


def _objects_note(g, asked, found, added):
    """What to report about the objects asked for: the water conditions added, the names that matched nothing."""

    out = {"water_conditions_included": added} if added else {}
    missing = sorted(n for n in asked if n not in found and n not in added)
    if missing:
        out["objects_not_found"] = missing
        out["objects_note"] = ("No object of the kinds compared has these names. In staged construction a line's "
                               "plate or interface is a piece with its own name (Plate_1_1): list_objects(kind=..., "
                               "phase=...) shows them.")
    return out


def copy_staging(s, args):
    """Make target phases match a source phase's staged values (all kinds, or some; all objects, or some)."""

    _require_input(s)
    source_name = args.get("from_phase")
    target_names = args.get("to_phases") or []
    if source_name is None or not target_names:
        raise HelperError("INVALID_ARGUMENT", "from_phase and to_phases are required.")
    find_phase(s.g, source_name)
    for name in target_names:
        find_phase(s.g, name)
    chosen = staging.selection(args.get("kinds"), args.get("properties"))
    dry_run = bool(args.get("dry_run"))
    fill_inherited = bool(args.get("fill_inherited"))

    def runner(server, g, job):
        source = find_phase(g, source_name)
        targets = [find_phase(g, n) for n in target_names]
        parents = {}
        names = _named(g, args.get("objects"))
        asked, matched, written, planned = set(names), set(), [], {}
        added = _with_water(g, names, chosen)
        report = {"from_phase": v.name_of(source), "to_phases": [v.name_of(t) for t in targets], "dry_run": dry_run,
                  "compared": 0, "changes": [], "failures": [], "left_inherited": 0, "missing": [], "not_used": 0}
        if not dry_run:
            go_to(g, "staged_construction")
        for kind, collections, props in chosen:
            for item in staging.objects(g, kind, collections):
                if not _wanted_object(item, names):
                    continue
                matched.add(v.name_of(item))
                mode = {}  # the source phase's Behaviour/Distribution: values it does not use are not copied
                for prop in staging.props_of(item, props):
                    job.check_cancel()
                    job.current = {"kind": kind, "object": v.name_of(item), "written": len(report["changes"])}
                    if not staging.used(kind, prop, mode):
                        report["not_used"] += 1
                        continue
                    try:
                        value, raw, _ = staging.effective(item, prop, source, parents)
                    except HelperError:
                        report["missing"].append("%s.%s" % (v.name_of(item), prop))
                        continue
                    if staging.governs(kind, prop):
                        mode[prop] = value
                    if value is None:
                        continue
                    for target in targets:
                        report["compared"] += 1
                        own = current = staging.cell(item, prop, target)[0]
                        if own is None:
                            current = staging.inherited(item, prop, target, parents)[0]
                            if staging.same(current, value) and not fill_inherited:
                                report["left_inherited"] += 1
                                continue
                        elif staging.same(own, value):
                            continue
                        change = {"kind": kind, "object": v.name_of(item), "property": prop,
                                  "phase": v.name_of(target), "before": own, "after": value}
                        if not dry_run:
                            try:
                                change["method"] = staging.write(g, item, prop, target, staging.writable(raw))
                                readback = staging.cell(item, prop, target)[0]
                                if not staging.same(readback, value):
                                    change["error"] = "reads back %r" % (readback,)
                                    report["failures"].append(change)
                                    continue
                            except HelperError as exc:
                                change["error"] = exc.message
                                report["failures"].append(change)
                                continue
                        report["changes"].append(change)
                        if kind == "soil" and prop == "Active":
                            planned[(v.name_of(item), v.name_of(target))] = value
                        written.append((kind, item, prop, target, _is_dry(prop, value) or _is_dry(prop, current)))
        report.update(_objects_note(g, asked, matched, added))
        report["change_count"] = len(report["changes"])
        if len(report["changes"]) > 200:
            report["changes"] = report["changes"][:200]
            report["changes_truncated"] = True
        water_acts = _water_rule(g, planned)
        idle = {}
        for kind, item, prop, target, dry in written:
            if kind in staging.WATER_KINDS + ("interface",) and (
                    not water_acts(item, prop, target, dry) or _phase_ignores(kind, prop, target)):
                idle.setdefault(v.name_of(target), {}).setdefault("%s.%s" % (kind, prop), []).append(v.name_of(item))
        if idle:
            report["without_effect"] = dict((name, dict((key, len(items)) for key, items in found.items()))
                                            for name, found in idle.items())
            report["without_effect_note"] = (
                "Number of values per phase that %s stored but do not act there, because of how the phase gets its "
                "pore pressures (from the previous phase, or a phreatic calculation); later phases that inherit them "
                "can use them." % ("would be" if dry_run else "are"))
        if not dry_run and report["changes"]:
            job.current = {"checking": "which phases need calculating again"}
            children, acting = _children(g), {}
            for _, item, prop, target, dry in written:
                if v.name_of(target) not in acting:  # one value that acts is enough to mark the phase
                    for phase in _acts_in(item, prop, target, children,
                                          lambda owner, at: water_acts(owner, prop, at, dry)):
                        acting[v.name_of(phase)] = phase
            report.update(mark_for_calculation(g, list(acting.values())))
        if dry_run and any((c["kind"], c["property"]) in (("water_conditions", "Active"), ("interface", "Permeable"))
                           for c in report["changes"]):
            report["dry_run_note"] = ("PLAXIS sets some values with others (a water condition's Active with its "
                                      "Conditions, an interface's Permeable with its ActiveInFlow), so the real run can "
                                      "list fewer changes.")
        report["note"] = ("Unset (null) target values that already inherit the right value are left alone "
                          "(left_inherited); fill_inherited=true writes them too. not_used counts values the "
                          "source phase does not use and so are not copied: e.g. Pref/Pinc/RefPos/Level of water "
                          "conditions that are not User-defined or Head, or flow boundary values their "
                          "Behaviour/Distribution does not use.")
        return report

    echo = {"from_phase": source_name, "to_phases": target_names, "dry_run": dry_run}
    echo.update({k: args[k] for k in ("kinds", "objects", "properties", "fill_inherited") if args.get(k)})
    return s.start_job("copy_staging", echo, runner, exclusive=True)


# members of a phase that are identity, results or bookkeeping rather than calculation settings
_NOT_SETTINGS = frozenset(("Name", "Identification", "Number", "TypeName", "Comments", "Metadata", "UserFeatures",
                           "Steps", "Reached", "ID", "IsModified", "CalculationResult", "LogInfo", "FirstStep", "LastStep",
                           "InputSettings", "Parent", "ITER_CACHE_COUNT", "Deform", "GroundwaterFlow",
                           "ConsolidationParams", "SafetyParams", "DynamicsParams"))
_SETTING_GROUPS = ("Deform", "GroundwaterFlow", "ConsolidationParams", "SafetyParams", "DynamicsParams")


def phase_settings(phase):
    """{setting: value} for a phase's own settings and those of its calculation-settings objects (Deform...),
    every readable scalar or object reference; read generically so no setting is missed."""

    out = {}
    owners = [("", phase)] + [(group + ".", v.get(phase, group)) for group in _SETTING_GROUPS]
    for prefix, owner in owners:
        if owner is None or isinstance(owner, (str, int, float, bool)):
            continue
        for member in v.members(owner):
            if not member[:1].isupper() or member in _NOT_SETTINGS:
                continue
            try:
                value = v.plain(getattr(owner, member))
            except Exception:
                continue
            if isinstance(value, (list, dict)) and not (isinstance(value, dict) and set(value) == {"ref"}):
                continue
            out[prefix + member] = value
    return out


def settings_differences(a, b, skip=()):
    first, second = phase_settings(a), phase_settings(b)
    return [{"setting": key, v.name_of(a): first[key], v.name_of(b): second[key]}
            for key in sorted(set(first) & set(second))
            if key not in skip and not staging.same(first[key], second[key])]


def compare_phases(s, args):
    """What differs between two phases: the values that apply (own or inherited), and the phase settings."""

    _require_input(s)
    a_name, b_name = args.get("phase_a"), args.get("phase_b")
    if a_name is None or b_name is None:
        raise HelperError("INVALID_ARGUMENT", "phase_a and phase_b are required.")
    find_phase(s.g, a_name)
    find_phase(s.g, b_name)
    chosen = staging.selection(args.get("kinds"), args.get("properties"))

    def runner(server, g, job):
        a, b = find_phase(g, a_name), find_phase(g, b_name)
        parents = {}
        names = _named(g, args.get("objects"))
        asked, matched = set(names), set()
        added = _with_water(g, names, chosen)
        diffs, water_ignored, compared = [], 0, 0
        ignore_water = v.get(b, "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS
        for kind, collections, props in chosen:
            for item in staging.objects(g, kind, collections):
                if not _wanted_object(item, names):
                    continue
                matched.add(v.name_of(item))
                mode_a, mode_b = {}, {}
                for prop in staging.props_of(item, props):
                    job.check_cancel()
                    job.current = {"kind": kind, "object": v.name_of(item)}
                    in_a, in_b = staging.used(kind, prop, mode_a), staging.used(kind, prop, mode_b)
                    if not in_a and not in_b:
                        continue
                    try:
                        va, _, from_a = staging.effective(item, prop, a, parents) if in_a else \
                            (staging.NOT_USED, None, None)
                        vb, _, from_b = staging.effective(item, prop, b, parents) if in_b else \
                            (staging.NOT_USED, None, None)
                    except HelperError:
                        continue
                    if staging.governs(kind, prop):
                        mode_a[prop], mode_b[prop] = va, vb
                    compared += 1
                    if staging.same(va, vb):
                        continue
                    if kind == "flow_bc" and prop != "Active" and mode_a.get("Active") is False and \
                            mode_b.get("Active") is False:
                        continue  # inactive in both phases: its Behaviour/Distribution act on nothing
                    if ignore_water and kind in staging.WATER_KINDS:
                        water_ignored += 1
                        continue
                    diffs.append({"kind": kind, "object": v.name_of(item), "property": prop,
                                  v.name_of(a): va, v.name_of(b): vb,
                                  "set_in": [n for n in (from_a, from_b) if n in (v.name_of(a), v.name_of(b))]})
        job.current = {"reading": "phase settings"}
        settings = settings_differences(a, b)
        out = {"phase_a": v.name_of(a), "phase_b": v.name_of(b), "compared": compared,
               "difference_count": len(diffs), "differences": diffs[:300], "settings": settings}
        out.update(_objects_note(g, asked, matched, added))
        if any(NOT_USED_TEXT in (d.get(v.name_of(a)), d.get(v.name_of(b))) for d in diffs if isinstance(d, dict)):
            out["not_used_note"] = ("\"(not used)\": the object does not use that value in that phase (its "
                                    "Behaviour/Distribution or Conditions does not use it, or the flow boundary is "
                                    "inactive).")
        if len(diffs) > 300:
            out["differences_truncated"] = True
        if water_ignored:
            out["water_differences_ignored"] = water_ignored
            out["water_note"] = ("%s takes its pore pressures from the previous phase, so its water conditions "
                                 "and flow boundaries are not used; those differences are only counted." % v.name_of(b))
        return out

    echo = {"phase_a": a_name, "phase_b": b_name}
    echo.update({k: args[k] for k in ("kinds", "objects", "properties") if args.get(k)})
    return s.start_job("compare_phases", echo, runner, exclusive=False)


def register(s):
    for name, func in (("set_values", set_values), ("set_active", set_active), ("create", create),
                       ("create_phase", create_phase), ("delete_phase", delete_phase), ("set_mode", set_mode),
                       ("run_command", run_command), ("copy_staging", copy_staging)):
        s.register(name, func, WRITE)
    s.register("compare_phases", compare_phases, READ)
