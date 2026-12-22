"""Staged (phase-dependent) values: what is staged, reading a cell, the inherited value, writing one."""

from .errors import HelperError, from_plaxis
from . import values as v

# kind -> (collections, staged properties). Water conditions are found through the soils (see
# ops_inspect.water_conditions). Order matters when values are written: Conditions comes before Active (setting
# Conditions changes Active), and Behaviour and Distribution come before the values they use. A name ending in
# "?" is read only on objects that have it.
_FLOW_HEAD = ("Href", "Hinc", "h_start", "h_end")
_BOUNDARIES = ("BoundaryXMin", "BoundaryXMax", "BoundaryYMin", "BoundaryYMax")
_FLOW_LIMITS = ("HeadMinimum", "HeadMaximum")  # the pore pressure heads that limit an infiltration
_FLOW_DISCHARGE = ("Discharge", "Qref", "Qinc", "q_start", "q_end")
CATALOG = (
    ("soil", ("Soils",), ("Active", "Material")),
    # model-wide objects (a collection name starting with "=" is one object of the model)
    ("global_water", ("=Water",), ("GlobalWaterLevel",)),
    ("flow_model_bc", ("=GroundwaterFlow",), _BOUNDARIES),
    ("deformation_bc", ("=Deformations",), ("UseDefaultFixities",) + _BOUNDARIES),
    # Level is used by "Head" and "Custom level", Pref/Pinc/RefPos by "User-defined" (e.g. a tunnel's grout pressure)
    ("water_conditions", None, ("Conditions", "Active", "Level?", "Pref?", "Pinc?", "RefPos?")),
    ("flow_bc", ("GroundwaterFlowBCs",), ("Active", "Behaviour", "Distribution") + _FLOW_HEAD + ("RefPos",) +
     _FLOW_DISCHARGE),
    ("interface", ("Interfaces",), ("Active", "ActiveInFlow", "Permeable")),
    ("line_load", ("LineLoads",), ("Active", "LoadFactorLabel", "Distribution", "qx_start", "qy_start", "qx_end",
                                   "qy_end")),
    ("point_load", ("PointLoads",), ("Active", "LoadFactorLabel", "Fx", "Fy")),
    ("line_displacement", ("LineDisplacements",), ("Active", "Distribution?", "Displacement_x?", "Displacement_y?",
                                                   "ux_start?", "uy_start?", "ux_end?", "uy_end?")),
    ("plate", ("Plates",), ("Active", "Material")),
    ("line_contraction", ("LineContractions",), ("Active", "C")),  # a tunnel lining's contraction, C in %
    ("anchor", ("NodeToNodeAnchors", "FixedEndAnchors"), ("Active", "Material", "AdjustPrestress",
                                                          "PrestressForce")),
    ("embedded_beam", ("EmbeddedBeamRows", "EmbeddedBeams"), ("Active", "Material")),
    ("geogrid", ("Geogrids",), ("Active", "Material")),
)
KINDS = tuple(kind for kind, _, _ in CATALOG)
# kinds that are about pore pressures (not used by a phase that takes its pressures from the previous phase)
WATER_KINDS = ("water_conditions", "flow_bc", "global_water", "flow_model_bc")
PORE_PRESSURES_FROM_PREVIOUS = 1  # Phase.PorePresCalcType: the phase takes the previous phase's pore pressures
NOT_USED = "(not used)"  # shown for a value the object's Behaviour or Distribution does not use in that phase
# the properties that decide which other values of an object are used
GOVERNING = {"flow_bc": ("Active", "Behaviour", "Distribution"), "line_load": ("Distribution",), "anchor": ("AdjustPrestress",), "water_conditions": ("Conditions",),
             "line_displacement": ("Distribution",)}


def props_for_kind(kind):
    for name, _, props in CATALOG:
        if name == kind:
            return props
    return None


def props_of(item, props):
    """The catalogue's properties as they apply to one object: optional ones ("name?") only if it has them."""

    out = []
    for prop in props:
        if prop.endswith("?"):
            prop = prop[:-1]
            try:
                getattr(item, prop)
            except Exception:
                continue
        out.append(prop)
    return out


def governs(kind, prop):
    return prop in GOVERNING.get(kind, ())


def _bare(text):
    return "".join(c for c in text.lower() if c.isalnum())


def _norm(value):
    return value.replace(" ", "").lower() if isinstance(value, str) else ""


def uses_values(mode):
    """Whether a flow boundary with this Behaviour uses any value (seepage and closed boundaries use none)."""

    return _norm(mode.get("Behaviour")) not in ("seepage", "closed")


def used(kind, prop, mode):
    """Whether an object uses this value, given its governing values in the phase (mode: {"Behaviour": ...,
    "Distribution": ...} as read). Unknown or unread modes count as used, so nothing is hidden by a guess.

    Flow boundaries: "Head" uses heads, the inflow/outflow-type behaviours use discharges, seepage and closed use
    neither; "Uniform" uses Href (Discharge/Qref), "Start/end values" h_start/h_end (q_start/q_end), "Vertical
    increment"/"Horizontal increment" Href, Hinc and RefPos (Qref, Qinc, RefPos). An inactive boundary uses none of
    its values; other values (TimeDependency ...) count as used. Line loads and displacements: the *_end values only when the
    distribution is not uniform."""

    if governs(kind, prop):
        return True
    if kind == "flow_bc":
        if mode.get("Active") is False:
            return False  # an inactive boundary acts on nothing: none of its values is used
        if prop in _FLOW_LIMITS:
            return _norm(mode.get("Behaviour")) in ("", "infiltration")
        if prop not in _FLOW_HEAD and prop not in _FLOW_DISCHARGE and prop != "RefPos":
            return True  # TimeDependency, HeadFunction ...: not judged here
        behaviour, distribution = _norm(mode.get("Behaviour")), _norm(mode.get("Distribution"))
        if behaviour in ("seepage", "closed"):
            return False
        if behaviour == "head" and prop in _FLOW_DISCHARGE:
            return False
        if behaviour and behaviour != "head" and prop in _FLOW_HEAD:
            return False
        if "start" in distribution:
            return prop in ("h_start", "h_end", "q_start", "q_end")
        if "incr" in distribution:
            return prop in ("Href", "Hinc", "RefPos", "Discharge", "Qref", "Qinc")
        if "uniform" in distribution:
            return prop in ("Href", "Discharge", "Qref")
        return True
    if kind == "water_conditions" and prop in ("Level", "Pref", "Pinc", "RefPos"):
        conditions = _norm(mode.get("Conditions"))
        if not conditions:
            return True
        return conditions in ("head", "customlevel") if prop == "Level" else conditions.startswith("user")
    if kind == "anchor" and prop == "PrestressForce":  # the prestress acts only where it is adjusted
        return mode.get("AdjustPrestress") is not False
    if kind in ("line_load", "line_displacement") and prop.endswith("_end"):
        return _norm(mode.get("Distribution")) != "uniform"
    return True


def kind_of(item):
    """The staging kind of an object from its members (for set_values notes), or None."""

    try:
        names = set(dir(item))
    except Exception:
        return None
    if {"Behaviour", "Distribution", "h_start"} <= names:
        return "flow_bc"
    if {"Distribution", "qx_start"} <= names:
        return "line_load"
    if {"Distribution", "ux_start"} <= names or {"Distribution", "uy_start"} <= names:
        return "line_displacement"
    if "Conditions" in names:
        return "water_conditions"
    if "ActiveInFlow" in names:
        return "interface"
    if "BoundaryXMin" in names and v.name_of(item) == "GroundwaterFlow":  # Deformations has the same members
        return "flow_model_bc"
    if {"AdjustPrestress", "PrestressForce"} <= names:
        return "anchor"
    return None


def mode_at(kind, item, phase, parents=None):
    """{governing property: the value that applies at the phase (own or inherited)}."""

    mode = {}
    for prop in GOVERNING.get(kind, ()):
        try:
            mode[prop] = effective(item, prop, phase, parents)[0]
        except HelperError:
            pass
    return mode


def selection(kinds=None, properties=None):
    """[(kind, collections, props)] for the requested kinds; properties may override per kind."""

    kinds = kinds or list(KINDS)
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        raise HelperError("INVALID_ARGUMENT", "Unknown kinds %s; use any of %s." % (unknown, ", ".join(KINDS)))
    out = []
    for kind, collections, props in CATALOG:
        if kind in kinds:
            if properties and kind in properties:
                props = tuple(properties[kind])
            out.append((kind, collections, props))
    return out


def objects(g, kind, collections):
    from .ops_inspect import water_conditions, _items  # late import: ops_inspect imports nothing from here
    if collections is None:
        return [item for _, _, item in water_conditions(g)]
    if all(c.startswith("=") for c in collections):
        found = []
        for c in collections:
            try:
                found.append(getattr(g, c[1:]))
            except Exception:
                pass
        return found
    return [item for _, _, item in _items(g, collections)]


def cell(item, prop_name, phase):
    """(value as JSON, the raw PLAXIS value) of one staged property at one phase."""

    try:
        prop = getattr(item, prop_name)
    except Exception:
        raise HelperError("NOT_FOUND", "%s has no property %r." % (v.name_of(item) or "The object", prop_name))
    try:
        raw = prop[phase]
    except Exception as exc:
        raise from_plaxis(exc, "%s.%s cannot be read at %s." % (v.name_of(item), prop_name, v.name_of(phase)))
    return v.plain(raw), raw


def inherited(item, prop_name, phase, parents=None, max_depth=200):
    """Walk PreviousPhase up until the property has a value: (value, raw, phase name) or (None, None, None)."""

    parents = parents if parents is not None else {}
    current = phase
    for _ in range(max_depth):
        key = v.name_of(current)
        if key not in parents:
            parents[key] = v.get(current, "PreviousPhase")
        parent = parents[key]
        if parent is None:
            return None, None, None
        try:
            value, raw = cell(item, prop_name, parent)
        except HelperError:
            return None, None, None
        if value is not None:
            return value, raw, v.name_of(parent)
        current = parent
    return None, None, None


def effective(item, prop_name, phase, parents=None):
    """The value that applies in a phase: its own, else the inherited one. (value, raw, from_phase)."""

    value, raw = cell(item, prop_name, phase)
    if value is not None:
        return value, raw, v.name_of(phase)
    return inherited(item, prop_name, phase, parents)


def writable(raw):
    """A value read from a staged property, as PLAXIS accepts it back. A staged read returns scalars as value
    proxies with their own id; written to another phase, PLAXIS answers "Unknown object". Only real objects
    (materials, load labels) are passed on as objects."""

    if v.name_of(raw):
        return raw
    if hasattr(raw, "value"):
        try:
            return raw.value
        except Exception:
            return raw
    return raw


def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)), abs(float(b)))
        except (TypeError, ValueError):
            return False
    if isinstance(a, str) and isinstance(b, str):  # "Mohr-Coulomb" and PLAXIS's "mohrcoulomb" are the same
        return _bare(a) == _bare(b)
    return a == b


def write(g, item, prop_name, phase, value):
    """Set one staged value; returns the method that worked. setproperties first, then PLAXIS's grouped forms."""

    if prop_name == "GlobalWaterLevel":
        try:
            g.setglobalwaterlevel(value, phase)
            return "setglobalwaterlevel"
        except Exception:
            pass
    try:
        item.setproperties(prop_name, phase, value)
        return "setproperties"
    except Exception as first:
        try:
            if prop_name == "Active" and isinstance(value, bool):
                (g.activate if value else g.deactivate)([item], [phase])
                return "activate" if value else "deactivate"
            g.set([getattr(item, prop_name)], phase, value)
            return "set"
        except Exception as second:
            texts = [_text(first), _text(second)]
            raise HelperError("PLAXIS_ERROR", "PLAXIS refused %s.%s at %s: %s%s" % (
                v.name_of(item), prop_name, v.name_of(phase), texts[0],
                "" if texts[0] == texts[1] else " (and the grouped form: %s)." % texts[1]))


def _text(exc):
    from .errors import plaxis_text
    return plaxis_text(exc)
