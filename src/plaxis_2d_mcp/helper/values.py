"""Turning PLAXIS objects and values into plain JSON, and dotted paths back into objects."""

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

    text = getattr(value, "strvalue", None)
    try:
        text = text() if callable(text) else text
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


def resolve(root, path):
    """The object at a dotted path below the PLAXIS global object."""

    current = root
    walked = []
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
            raise HelperError("NOT_FOUND", "%s has no %r." % (".".join(str(w) for w in walked) or "The model",
                                                              token))
        walked.append(token)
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


def describe(obj, limit=80):
    """A short description of an object: its name, type and readable property values."""

    out = {"ref": name_of(obj), "type": plain(get(obj, "TypeName"))}
    properties, skipped = {}, []
    for name in members(obj):
        if name in _SKIP_MEMBERS or not name[:1].isupper():
            continue
        if len(properties) >= limit:
            skipped.append(name)
            continue
        try:
            raw = getattr(obj, name)
        except Exception:
            continue
        shown = plain(raw)
        if isinstance(shown, list) and len(shown) > 20:
            shown = {"count": len(shown), "first": shown[:5]}
        properties[name] = shown
    out["properties"] = properties
    if skipped:
        out["not_shown"] = skipped
    return out


def staged_value(obj, prop_name, phase):
    """The value of a phase-dependent (staged) property at one phase; None when unset there."""

    try:
        prop = getattr(obj, prop_name)
    except Exception:
        raise HelperError("NOT_FOUND", "%s has no property %r." % (name_of(obj) or "The object", prop_name))
    try:
        return plain(prop[phase])
    except Exception as exc:
        # never fall back to the property's non-staged value: it would look like the phase's value
        from .errors import plaxis_text
        raise HelperError("NOT_STAGED", "%s.%s has no value per phase (%s); read it without phases."
                          % (name_of(obj) or "The object", prop_name, plaxis_text(exc)))
