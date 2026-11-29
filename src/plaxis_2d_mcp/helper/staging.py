"""Staged (phase-dependent) values: what is staged, reading a cell, the inherited value, writing one."""

from .errors import HelperError, from_plaxis
from . import values as v

# kind -> (collections, staged properties). Water conditions are found through the soils (see
# ops_inspect.water_conditions). Conditions comes before Active: setting Conditions changes Active.
CATALOG = (
    ("soil", ("Soils",), ("Active", "Material")),
    ("water_conditions", None, ("Conditions", "Active")),
    ("flow_bc", ("GroundwaterFlowBCs",), ("Active", "Behaviour", "Href")),
    ("interface", ("Interfaces",), ("Active", "ActiveInFlow", "Permeable")),
    ("line_load", ("LineLoads",), ("Active", "LoadFactorLabel", "qx_start", "qy_start", "qx_end", "qy_end")),
    ("point_load", ("PointLoads",), ("Active", "LoadFactorLabel", "Fx", "Fy")),
    ("line_displacement", ("LineDisplacements",), ("Active",)),
    ("plate", ("Plates",), ("Active", "Material")),
    ("anchor", ("NodeToNodeAnchors", "FixedEndAnchors"), ("Active", "Material", "AdjustPrestress",
                                                          "PrestressForce")),
    ("embedded_beam", ("EmbeddedBeamRows", "EmbeddedBeams"), ("Active", "Material")),
    ("geogrid", ("Geogrids",), ("Active", "Material")),
)
KINDS = tuple(kind for kind, _, _ in CATALOG)
PORE_PRESSURES_FROM_PREVIOUS = 1  # Phase.PorePresCalcType: the phase takes the previous phase's pore pressures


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
    if isinstance(a, str) and isinstance(b, str):
        return a.replace(" ", "").lower() == b.replace(" ", "").lower()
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
            raise HelperError("PLAXIS_ERROR", "PLAXIS refused %s.%s at %s: %s (and the grouped form: %s)."
                              % (v.name_of(item), prop_name, v.name_of(phase), _text(first), _text(second)))


def _text(exc):
    from .errors import plaxis_text
    return plaxis_text(exc)
