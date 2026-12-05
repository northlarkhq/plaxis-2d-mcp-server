"""Changing the model in PLAXIS Input: values, activation, new objects, phases, mode, staging copies."""

from .errors import HelperError, from_plaxis, plaxis_text
from .session import READ, WRITE
from . import staging
from . import values as v
from .ops_inspect import find_phase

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
            if not v.member(owner, name)[0]:
                close = [m for m in v.members(owner) if name.lower()[:6] in m.lower()][:8]
                raise HelperError("NOT_FOUND", "%s has no property %r%s." % (
                    change.get("path") or "The model", prop,
                    ("; similar: " + ", ".join(close)) if close else "; list_members shows its properties"))
            value = v.resolve_argument(g, change["value"])
            phase_name = change.get("phase", default_phase)
            if phase_name is not None:
                phase = find_phase(g, phase_name)
                row["phase"] = v.name_of(phase)
                row["before"] = staging.cell(owner, name, phase)[0]
                row["method"] = staging.write(g, owner, name, phase, value)
                shown, raw = staging.cell(owner, name, phase)
            else:
                row["before"] = v.shown(owner, name)  # enumerations as PLAXIS's text, like the readback
                row["method"] = _set_plain(owner, name, value)
                raw = getattr(owner, name, None)
                shown = v.shown(owner, name)
            row["value"] = shown
            if not _matches(v.plain(value), shown, raw):
                row["warning"] = "PLAXIS accepted the change but reads back %r." % (shown,)
            if name == "Conditions" and phase_name is not None:
                row["note"] = "Setting Conditions can change the water conditions' Active value; check it."
            if phase_name is not None and len(parts) == 1:
                unused = _unused_note(owner, name, phase)
                if unused:
                    row["note"] = unused
        except HelperError as exc:
            row["error"] = exc.message
            if "read-only" in exc.message and change.get("property", "").startswith("Deform.") and \
                    "UseDefaultIterationParams" not in change.get("property", ""):
                row["hint"] = ("PLAXIS keeps the iteration settings read-only while the phase uses its defaults: "
                               "set Deform.UseDefaultIterationParams to false first (an earlier change in the "
                               "same list).")
            failed += 1
        results.append(row)
    return {"changed": len(results) - failed, "failed": failed, "results": results}


def _unused_note(owner, name, phase):
    """A note when a staged value just written is not used by the object's Behaviour/Distribution in that phase
    (e.g. h_start while Distribution is uniform), so the change has no effect until that is set too."""

    kind = staging.kind_of(owner)
    if kind is None or staging.governs(kind, name):
        return None
    try:
        mode = staging.mode_at(kind, owner, phase)
    except HelperError:
        return None
    if staging.used(kind, name, mode):
        return None
    shown = ", ".join("%s %r" % (k, mode[k]) for k in sorted(mode))
    return ("%s is not used while %s at %s; set Behaviour/Distribution too (e.g. Distribution \"Start/end values\" "
            "for h_start/h_end)." % (name, shown, v.name_of(phase)))


def _set_plain(owner, name, value):
    # Only PLAXIS's own set command: a Python assignment to a member a proxy does not have would only set a
    # local attribute and look like success.
    try:
        owner.setproperties(name, value)
        return "setproperties"
    except Exception as exc:
        raise HelperError("PLAXIS_ERROR", "PLAXIS refused %s = %r: %s" % (name, v.plain(value), plaxis_text(exc)))


# -- set_active -------------------------------------------------------------------------------------

def set_active(s, args):
    _require_input(s)
    g = s.g
    items = [v.resolve(g, p) for p in args.get("objects") or []]
    phases = [find_phase(g, p) for p in args.get("phases") or []]
    if not items or not phases:
        raise HelperError("INVALID_ARGUMENT", "objects and phases are both required.")
    active = bool(args.get("active", True))
    try:
        (g.activate if active else g.deactivate)(items, phases)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not %s them." % ("activate" if active else "deactivate"))
    readback = []
    for item in items:
        row = {"object": v.name_of(item)}
        if v.member(item, "Active")[0]:
            row["Active"] = [staging.cell(item, "Active", ph)[0] for ph in phases]
        else:
            row["note"] = "A geometric object: PLAXIS switched the features on it."
        readback.append(row)
    return {"active": active, "phases": [v.name_of(p) for p in phases], "objects": readback}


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


def _created(reply):
    items = reply if isinstance(reply, (list, tuple)) else [reply]
    return [item for item in items if v.name_of(item)]


def _plate_material_properties(pairs):
    """An isotropic plate's EA2/EI2 are derived and read-only: drop them unless Isotropic is false."""

    if pairs.get("Isotropic", True) is False:
        return pairs, []
    skipped = [k for k in ("EA2", "EI2") if k in pairs]
    return {k: val for k, val in pairs.items() if k not in skipped}, skipped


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
        for key, val in props.items():
            pairs.extend([key, v.resolve_argument(g, val)])
        try:
            reply = getattr(g, MATERIAL_COMMANDS[material_type])(*pairs)
        except Exception as exc:
            raise from_plaxis(exc, "PLAXIS could not create the %s material." % material_type)
        created = _created(reply)
        out["created"] = [v.name_of(c) for c in created]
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
    try:
        reply = getattr(g, command)(*call_args)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not create the %s." % kind.replace("_", " "))
    created = _created(reply)
    if not created:
        out["created"] = []
        out["reply"] = v.plain(reply)
        return out
    main = created[-1]
    if args.get("name"):
        try:
            g.rename(main, args["name"])
        except Exception as exc:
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

def run_command(s, args):
    """Any PLAXIS command on any object (or the model): the way to reach what no other tool covers."""

    command = args.get("command") or ""
    if not command or command.startswith("_") or not command[:1].islower():
        raise HelperError("INVALID_ARGUMENT", "command is a PLAXIS command name in lower case, e.g. \"echo\".")
    target = v.resolve(s.g, args["path"]) if args.get("path") else s.g
    try:
        func = getattr(target, command)
    except Exception:
        raise HelperError("NOT_FOUND", "%s has no command %r; list_members shows its commands."
                          % (args.get("path") or "The model", command))
    arguments = [v.resolve_argument(s.g, a) for a in args.get("arguments") or []]
    try:
        reply = func(*arguments)
    except Exception as exc:
        raise from_plaxis(exc, "%s failed." % command)
    return {"command": command, "path": args.get("path") or "(the model)", "result": v.plain(reply)}


# -- copy_staging and compare_phases -------------------------------------------------------------------

def _wanted_object(item, names):
    return not names or v.name_of(item) in names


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
    names = set(args.get("objects") or [])
    dry_run = bool(args.get("dry_run"))
    fill_inherited = bool(args.get("fill_inherited"))

    def runner(server, g, job):
        source = find_phase(g, source_name)
        targets = [find_phase(g, n) for n in target_names]
        parents = {}
        report = {"from_phase": v.name_of(source), "to_phases": [v.name_of(t) for t in targets], "dry_run": dry_run,
                  "compared": 0, "changes": [], "failures": [], "left_inherited": 0, "missing": [], "not_used": 0}
        if not dry_run:
            go_to(g, "staged_construction")
        for kind, collections, props in chosen:
            for item in staging.objects(g, kind, collections):
                if not _wanted_object(item, names):
                    continue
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
                        own = staging.cell(item, prop, target)[0]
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
        report["change_count"] = len(report["changes"])
        if len(report["changes"]) > 200:
            report["changes"] = report["changes"][:200]
            report["changes_truncated"] = True
        report["note"] = ("Unset (null) target values that already inherit the right value are left alone "
                          "(left_inherited); fill_inherited=true writes them too. Values the source phase's "
                          "Behaviour/Distribution does not use are not copied (not_used).")
        return report

    return s.start_job("copy_staging", {"from_phase": source_name, "to_phases": target_names,
                                        "dry_run": dry_run}, runner, exclusive=True)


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
    names = set(args.get("objects") or [])

    def runner(server, g, job):
        a, b = find_phase(g, a_name), find_phase(g, b_name)
        parents = {}
        diffs, water_ignored, compared = [], 0, 0
        ignore_water = v.get(b, "PorePresCalcType") == staging.PORE_PRESSURES_FROM_PREVIOUS
        for kind, collections, props in chosen:
            for item in staging.objects(g, kind, collections):
                if not _wanted_object(item, names):
                    continue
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
                    if ignore_water and kind in ("water_conditions", "flow_bc"):
                        water_ignored += 1
                        continue
                    diffs.append({"kind": kind, "object": v.name_of(item), "property": prop,
                                  v.name_of(a): va, v.name_of(b): vb,
                                  "set_in": [n for n in (from_a, from_b) if n in (v.name_of(a), v.name_of(b))]})
        job.current = {"reading": "phase settings"}
        settings = settings_differences(a, b)
        out = {"phase_a": v.name_of(a), "phase_b": v.name_of(b), "compared": compared,
               "difference_count": len(diffs), "differences": diffs[:300], "settings": settings}
        if len(diffs) > 300:
            out["differences_truncated"] = True
        if water_ignored:
            out["water_differences_ignored"] = water_ignored
            out["water_note"] = ("%s takes its pore pressures from the previous phase, so its water conditions "
                                 "and flow boundaries are not used; those differences are only counted." % v.name_of(b))
        return out

    return s.start_job("compare_phases", {"phase_a": a_name, "phase_b": b_name}, runner, exclusive=False)


def register(s):
    for name, func in (("set_values", set_values), ("set_active", set_active), ("create", create),
                       ("create_phase", create_phase), ("delete_phase", delete_phase), ("set_mode", set_mode),
                       ("run_command", run_command), ("copy_staging", copy_staging)):
        s.register(name, func, WRITE)
    s.register("compare_phases", compare_phases, READ)
