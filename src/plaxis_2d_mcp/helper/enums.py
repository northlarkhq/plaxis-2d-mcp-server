"""A fix for plxscripting's enumeration cache.

plxscripting keeps one enumeration class (the table of value names) per enumeration *type name*, e.g.
"enum.BoundaryXMin". PLAXIS reuses type names for different tables: Deformations.BoundaryXMin (free, normally
fixed, fully fixed ...) and GroundwaterFlow.BoundaryXMin (open, closed ...) are both "enum.BoundaryXMin". Whichever
is read first fixes the table for the whole connection, so the other reads back with the wrong words ("open" for
a normally fixed boundary) or fails with "Invalid enum value '4'". Water-condition Conditions has the same
problem.

patch(server) makes the cache key the enumeration's own GUID (the table PLAXIS gives for that value), and reuses
one class per distinct (name, table), so equal tables still share a class."""

_ATTR = "_Server__proxy_factory"


def patch(server):
    """Install the GUID-keyed enumeration cache on a plxscripting server. Returns True if it was installed."""

    factory = getattr(server, _ATTR, None)
    original = getattr(factory, "_create_proxy_enumeration", None)
    if factory is None or original is None or getattr(factory, "_plaxis_mcp_enum_patch", False):
        return False
    by_guid, by_table = {}, {}

    def create(guid, name):
        cls = by_guid.get(guid)
        if cls is not None:
            return cls
        try:
            response = factory._connection.request_enumeration(guid)
            table = factory._handle_enumeration_request(response["queries"][guid]) if "queries" in response \
                else None
        except Exception:
            table = None
        if not isinstance(table, dict):
            return original(guid, name)  # PLAXIS did not answer per value: keep plxscripting's behaviour
        key = (name, tuple(sorted(table.items())))
        cls = by_table.get(key)
        if cls is None:
            cls = _enum_class(factory, name, table)
            by_table[key] = cls
        by_guid[guid] = cls
        return cls

    factory._create_proxy_enumeration = create
    factory._plaxis_mcp_enum_patch = True
    return True


def _enum_class(factory, name, table):
    try:
        from plxscripting.plxproxy import PlxProxyIPEnumeration
    except ImportError:  # the test double of plxscripting
        PlxProxyIPEnumeration = object

    class PlxProxyIPEnumerationLocal(PlxProxyIPEnumeration):
        pass

    for key, val in table.items():
        setattr(PlxProxyIPEnumerationLocal, "".join(c for c in key if ord(c) < 128), val)
    PlxProxyIPEnumerationLocal.__name__ = name
    return PlxProxyIPEnumerationLocal
