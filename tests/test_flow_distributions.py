"""Flow boundaries whose head changes along the segment ("Start/end values": h_start, h_end) and other lower-case
staged values: listed as properties, read and written per phase, compared, checked and copied."""

import time

import pytest

from plaxis_2d_mcp.helper import staging


def wait(s, job):
    for _ in range(500):
        view = s.job_status(job["job_id"])
        if view["state"] in ("done", "failed", "cancelled"):
            return view
        time.sleep(0.02)
    raise AssertionError("job did not finish")


@pytest.fixture
def s(input_session):
    from plxscripting import easy
    easy.add_flow_boundaries(easy._MODELS[10000])
    return input_session


def test_lower_case_values_are_properties_not_commands(s):
    members = s.handle("list_members", {"path": "GWFlowBaseBC_1"})
    for name in ("h_start", "h_end", "q_start", "x_start", "y_end"):
        assert name in members["properties"] and name not in members["commands"]
    assert "setproperties" in members["commands"]
    assert {"h_start", "Distribution", "Active"} <= set(members["staged"])
    shown = s.handle("inspect", {"path": "GWFlowBaseBC_1"})
    assert "h_start" in shown["properties"] and "h_start" in shown["staged"] and "staged_note" in shown
    one = s.handle("inspect", {"path": "GWFlowBaseBC_1.h_start"})
    assert one["staged"] is True and "read_values" in one["note"] and one["path"] == "GWFlowBaseBC_1.h_start"
    assert s.handle("inspect", {"path": "Point_1.x"})["value"] == 0.0


def test_read_start_end_heads_per_phase(s):
    out = s.handle("read_values", {"paths": ["GWFlowBaseBC_1"], "phases": ["InitialPhase", "Phase_1"],
                                   "properties": ["Distribution", "h_start", "h_end", "x_start", "y_end"]})
    values = out["rows"][0]["values"]
    assert values["Distribution"] == ["uniform", "start/endvalues"]
    assert values["h_start"] == [0.0, 9.5] and values["h_end"] == [0.0, 9.3]
    assert values["x_start"] == [-18.5, -18.5] and values["y_end"] == [9.3, 9.3]


def test_list_objects_shows_the_values_each_boundary_uses(s):
    out = s.handle("list_objects", {"kind": "flow_bc", "phase": "Phase_1"})
    rows = dict((o["name"], o) for o in out["objects"])
    sloping = rows["GWFlowBaseBC_1"]
    assert sloping["Behaviour"] == "head" and sloping["Distribution"] == "start/endvalues"
    assert sloping["h_start"] == 9.5 and sloping["h_end"] == 9.3
    assert sloping["start"] == {"x": -18.5, "y": 9.5} and sloping["end"] == {"x": 18.5, "y": 9.3}
    assert "Href" not in sloping and "q_start" not in sloping  # not used under start/end heads
    base = rows["GWFlowBaseBC_2"]
    assert base["Behaviour"] is None or base["Behaviour"] == "closed"
    assert "h_start" not in base and "Href" not in base and "start" not in base  # closed: no values
    assert "flow_note" in out
    initial = s.handle("list_objects", {"kind": "flow_bc", "phase": "InitialPhase"})["objects"][0]
    assert initial["Behaviour"] == "seepage" and "Href" not in initial and "start" not in initial
    inherited = s.handle("list_objects", {"kind": "flow_bc", "phase": "Phase_2"})["objects"][0]
    assert inherited["Distribution"] is None and inherited["h_start"] is None  # Phase_2 inherits from Phase_1


def test_set_start_end_heads_with_readback(s):
    out = s.handle("set_values", {"phase": "Phase_1", "changes": [
        {"path": "GWFlowBaseBC_1", "property": "h_start", "value": 9.4},
        {"path": "GWFlowBaseBC_1", "property": "h_end", "value": 9.2}]})
    assert out["failed"] == 0
    assert [(r["before"], r["value"]) for r in out["results"]] == [(9.5, 9.4), (9.3, 9.2)]
    assert not any("note" in r for r in out["results"])
    back = s.handle("set_values", {"phase": "Phase_1", "changes": [
        {"path": "GWFlowBaseBC_1", "property": "h_start", "value": 9.5},
        {"path": "GWFlowBaseBC_1", "property": "h_end", "value": 9.3},
        {"path": "GWFlowBaseBC_1", "property": "Distribution", "value": "Start/end values"}]})
    assert back["failed"] == 0 and "warning" not in back["results"][2]
    unused = s.handle("set_values", {"changes": [
        {"path": "GWFlowBaseBC_1", "property": "Href", "value": 9.3, "phase": "Phase_1"}]})["results"][0]
    assert "not used" in unused["note"] and "start/end" in unused["note"].lower()


def test_compare_phases_shows_distribution_and_end_heads(s):
    view = wait(s, s.handle("compare_phases", {"phase_a": "InitialPhase", "phase_b": "Phase_1",
                                               "kinds": ["flow_bc"]}))
    diffs = dict(((d["object"], d["property"]), d) for d in view["result"]["differences"])
    assert {("GWFlowBaseBC_1", p) for p in ("Active", "Behaviour", "Distribution", "h_start", "h_end")} <= set(diffs)
    assert diffs[("GWFlowBaseBC_1", "h_start")]["InitialPhase"] == staging.NOT_USED
    assert diffs[("GWFlowBaseBC_1", "h_start")]["Phase_1"] == 9.5
    assert ("GWFlowBaseBC_1", "Href") not in diffs  # used in neither phase
    assert not any(obj == "GWFlowBaseBC_2" and prop != "Active" for obj, prop in diffs)


def test_phase_chain_shows_the_start_end_heads(s):
    view = wait(s, s.handle("check_model", {"check": "phase_chain", "phases": ["Phase_1"], "kinds": ["flow_bc"],
                                            "max_differences": 50}))
    row = view["result"]["phases"][0]
    found = dict(((d["object"], d["property"]), d) for d in row["differences"])
    assert found[("GWFlowBaseBC_1", "Distribution")]["value"] == "start/endvalues"
    assert found[("GWFlowBaseBC_1", "h_end")] == {"kind": "flow_bc", "object": "GWFlowBaseBC_1",
                                                    "property": "h_end", "previous": staging.NOT_USED, "value": 9.3}
    assert ("GWFlowBaseBC_1", "Href") not in found
    assert view["result"]["older_values_read"] >= 0


def test_copy_staging_copies_distribution_and_end_heads(s):
    dry = wait(s, s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"], "kinds": ["flow_bc"],
                                            "objects": ["GWFlowBaseBC_1"], "dry_run": True, "fill_inherited": True}))
    planned = [c["property"] for c in dry["result"]["changes"]]
    assert planned == ["Active", "Behaviour", "Distribution", "h_start", "h_end"]  # in writing order
    assert dry["result"]["not_used"] > 0
    done = wait(s, s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"], "kinds": ["flow_bc"],
                                             "objects": ["GWFlowBaseBC_1"], "fill_inherited": True}))
    assert done["state"] == "done" and not done["result"]["failures"]
    out = s.handle("read_values", {"paths": ["GWFlowBaseBC_1"], "phases": ["Phase_2"],
                                   "properties": ["Distribution", "h_start", "h_end"]})
    assert out["rows"][0]["values"] == {"Distribution": ["start/endvalues"], "h_start": [9.5], "h_end": [9.3]}


def test_used_rules():
    head_se = {"Behaviour": "head", "Distribution": "start/endvalues"}
    assert staging.used("flow_bc", "h_start", head_se) and not staging.used("flow_bc", "Href", head_se)
    assert not staging.used("flow_bc", "q_start", head_se)
    head_u = {"Behaviour": "head", "Distribution": "uniform"}
    assert staging.used("flow_bc", "Href", head_u) and not staging.used("flow_bc", "h_end", head_u)
    incr = {"Behaviour": "Head", "Distribution": "Increment"}
    assert all(staging.used("flow_bc", p, incr) for p in ("Href", "Hinc", "RefPos"))
    inflow = {"Behaviour": "inflow", "Distribution": "start/endvalues"}
    assert staging.used("flow_bc", "q_start", inflow) and not staging.used("flow_bc", "h_start", inflow)
    assert not staging.used("flow_bc", "Href", {"Behaviour": "seepage"})
    assert staging.used("flow_bc", "h_start", {})  # unknown: shown
    assert not staging.used("line_load", "qy_end", {"Distribution": "uniform"})
    assert staging.used("line_load", "qy_end", {"Distribution": "linear"})
