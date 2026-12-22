"""The water part of the phase chain check on small made-up sections, and the rules for values that are not used."""

import pytest

from plaxis_2d_mcp.helper import ops_edit, ops_inspect, staging, water_check


class Named(object):
    def __init__(self, name, **attrs):
        self.Name = name
        self.__dict__.update(attrs)


class Staged(dict):
    def __getitem__(self, phase):
        return self.get(phase.Name, self.get("all"))


def run(monkeypatch, soils, bcs, states, phase="P2", parents=None, types=None, outlines=None, plates=None):
    """soils {name: (x0, x1, y0, y1)}; bcs {name: (x0, x1, y)}; states {phase: {name or (name, property): value}}:
    a soil's or boundary's Active, else a property. Returns the findings for the phase."""

    parents = parents or {"P0": None, "P1": "P0", "P2": "P1"}
    types = dict(dict.fromkeys(parents, "steadystategroundwaterflow"), **(types or {}))
    phases = dict((name, Named(name, PorePresCalcType=1 if "previous" in types[name] else 0)) for name in parents)
    boxes = dict((n, dict(zip(("xmin", "xmax", "ymin", "ymax"), b))) for n, b in soils.items())
    boxes.update((n, dict(xmin=p[0], xmax=p[1], ymin=p[2], ymax=p[2])) for n, p in (plates or {}).items())
    items = dict((n, Named(n)) for n in soils)
    waters = dict((n, Named("W_" + n)) for n in soils)
    monkeypatch.setattr(ops_inspect, "soil_water", lambda g: [(i, items[n], waters[n]) for i, n in enumerate(soils)])
    monkeypatch.setattr(ops_inspect, "bounding_box", lambda item: boxes[item.Name])
    monkeypatch.setattr(water_check, "outline", lambda item, box: (outlines or {}).get(item.Name))
    monkeypatch.setattr(water_check.v, "shown", lambda phase, prop: types[phase.Name])
    flow = dict((n, Named(n, x_start=Staged(all=b[0]), x_end=Staged(all=b[1]), y_start=Staged(all=b[2]),
                          y_end=Staged(all=b[2]))) for n, b in bcs.items())
    cells = [("soil", items[n], "Active") for n in soils] + \
        [("water_conditions", waters[n], "Conditions") for n in soils] + \
        [("flow_bc", flow[n], p) for n in bcs for p in water_check.PROPS["flow_bc"]]
    defaults = {"Behaviour": "head", "Distribution": "uniform", "Hinc": 0.0, "h_start": 0.0, "h_end": 0.0,
                "Conditions": "globallevel"}

    def value(name, index):
        kind, item, prop = cells[index]
        key = item.Name[2:] if kind == "water_conditions" else item.Name
        state = states.get(name, {})
        if (key, prop) in state:
            return state[(key, prop)]
        if prop == "Conditions" and state.get(key) is False:
            return "dry"
        if prop == "Active":
            return state.get(key, kind == "soil")
        if prop == "Href":
            return bcs[key][2]
        return defaults[prop]

    return water_check.build(Named("g", Plates=[Named(n, Active=Staged(all=True)) for n in plates or {}]), cells, value, phases, parents)(phase)


PIT = {"Top": (0, 10, 0, 5), "Below": (0, 10, -10, 0)}
BASE = {"B0": (0, 10, 0), "B5": (0, 10, 5)}


def test_a_clean_dig_has_no_findings(monkeypatch):
    assert run(monkeypatch, PIT, BASE, {"P2": {"Top": False, "B0": True}}) == {}


def test_missing_stale_and_wrong_heads(monkeypatch):
    out = run(monkeypatch, PIT, BASE, {"P2": {"Top": False}})
    assert out["no_head_at_excavation_level"]["levels"] == [{"level": 0, "excavated": ["Top"], "x": [[0, 10]]}]
    out = run(monkeypatch, PIT, BASE, {"P2": {"Top": False, "B0": True, "B5": True}})
    assert list(out) == ["head_above_excavation_level"]
    assert out["head_above_excavation_level"]["boundaries"][0]["flow_bc"] == "B5"
    out = run(monkeypatch, PIT, BASE, {"P2": {"Top": False, "B0": True, ("B0", "Href"): 2.0}})
    assert out["head_not_at_segment_level"] == [{"flow_bc": "B0", "head": 2.0, "segment_y": 0, "x": [0, 10]}]


def test_a_dig_with_previous_pressures_is_judged_at_the_next_flow_phase(monkeypatch):
    # dug in P1, which takes the previous phase's pressures: P2 is the first to need the head
    types = {"P1": "usepressuresfrompreviousphase"}
    states = {"P1": {"Top": False}, "P2": {"Top": False}}
    out = run(monkeypatch, PIT, BASE, states, types=types)
    assert out["no_head_at_excavation_level"]["levels"][0]["dug_earlier"]
    out = run(monkeypatch, PIT, BASE, states)  # P1 calculated flow itself: still open in P2
    assert out["no_head_at_excavation_level"]["levels"][0]["dug_earlier"]


def test_an_earlier_dig_under_a_slab_or_refilled_needs_no_head(monkeypatch):
    states = {"P1": {"Top": False}, "P2": {"Top": False}}
    slab = {"Slab": (0, 10, 0.4)}
    assert "no_head_at_excavation_level" in run(monkeypatch, PIT, BASE, states)
    assert run(monkeypatch, PIT, BASE, states, plates=slab) == {}
    refilled = {"Top": (0, 10, 2, 5), "Fill": (0, 10, 0, 2), "Below": (0, 10, -10, 0)}
    states = {"P1": {"Top": False, "Fill": False}, "P2": {"Top": False}}
    assert run(monkeypatch, refilled, {}, states) == {}


def test_a_dug_cluster_left_wet_is_reported(monkeypatch):
    out = run(monkeypatch, PIT, BASE, {"P2": {"Top": False, "B0": True, ("Top", "Conditions"): "globallevel"}})
    assert out["excavated_clusters_not_dry"]["soils"] == ["Top"]


def test_a_head_elsewhere_in_x_does_not_cover_the_dig(monkeypatch):
    soils = dict(PIT, Side=(20, 30, -10, 0))
    out = run(monkeypatch, soils, {"Far": (20, 30, 0)}, {"P2": {"Top": False, "Far": True}})
    assert out["no_head_at_excavation_level"]["levels"][0]["x"] == [[0, 10]]
    out = run(monkeypatch, soils, {"Half": (0, 6, 0)}, {"P2": {"Top": False, "Half": True}})
    part = out["head_covers_part_of_excavation"]["levels"][0]
    assert part["covered_fraction"] == 0.6 and part["x_without_head"] == [[6, 10]] and part["boundaries"] == ["Half"]


def test_a_berm_is_a_surface_of_its_own(monkeypatch):
    soils = {"Top": (0, 10, 0, 5), "Berm": (0, 3, -4, 0), "Pit": (3, 10, -4, 0), "Below": (0, 10, -10, -4)}
    bcs = {"OnBerm": (0, 3, 0), "InPit": (3, 10, -4)}
    dug = {"Top": False, "Pit": False}
    assert run(monkeypatch, soils, bcs, {"P2": dict(dug, OnBerm=True, InPit=True)}) == {}
    out = run(monkeypatch, soils, bcs, {"P2": dict(dug, InPit=True)})
    assert out["no_head_at_excavation_level"]["levels"] == [{"level": 0, "excavated": ["Top"], "x": [[0, 3]]}]


def test_heads_with_other_distributions_are_judged(monkeypatch):
    state = {"Top": False, "B0": True, ("B0", "Distribution"): "start/endvalues", ("B0", "h_start"): 3.0,
             ("B0", "h_end"): 3.0}
    assert run(monkeypatch, PIT, BASE, {"P2": state})["head_not_at_segment_level"][0]["head"] == 3.0
    varying = dict(state)
    varying[("B0", "h_start")], varying[("B0", "h_end")] = 0.0, 4.0  # right at one end only
    assert run(monkeypatch, PIT, BASE, {"P2": varying})["head_not_at_segment_level"][0]["head"] == [0.0, 4.0]
    vertical = {"Top": False, "B0": True, ("B0", "Distribution"): "verticalincrement", ("B0", "Href"): 1.0}
    assert "head_not_at_segment_level" in run(monkeypatch, PIT, BASE, {"P2": vertical})
    vertical[("B0", "Hinc")] = 1.0
    assert run(monkeypatch, PIT, BASE, {"P2": vertical})["head_not_at_segment_level"][0]["judge_by_hand"]


def test_a_head_under_active_soil_is_reported_but_not_the_model_base(monkeypatch):
    out = run(monkeypatch, PIT, BASE, {"P2": {"B0": True}})
    assert out["head_inside_active_soil"]["boundaries"][0]["under_active_soil"] == 1.0
    assert run(monkeypatch, PIT, {"Bottom": (0, 10, -10)}, {"P2": {"Bottom": True}}) == {}


def test_a_tunnel_is_not_an_open_excavation(monkeypatch):
    soils = {"Ground": (0, 30, -30, 0), "Tunnel": (10, 16, -20, -14)}
    out = run(monkeypatch, soils, {"Surface": (0, 30, 0)}, {"P2": {"Tunnel": False, "Surface": True}})
    assert out == {}


def test_phreatic_phases_do_not_use_flow_boundaries(monkeypatch):
    state = {"P2": {"Top": False, "B5": True, ("Below", "Conditions"): "dry"}}
    out = run(monkeypatch, PIT, BASE, state, types={"P2": "phreatic"})
    assert list(out) == ["active_dry_clusters"]


def test_sloping_layers_are_judged_by_their_outline(monkeypatch):
    # the dug layer's base slopes from 0 (x=0) to -4 (x=10); the one below is dug down to -5
    soils = {"Top": (0, 10, -4, 5), "Next": (0, 10, -5, 0), "Below": (0, 10, -10, -5)}
    outlines = {"Top": [(0, 5), (10, 5), (10, -4), (0, 0)], "Next": [(0, 0), (10, -4), (10, -5), (0, -5)]}
    dug = {"Top": False, "Next": False, "Bc": True}
    assert run(monkeypatch, soils, {"Bc": (0, 10, -5)}, {"P2": dug}, outlines=outlines) == {}


def test_a_drained_surface_names_its_seepage_boundary(monkeypatch):
    out = run(monkeypatch, PIT, BASE, {"P2": {"Top": False, "B0": True, ("B0", "Behaviour"): "seepage"}})
    assert out["no_head_at_excavation_level"]["levels"][0]["seepage_boundaries"] == ["B0"]


def test_outline_is_rebuilt_from_the_edges(monkeypatch):
    def edge(x0, x1, y0, y1):
        return dict(xmin=x0, xmax=x1, ymin=y0, ymax=y1)
    edges = [edge(0, 10, 5, 5), edge(10, 10, -4, 5), edge(0, 10, -4, 0), edge(0, 0, 0, 5)]
    monkeypatch.setattr(ops_inspect, "bounding_box", lambda item: item)
    soil = Named("S", Parent=Named("P", Area=70.0, Geometry=Named("G", Segments=edges)))
    box = edge(0, 10, -4, 5)
    assert sorted(water_check.outline(soil, box)) == [(0, 0), (0, 5), (10, -4), (10, 5)]
    soil.Parent.Area = 60.0  # arcs or a hole: the corners do not tell the shape
    assert water_check.outline(soil, box) is None
    soil.Parent.Area = 90.0  # a rectangle: its box is enough
    assert water_check.outline(soil, box) is None


def test_used_rules_found_with_plaxis_3d():
    head = {"Active": True, "Behaviour": "head", "Distribution": "uniform"}
    assert staging.used("flow_bc", "TimeDependency", head) and not staging.used("flow_bc", "HeadMinimum", head)
    assert staging.used("flow_bc", "HeadMinimum", dict(head, Behaviour="infiltration"))
    assert not staging.used("flow_bc", "TimeDependency", dict(head, Active=False))
    assert staging.used("water_conditions", "Level", {"Conditions": "customlevel"})
    assert not staging.used("water_conditions", "Level", {"Conditions": "globallevel"})


@pytest.mark.parametrize("name, mode, words", [
    ("Href", {"Behaviour": "seepage"}, "set Behaviour"), ("Qref", {"Behaviour": "head"}, "Inflow"),
    ("Href", {"Behaviour": "inflow"}, "\"Head\""), ("h_start", {"Behaviour": "head"}, "Start/end values"),
    ("Hinc", {"Behaviour": "head"}, "Vertical increment"), ("Href", {"Behaviour": "head"}, "\"Uniform\"")])
def test_unused_hint_names_what_to_set(name, mode, words):
    assert words in ops_edit._use_hint("flow_bc", name, mode)


@pytest.fixture
def flow(input_session):
    from plxscripting import easy
    easy.add_flow_boundaries(easy._MODELS[10000])
    return input_session


def wait(s, job):
    import time
    for _ in range(500):
        view = s.job_status(job["job_id"])
        if view["state"] in ("done", "failed"):
            assert view["state"] == "done", view
            return view["result"]
        time.sleep(0.02)


def test_not_used_is_judged_after_every_change(flow):
    href = {"path": "GWFlowBaseBC_1", "property": "Href", "value": 3.0, "phase": "InitialPhase"}
    alone = flow.handle("set_values", {"changes": [href]})["results"][0]
    assert alone["not_used"] and "inactive" in alone["note"]
    out = flow.handle("set_values", {"changes": [
        dict(href, value=4.0), dict(href, property="Behaviour", value="Head"), dict(href, property="Active", value=True)]})
    assert not any("not_used" in row or "note" in row for row in out["results"])


def test_an_unused_value_marks_only_the_phases_that_inherit_and_use_it(flow):
    g = flow.g
    bc = g.GWFlowBaseBC_1
    children = ops_edit._children(g)
    phases = dict((p.Name.value, p) for p in g.Phases)
    # inactive in the initial phase; Phase_1 has its own Href, so nothing uses the initial phase's
    assert ops_edit._acts_in(bc, "Href", phases["InitialPhase"], children) == []
    assert [p.Name.value for p in ops_edit._acts_in(bc, "h_start", phases["Phase_1"], children)] == ["Phase_1"]


def test_a_named_soil_brings_its_water_conditions(flow):
    out = wait(flow, flow.handle("compare_phases", {"phase_a": "InitialPhase", "phase_b": "Phase_1", "objects":
                                                    ["Soil_1_1", "Nothing_1"], "kinds": ["soil", "water_conditions"]}))
    assert out["water_conditions_included"] == {"Soil_1_1": "WaterConditions_1_1"}
    assert out["objects_not_found"] == ["Nothing_1"]


def test_kinds_filter_keeps_the_water_check_out_of_the_comparison(flow):
    out = wait(flow, flow.handle("check_model", {"check": "phase_chain", "kinds": ["plate"], "max_differences": 0}))
    assert all(set(row["differences_by_kind"]) <= {"plate"} for row in out["phases"] if "differences_by_kind" in row)
    assert all(row.get("differences", []) == [] and "water_compared_with" not in row for row in out["phases"])


def test_staged_values_are_not_read_without_a_phase_and_commands_are_not_objects(flow):
    row = flow.handle("read_values", {"paths": ["Soil_1_1"], "properties": ["Active"]})
    assert row["rows"][0]["values"]["Active"] == {"staged": True} and "staged_note" in row


def test_read_values_reaches_a_clusters_water_conditions_per_phase(flow):
    out = flow.handle("read_values", {"paths": ["WaterConditions_1_1", "PlateMat_1"], "phases": ["Phase_1"],
                                      "properties": ["Conditions", "Identification"]})
    message = out["rows"][1]["values"]["Identification"]["error"]
    assert "has no value per phase" in message and "subscriptable" not in message
    flow.g.Soil_1_1.__dict__["WaterConditions"] = flow.g.WaterConditions_1_1
    row = flow.handle("read_values", {"paths": ["Soil_1_1"], "phases": ["Phase_1"],
                                      "properties": ["WaterConditions.Conditions"]})["rows"][0]
    assert row["values"]["WaterConditions.Conditions"] == out["rows"][0]["values"]["Conditions"]


def test_an_unchanged_water_condition_with_previous_pressures_marks_nothing(flow):
    phase = next(p for p in flow.g.Phases if p.Name.value == "Phase_1")
    phase.PorePresCalcType = 1
    change = {"path": "WaterConditions_1_1", "property": "Conditions", "value": "Dry", "phase": "Phase_1"}
    assert "marked_for_calculation" in flow.handle("set_values", {"changes": [change]})
    phase.ShouldCalculate = False
    out = flow.handle("set_values", {"changes": [change]})
    assert out["results"][0]["unchanged"] and "marked_for_calculation" not in out


def test_dry_in_a_phase_with_previous_pressures_is_reported_where_it_starts(monkeypatch):
    types = {"P1": "usepressuresfrompreviousphase", "P2": "usepressuresfrompreviousphase"}
    states = {"P1": {("Below", "Conditions"): "dry"}, "P2": {("Below", "Conditions"): "dry"}}
    assert [d["soil"] for d in run(monkeypatch, PIT, {}, states, "P1", types=types)["active_dry_clusters"]] == ["Below"]
    assert run(monkeypatch, PIT, {}, states, "P2", types=types) == {}


def test_a_wet_dug_cluster_is_reported_in_a_phreatic_phase(monkeypatch):
    states = {"P2": {"Top": False, ("Top", "Conditions"): "globallevel"}}
    out = run(monkeypatch, PIT, {}, states, types={"P2": "phreatic"})
    assert list(out) == ["excavated_clusters_not_dry"]


def test_a_surface_dug_since_the_last_flow_phase_and_refilled_needs_no_head(monkeypatch):
    soils = {"Top": (0, 10, 2, 5), "Fill": (0, 10, 0, 2), "Below": (0, 10, -10, 0)}
    states = {"P1": {"Top": False, "Fill": False}, "P2": {"Top": False}}
    assert run(monkeypatch, soils, {}, states, types={"P1": "usepressuresfrompreviousphase"}) == {}


def phase_with(pore, text, deform="plastic"):
    return Named("P", PorePresCalcType=pore, _text={"PorePresCalcType": text, "DeformCalcType": deform})


@pytest.mark.parametrize("item, name", [
    (Named("GroundwaterFlow", BoundaryXMin=0), "BoundaryXMin"), (Named("I_1", ActiveInFlow=0), "ActiveInFlow")])
def test_model_boundary_and_interface_flow_settings_are_unused_without_flow(monkeypatch, item, name):
    monkeypatch.setattr(ops_edit.v, "shown", lambda phase, prop, default=None: phase._text.get(prop))
    note = lambda *a: ops_edit._unused_note(item, name, phase_with(*a))
    assert "phreatic" in note(0, "phreatic") and "previous phase" in note(1, "usepressuresfrompreviousphase")
    assert note(2, "steadystategroundwaterflow") is None
    assert note(1, "usepressuresfrompreviousphase", "consolidation") is None  # calculates flow itself


def test_dry_with_previous_pressures_marks_and_says_so(flow):
    phase = next(p for p in flow.g.Phases if p.Name.value == "Phase_1")
    phase.PorePresCalcType, phase.ShouldCalculate = 1, False
    out = flow.handle("set_values", {"changes": [
        {"path": "WaterConditions_1_1", "property": "Conditions", "value": "Dry", "phase": "Phase_1"}]})
    row = out["results"][0]
    assert "not_used" not in row and "still acts" in row["note"] and "Phase_1" in out["marked_for_calculation"]


def test_backfill_placed_dry_with_previous_pressures_is_kept_apart(monkeypatch):
    types = {"P2": "usepressuresfrompreviousphase"}
    states = {"P1": {"Top": False}, "P2": {("Top", "Conditions"): "dry"}}
    out = run(monkeypatch, PIT, {}, states, types=types)
    assert list(out) == ["placed_dry"] and out["placed_dry"]["soils"][0]["soil"] == "Top"
    states["P2"][("Below", "Conditions")] = "dry"  # soil that was already there: a finding
    assert [d["soil"] for d in run(monkeypatch, PIT, {}, states, types=types)["active_dry_clusters"]] == ["Below"]


def test_only_dry_on_active_soil_acts_with_previous_pressures(monkeypatch):
    soils = [Named("S_on", Active=Staged(all=True)), Named("S_dug", Active=Staged(all=False))]
    waters = [Named("W_on", Conditions=1), Named("W_dug", Conditions=1)]
    monkeypatch.setattr(ops_inspect, "soil_water", lambda g: [(i, s, w) for i, (s, w) in enumerate(zip(soils, waters))])
    acts, phase = ops_edit._water_rule(None), Named("P", PorePresCalcType=1)
    assert acts(waters[0], "Conditions", phase, True) and not acts(waters[0], "Conditions", phase, False)
    assert not acts(waters[1], "Conditions", phase, True)
    assert acts(waters[1], "Conditions", Named("Q", PorePresCalcType=2), False)


def test_a_value_changed_again_in_the_same_call_is_reported_as_it_ends(flow):
    change = {"path": "GWFlowBaseBC_1", "property": "Href", "phase": "Phase_1"}
    out = flow.handle("set_values", {"changes": [dict(change, value=5.0), dict(change, value=6.0)]})["results"]
    assert out[0]["value"] == 6.0 and "warning" in out[0] and "warning" not in out[1]


def test_a_call_that_ends_where_it_began_changes_and_marks_nothing(flow):
    phase = next(p for p in flow.g.Phases if p.Name.value == "Phase_1")
    base = {"path": "GWFlowBaseBC_1", "property": "Href", "phase": "Phase_1", "value": 3.0}
    flow.handle("set_values", {"changes": [base]})
    phase.ShouldCalculate = False
    out = flow.handle("set_values", {"changes": [dict(base, value=4.0), base]})
    assert out["changed"] == 0 and out["unchanged"] == 2 and "marked_for_calculation" not in out


def test_a_dry_run_that_digs_the_soil_knows_that_dry_has_no_effect_there(monkeypatch):
    soil, water = Named("S", Active=Staged(all=True)), Named("W", Conditions=1)
    monkeypatch.setattr(ops_inspect, "soil_water", lambda g: [(0, soil, water)])
    phase = Named("P", PorePresCalcType=1)
    assert ops_edit._water_rule(None)(water, "Conditions", phase, True)
    assert not ops_edit._water_rule(None, {("S", "P"): False})(water, "Conditions", phase, True)


def test_a_phase_setting_changed_and_changed_back_marks_nothing(flow):
    phase = next(p for p in flow.g.Phases if p.Name.value == "Phase_1")
    phase.ShouldCalculate, phase.MaxCores = False, 4
    change = lambda value: {"path": "Phase_1", "property": "MaxCores", "value": value}
    out = flow.handle("set_values", {"changes": [change(8), change(4)]})
    assert out["changed"] == 0 and "marked_for_calculation" not in out
    out = flow.handle("set_values", {"changes": [change(8)]})
    assert out["changed"] == 1 and "Phase_1" in out["marked_for_calculation"]


def test_a_material_change_says_that_results_are_out_of_date(flow):
    phase = next(p for p in flow.g.Phases if p.Name.value == "Phase_1")
    phase.ShouldCalculate = False
    material = flow.g.PlateMat_1
    material.Stiffness, material.Comments = 5.0, "a"
    change = lambda name, value: {"path": "PlateMat_1", "property": name, "value": value}
    out = flow.handle("set_values", {"changes": [change("Stiffness", 6.0)]})
    assert "PlateMat_1" in out["results_warning"] and "marked_for_calculation" not in out
    for same in ([change("Comments", "b")], [change("Stiffness", 7.0), change("Stiffness", 6.0)]):
        assert "results_warning" not in flow.handle("set_values", {"changes": same})
