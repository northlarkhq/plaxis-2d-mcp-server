"""Turning PLAXIS objects and values into plain JSON, and dotted paths back into objects."""

import inspect as _inspect
import math
import re

from .errors import HelperError

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOKEN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)|\[(-?\d+)\]|(\.)")


def member(obj, name):
    """(present, value) for one member; the value is unwrapped from PLAXIS's property proxy."""

    try:
        value = getattr(obj, name)
    except Exception:
        return False, None
    if hasattr(value, "value"):
        try:
            return True, value.value
        except Exception:
            return True, None
    return True, value


def refresh(obj):
    """Make plxscripting fetch the object's member list again. It reads the list once per object and keeps it, so
    members that appear later (an anchor material's EA after MaterialType is set to Elastic) stay invisible."""

    try:
        if isinstance(getattr(obj, "__dict__", {}).get("_attr_cache"), dict):
            obj.__dict__["_attr_cache"] = {}
            return True
    except Exception:
        pass
    return False


def get(obj, name, default=None):
    present, value = member(obj, name)
    return value if present else default


def shown(obj, name, default=None):
    """A property as text/number for showing: enumerations by their PLAXIS text ("Hardening soil")."""

    try:
        raw = getattr(obj, name)
    except Exception:
        return default
    return plain(raw)


def name_of(obj):
    """The object's PLAXIS name when it can be used as a reference, else None."""

    if obj is None or isinstance(obj, (str, bool, int, float)):
        return None
    name = get(obj, "Name")
    if hasattr(name, "value"):
        name = name.value
    return name if isinstance(name, str) and _NAME.match(name) else None


def enum_text(value):
    """The text of an enumerated value (e.g. "dry" for water conditions), or None."""

    try:  # strvalue is a property that raises ValueError for a value missing from its table
        text = value.strvalue
        text = text() if callable(text) else text
    except AttributeError:
        return None
    except Exception:  # an enumeration whose value has no name: show the number rather than fail the reply
        try:
            return "(enumeration value %s)" % value.value
        except Exception:
            return None
    return text if isinstance(text, str) else None


def plain(value, depth=0):
    """A JSON-safe value: numbers, text, booleans, {"ref": name} for objects, lists."""

    if depth > 4:
        return "..."
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    text = enum_text(value)
    if text is not None:
        return text
    if isinstance(value, (list, tuple)):
        return [plain(v, depth + 1) for v in value[:2000]]
    name = name_of(value)
    if name is not None:
        return {"ref": name}
    if hasattr(value, "value"):
        try:
            return plain(value.value, depth + 1)
        except Exception:
            return None
    try:
        items = list(value)
    except Exception:
        return str(value)[:200]
    return [plain(v, depth + 1) for v in items[:2000]]


def parse_path(path):
    """"Phase_12.Deform.MaxSteps" or "Soils[3].Material" -> tokens (names and indices)."""

    if not isinstance(path, str) or not path.strip():
        raise HelperError("INVALID_PATH", "A path such as \"Phase_12.Deform.MaxSteps\" is required.")
    tokens, position = [], 0
    path = path.strip()
    while position < len(path):
        match = _TOKEN.match(path, position)
        if not match:
            raise HelperError("INVALID_PATH", "Cannot read %r at %r." % (path, path[position:]))
        if match.group(1):
            tokens.append(match.group(1))
        elif match.group(2):
            tokens.append(int(match.group(2)))
        position = match.end()
    if not tokens:
        raise HelperError("INVALID_PATH", "Empty path.")
    return tokens


def resolve(root, path, base=None):
    """The object at a dotted path below the PLAXIS global object (or below `root`, named `base` in errors)."""

    current = root
    walked = [base] if base else []
    for token in parse_path(path):
        try:
            if isinstance(token, int):
                current = list(current)[token]
            else:
                if token.startswith("_"):
                    raise HelperError("INVALID_PATH", "Private members are not reachable: %r." % token)
                current = getattr(current, token)
        except HelperError:
            raise
        except Exception:
            if is_staged(current) and len(walked) > 0:
                raise HelperError("NEEDS_PHASE", "%s has a value per phase: give phases to read %s of it."
                                  % (".".join(str(w) for w in walked), token))
            raise HelperError("NOT_FOUND", "%s has no %r." % (".".join(str(w) for w in walked) or "The model",
                                                              token))
        walked.append(token)
    if walked and is_command(current):  # names are matched without case: "Echo" must not pass for an object
        raise HelperError("NOT_FOUND", "%s is a PLAXIS command, not an object or property; run_command runs it."
                          % ".".join(str(w) for w in walked))
    return current


def resolve_argument(root, value):
    """A tool argument as PLAXIS expects it: {"ref": path} -> object, lists element-wise."""

    if isinstance(value, dict) and set(value) == {"ref"}:
        return resolve(root, value["ref"])
    if isinstance(value, list):
        return [resolve_argument(root, v) for v in value]
    if isinstance(value, tuple):
        return tuple(resolve_argument(root, v) for v in value)
    return value


def members(obj):
    """Public member names (attributes and commands) of a PLAXIS object."""

    try:
        names = dir(obj)
    except Exception:
        return []
    return sorted(n for n in names if isinstance(n, str) and n and not n.startswith("_"))


_SKIP_MEMBERS = frozenset(("attr_cache", "commands", "dump", "echo", "get_cmd_line_repr", "get_equivalent",
                           "info", "multiply", "observers", "plx_type", "rename", "set", "setproperties",
                           "getmetadata", "setmetadata", "ITER_CACHE_COUNT", "Metadata", "UserFeatures",
                           "Comments"))
STAGED_NOTE = ("Staged properties have a value per phase: read them with read_values(paths=[object], "
               "properties=[...], phases=[...]). The value shown without a phase is not any phase's value.")


def is_command(raw):
    """A PLAXIS command (plxscripting's method proxy, or a plain Python callable), not a property."""

    return type(raw).__name__ == "PlxProxyObjectMethod" or _inspect.isroutine(raw)


def is_staged(raw):
    """A phase-dependent property proxy (read it as prop[phase])."""

    return type(raw).__name__ == "PlxProxyIPStaged"


def split_members(obj):
    """(properties, commands, staged) of an object. PLAXIS has lower-case properties too (h_start, qx_start,
    x_end ...), so the kind is told by what the member is, not by its first letter. A member that cannot be
    read counts as a command, as before."""

    properties, commands, staged = [], [], []
    for name in members(obj):
        try:
            raw = getattr(obj, name)
        except Exception:
            (properties if name[:1].isupper() else commands).append(name)
            continue
        if is_command(raw):
            commands.append(name)
            continue
        properties.append(name)
        if is_staged(raw):
            staged.append(name)
    return properties, commands, staged


def describe(obj, limit=80):
    """A short description of an object: its name, type and readable property values (lower-case properties
    such as h_start included); staged properties are also listed by name, since their value needs a phase."""

    out = {"ref": name_of(obj), "type": plain(get(obj, "TypeName"))}
    properties, skipped, staged = {}, [], []
    for name in members(obj):
        if name in _SKIP_MEMBERS:
            continue
        try:
            raw = getattr(obj, name)
        except Exception:
            continue
        if is_command(raw):
            continue
        if len(properties) >= limit:
            skipped.append(name)
            continue
        if is_staged(raw):
            staged.append(name)
        shown = plain(raw)
        if isinstance(shown, list) and len(shown) > 20:
            shown = {"count": len(shown), "first": shown[:5]}
        properties[name] = shown
    out["properties"] = properties
    if staged:
        out["staged"] = staged
        out["staged_note"] = STAGED_NOTE
    if skipped:
        out["not_shown"] = skipped
    return out


def describe_value(raw):
    """What inspect shows for a path that ends at a property rather than an object (e.g. "GWFlowBaseBC_3.h_start"):
    its value, or for a staged property how to read it per phase."""

    if is_staged(raw):
        return {"staged": True, "note": STAGED_NOTE}
    return {"value": plain(raw)}


def staged_value(obj, prop_name, phase):
    """The value of a phase-dependent (staged) property at one phase; None when unset there. The property can be on
    an object below this one ("WaterConditions.Conditions" of a soil cluster), as in set_values."""

    through = None  # the staged reference passed on the way ("Material" of "Material.EI")
    if "." in prop_name:
        below, prop_name = prop_name.rsplit(".", 1)
        for part in below.split("."):
            holder, obj = obj, resolve(obj, part, base=name_of(obj))
            if is_staged(obj):
                through = "%s.%s" % (name_of(holder) or "The object", part)
                try:
                    obj = obj[phase]
                except Exception:
                    obj = None
                if obj is None:
                    return None  # not set in this phase, like any null staged value
    try:
        prop = getattr(obj, prop_name)
    except Exception:
        raise HelperError("NOT_FOUND", "%s has no property %r." % (name_of(obj) or "The object", prop_name))
    if is_command(prop):
        raise HelperError("NOT_FOUND", "%s.%s is a PLAXIS command, not a property; run_command runs it."
                          % (name_of(obj) or "The object", prop_name))
    if through and not is_staged(prop):  # a plain value of the object that applies in this phase
        return plain(prop)
    try:
        return plain(prop[phase])
    except Exception as exc:
        # never fall back to the property's non-staged value: it would look like the phase's value
        from .errors import plaxis_text
        text = plaxis_text(exc)
        python = "subscriptable" in text or "indices must be" in text  # says nothing to a PLAXIS user
        raise HelperError("NOT_STAGED", "%s.%s has no value per phase%s; read it without phases."
                          % (name_of(obj) or "The object", prop_name, "" if python else " (%s)" % text))
