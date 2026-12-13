"""Tunnels in PLAXIS Input: create one with its lining, and describe the tunnels of a model.

Seen live (PLAXIS 2D 2025.1):
- `tunnel(x, y)` places the tunnel's reference point; a circular cross-section starts there and its centre lies
  one radius above it (axis 2), so the tool moves the tunnel until the cross-section's box is centred on the
  wanted centre.
- A circular cross-section has two half-circle arc segments; setting Segments[0].ArcProperties.Radius sets both.
- `generatetunnel` makes one slice segment (TCS_n_Polycurve_k) per segment. Lining features are made on the slice
  segments (plate, posinterface, neginterface, contraction), and `generatetunnel` again turns them into model
  features (Plate_n, PositiveInterface_n, NegativeInterface_n, LineContraction_n), answered in that order per
  segment after its Polycurve_n.
- Tunnels are listed by g.Tunnels only in structures mode (in staged construction g.Tunnels lists the lining's
  cut polycurves). In staged construction `activate(Tunnel_1, phase)` switches every lining feature on; the
  features are split into pieces (Plate_1_1 ...), which hold the staged values; line contractions have a staged
  `C` (contraction in %) and Behaviour "tunnelcontraction".
"""

from .errors import HelperError, from_plaxis, plaxis_text
from .session import READ, WRITE
from . import values as v
from .ops_edit import go_to, _require_input

_LINING = (("plate", "plate"), ("positive_interface", "posinterface"), ("negative_interface", "neginterface"),
           ("contraction", "contraction"))
_FEATURE_PREFIX = {"Plate": "plate", "PositiveInterface": "positive_interface",
                   "NegativeInterface": "negative_interface", "LineContraction": "contraction"}


def _box(obj):
    box = v.get(obj, "BoundingBox")
    if box is None:
        return None
    out = {}
    for key, name in (("xmin", "xMin"), ("xmax", "xMax"), ("ymin", "yMin"), ("ymax", "yMax")):
        value = v.get(box, name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        out[key] = float(value)
    return out


def _centre(box):
    return [round((box["xmin"] + box["xmax"]) / 2, 6), round((box["ymin"] + box["ymax"]) / 2, 6)]


def _features_from_reply(reply):
    """generatetunnel's answer -> [{"polycurve": Polycurve_n, "plate": Plate_n, ...}] per slice segment."""

    rows, row = [], None
    for item in reply if isinstance(reply, (list, tuple)) else [reply]:
        name = v.name_of(item) or ""
        if name.startswith("Polycurve_"):
            row = {"polycurve": name}
            rows.append(row)
            continue
        prefix = name.rsplit("_", 1)[0]
        if row is not None and prefix in _FEATURE_PREFIX:
            row[_FEATURE_PREFIX[prefix]] = name
    return rows


def create_tunnel(s, args):
    _require_input(s)
    g = s.g
    centre = args.get("center")
    if not (isinstance(centre, (list, tuple)) and len(centre) == 2):
        raise HelperError("INVALID_ARGUMENT", "center is [x, y] of the tunnel's centre.")
    xc, yc = float(centre[0]), float(centre[1])
    shape = (args.get("shape") or "circular").lower()
    radius = args.get("radius")
    if shape == "circular" and not (isinstance(radius, (int, float)) and radius > 0):
        raise HelperError("INVALID_ARGUMENT", "A circular tunnel needs radius > 0 (m).")
    lining = args.get("lining")
    lining = ["plate", "positive_interface", "negative_interface", "contraction"] if lining is None else list(lining)
    unknown = [k for k in lining if k not in dict(_LINING)]
    if unknown:
        raise HelperError("INVALID_ARGUMENT", "lining takes %s, not %s." % (", ".join(k for k, _ in _LINING), unknown))
    material = v.resolve(g, args["material"]) if args.get("material") else None
    if material is not None and "plate" not in lining:
        raise HelperError("INVALID_ARGUMENT", "material is the lining plate's material: include \"plate\" in lining.")

    go_to(g, "structures")
    try:
        reply = g.tunnel(xc, yc)
    except Exception as exc:
        raise from_plaxis(exc, "PLAXIS could not create the tunnel.")
    tunnel = next((t for t in (reply if isinstance(reply, (list, tuple)) else [reply]) if v.name_of(t)), None)
    if tunnel is None:
        raise HelperError("PLAXIS_ERROR", "PLAXIS answered %r instead of a tunnel." % v.plain(reply))
    out = {"tunnel": v.name_of(tunnel)}
    try:
        section = tunnel.CrossSection
        if shape == "circular":
            g.set(section.ShapeType, "Circular")
            g.set(section.Segments[0].ArcProperties.Radius, float(radius))
        else:
            g.set(section.ShapeType, args.get("shape"))
        for key, value in (args.get("cross_section") or {}).items():
            g.set(getattr(section, key), value)
        g.generatetunnel(tunnel)
        box = _box(section)
        if box:  # the reference point is not the centre: move the tunnel so the shape is centred where asked
            dx, dy = xc - (box["xmin"] + box["xmax"]) / 2, yc - (box["ymin"] + box["ymax"]) / 2
            if abs(dx) > 1e-9 or abs(dy) > 1e-9:
                g.set(tunnel.x, float(v.get(tunnel, "x")) + dx)
                g.set(tunnel.y, float(v.get(tunnel, "y")) + dy)
                g.generatetunnel(tunnel)
        slices = list(tunnel.SliceSegments)
        for key, command in _LINING:
            if key in lining:
                getattr(g, command)(slices)
        if material is not None:
            g.setmaterial([s_.Plate for s_ in tunnel.SliceSegments], material)
        reply = g.generatetunnel(tunnel)
    except HelperError:
        raise
    except Exception as exc:
        out["error"] = plaxis_text(exc)
        out["note"] = ("The tunnel object %s exists but is not complete; fix it with set_values/run_command on its "
                       "CrossSection, or delete it (run_command delete)." % out["tunnel"])
        return out
    if args.get("name"):
        try:
            g.rename(tunnel, args["name"])
            out["tunnel"] = v.name_of(tunnel)
        except Exception as exc:
            out["rename_error"] = plaxis_text(exc)
    out.update(describe_tunnel(g, tunnel))
    out["segments_features"] = _features_from_reply(reply)
    out["note"] = ("Lining features are model features (Plate_n ...); in staged construction they are split into "
                   "pieces (Plate_n_1 ...). Activate the whole lining with set_active(objects=[\"%s\"], ...), set the "
                   "contraction per phase with set_values(path=\"LineContraction_n\", property=\"C\", value=<%%>), and "
                   "remove the soil inside (list_objects(kind=\"soil\", phase=..., x_range/y_range of the tunnel))."
                   % out["tunnel"])
    return out


def describe_tunnel(g, tunnel):
    """Centre, size, shape and lining of one tunnel (structures mode)."""

    section = v.get(tunnel, "CrossSection")
    out = {"reference_point": [v.get(tunnel, "x"), v.get(tunnel, "y")]}
    box = _box(section) if section is not None else None
    if box:
        out["center"] = _centre(box)
        out["bbox"] = box
        out["width"], out["height"] = round(box["xmax"] - box["xmin"], 6), round(box["ymax"] - box["ymin"], 6)
    if section is not None:
        out["shape"] = v.shown(section, "ShapeType")
        out["whole_half"] = v.shown(section, "WholeHalfMode")
        segments = []
        for segment in list(v.get(section, "Segments") or []):
            row = {"type": v.shown(segment, "SegmentType")}
            arc = v.get(segment, "ArcProperties")
            if row["type"] == "arc" and arc is not None:
                row.update(radius=v.get(arc, "Radius"), angle=v.get(arc, "CentralAngle"))
            line = v.get(segment, "LineProperties")
            if row["type"] == "line" and line is not None:
                row["length"] = v.get(line, "Length")
            segments.append(row)
        out["segments"] = segments
        radii = sorted(set(r["radius"] for r in segments if r.get("radius") is not None))
        if len(radii) == 1:
            out["radius"] = radii[0]
    lining = []
    for slice_ in list(v.get(tunnel, "SliceSegments") or []):
        names = [v.name_of(f) for f in (v.get(slice_, "UserFeatures") or [])]
        lining.append(sorted({_FEATURE_PREFIX.get(n.split("_")[-2], n) for n in names if n and "_" in n}))
    out["lining_per_segment"] = lining
    if box:
        out["model_features"] = _model_features(g, box)
    modified = v.get(tunnel, "IsModifiedAfterGeneration")
    if modified:
        out["note"] = ("PLAXIS flags this tunnel as changed since it was last generated (IsModifiedAfterGeneration). "
                       "If its cross-section or lining was changed on purpose, run_command(command=\"generatetunnel\", "
                       "path=\"%s\") applies it; otherwise leave it: regenerating rebuilds its lines, which needs a "
                       "new mesh and recalculation." % v.name_of(tunnel))
    return out


def _model_features(g, box, tolerance=1e-3):
    """The model's lining features (Plate_n, LineContraction_n ...) on polycurves inside the tunnel's box."""

    found = {}
    for curve in list(v.get(g, "Polycurves") or []):
        cb = _box(curve)
        if not cb or cb["xmin"] < box["xmin"] - tolerance or cb["xmax"] > box["xmax"] + tolerance or \
                cb["ymin"] < box["ymin"] - tolerance or cb["ymax"] > box["ymax"] + tolerance:
            continue
        lining = False
        for feature in v.get(curve, "UserFeatures") or []:
            name = v.name_of(feature) or ""
            kind = _FEATURE_PREFIX.get(name.rsplit("_", 1)[0])
            if kind:
                lining = True
                found.setdefault(kind, []).append(name)
                if kind == "plate":
                    material = v.get(feature, "Material")
                    if material is not None and v.name_of(material):
                        entry = {"name": v.name_of(material),
                                 "identification": v.plain(v.get(material, "Identification"))}
                        found.setdefault("plate_material", [])
                        if entry not in found["plate_material"]:
                            found["plate_material"].append(entry)
        if lining and v.name_of(curve):
            found.setdefault("polycurve", []).append(v.name_of(curve))
    return {k: (sorted(names) if k != "plate_material" else names) for k, names in found.items()}


def list_tunnels(s, args):
    _require_input(s)
    g = s.g
    go_to(g, "structures")  # g.Tunnels lists the tunnels themselves only in structures mode
    rows = []
    for tunnel in list(v.get(g, "Tunnels") or []):
        row = {"name": v.name_of(tunnel)}
        try:
            row.update(describe_tunnel(g, tunnel))
        except Exception as exc:
            row["error"] = plaxis_text(exc)
        rows.append(row)
    out = {"count": len(rows), "tunnels": rows, "mode": "structures"}
    if not rows:
        out["note"] = "No tunnel in this model (create_tunnel makes one)."
    return out


def register(s):
    s.register("create_tunnel", create_tunnel, WRITE)
    s.register("list_tunnels", list_tunnels, WRITE)  # switches PLAXIS's mode
