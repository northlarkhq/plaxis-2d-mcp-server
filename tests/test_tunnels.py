"""Tunnel helpers that do not need PLAXIS."""

import pytest

from plaxis_2d_mcp.helper import ops_tunnel
from plaxis_2d_mcp.helper.errors import HelperError


class _Obj:
    def __init__(self, name, **attrs):
        self.Name = name
        self.__dict__.update(attrs)


class _Box:
    def __init__(self, xmin, xmax, ymin, ymax):
        self.xMin, self.xMax, self.yMin, self.yMax = xmin, xmax, ymin, ymax


def test_generatetunnel_reply_is_grouped_per_segment():
    reply = [_Obj(n) for n in ("Polycurve_1", "Plate_1", "PositiveInterface_1", "NegativeInterface_1",
                               "LineContraction_1", "Polycurve_2", "Plate_2", "LineContraction_2")]
    rows = ops_tunnel._features_from_reply(reply)
    assert rows == [
        {"polycurve": "Polycurve_1", "plate": "Plate_1", "positive_interface": "PositiveInterface_1",
         "negative_interface": "NegativeInterface_1", "contraction": "LineContraction_1"},
        {"polycurve": "Polycurve_2", "plate": "Plate_2", "contraction": "LineContraction_2"},
    ]


def test_box_and_centre():
    box = ops_tunnel._box(_Obj("Polycurve_1", BoundingBox=_Box(6.825, 13.175, -18.175, -11.825)))
    assert ops_tunnel._centre(box) == [10.0, -15.0]
    assert ops_tunnel._box(_Obj("Polycurve_1", BoundingBox=None)) is None


def test_model_features_inside_the_tunnel_box():
    inside = _Obj("Polycurve_3", BoundingBox=_Box(-3, 0, -15, -9),
                  UserFeatures=[_Obj("Plate_3"), _Obj("LineContraction_3")])
    outside = _Obj("Polycurve_9", BoundingBox=_Box(5, 8, -15, -9), UserFeatures=[_Obj("Plate_9")])
    g = _Obj("g", Polycurves=[inside, outside])
    found = ops_tunnel._model_features(g, {"xmin": -3, "xmax": 3, "ymin": -15, "ymax": -9})
    assert found == {"plate": ["Plate_3"], "contraction": ["LineContraction_3"], "polycurve": ["Polycurve_3"]}


class _Session:
    is_output = False
    g = None


@pytest.mark.parametrize("args, text", [
    ({"radius": 3}, "center"),
    ({"center": [0, -10]}, "radius"),
    ({"center": [0, -10], "radius": 3, "lining": ["plate", "shell"]}, "lining takes"),
])
def test_create_tunnel_checks_its_arguments(args, text, monkeypatch):
    monkeypatch.setattr(ops_tunnel, "_require_input", lambda s: None)
    with pytest.raises(HelperError) as info:
        ops_tunnel.create_tunnel(_Session(), args)
    assert text in info.value.message


class _Phase:
    def __init__(self, name, parent=None, should=False):
        self.Name, self.PreviousPhase, self.ShouldCalculate = name, parent, _Flag(should)


class _Flag:
    def __init__(self, value):
        self.value = value


class _G:
    def __init__(self, phases):
        self.Phases = phases

    def set(self, member, value):
        member.value = value


def test_changed_phase_and_its_children_are_marked_for_calculation():
    from plaxis_2d_mcp.helper import ops_edit
    p0 = _Phase("InitialPhase")
    p1 = _Phase("Phase_1", p0)
    p2 = _Phase("Phase_2", p1)
    p3 = _Phase("Phase_3", p2)
    other = _Phase("Phase_4", p1)
    out = ops_edit.mark_for_calculation(_G([p0, p1, p2, p3, other]), [p2])
    assert out["marked_for_calculation"] == ["Phase_2", "Phase_3"]
    assert p3.ShouldCalculate.value is True and other.ShouldCalculate.value is False


def test_result_type_aliases():
    from plaxis_2d_mcp.helper.ops_results import result_type

    class Plate:
        Nx2D, M2D = "nx", "m"

    class Types:
        pass

    g = _Obj("g", ResultTypes=Types)
    Types.Plate = Plate
    assert result_type(g, "Plate.N2D") == "nx" and result_type(g, "Plate.M") == "m"


def test_trough_integral_skips_segments_without_values():
    from plaxis_2d_mcp.helper.ops_results import _integrals
    rows = [[0.0, 0.0, 0.0], [1.0, 0.0, -0.01], [2.0, 0.0, -0.01], [3.0, 0.0, None]]
    out = _integrals(["X", "Y", "Uy"], rows)
    assert out["Uy"]["segments_skipped"] == 1 and abs(out["Uy"]["value"] + 0.015) < 1e-12


def test_trough_integral_without_data_is_null_and_edges_warn():
    from plaxis_2d_mcp.helper.ops_results import _edge_warnings, _integrals
    empty = [[0.0, 0.0, None], [1.0, 0.0, None], [2.0, 0.0, None]]
    assert _integrals(["X", "Y", "Uy"], empty)["Uy"] is None
    trough = [[0.0, 0.0, -0.002], [1.0, 0.0, -0.01], [2.0, 0.0, -0.0001]]
    assert _edge_warnings(["X", "Y", "Uy"], trough) and not _edge_warnings(["X", "Y", "Uy"], [[0.0, 0.0, 0.0], [1.0, 0.0, -0.01], [2.0, 0.0, 0.0]])
