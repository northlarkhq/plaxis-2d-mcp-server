"""Milestone 3: results, exports, plots (Output) and model checks, factor links (Input)."""

import csv
import json
import time

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import tool_result
from plaxis_2d_mcp.helper.errors import HelperError


def wait(s, job):
    for _ in range(500):
        view = s.job_status(job["job_id"])
        if view["state"] in ("done", "failed", "cancelled"):
            return view
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def call(server, name, **args):
    return tool_result(anyio.run(server.call_tool, name, args))


# -- results --------------------------------------------------------------------------------------

def test_result_types(output_session):
    groups = output_session.handle("list_result_types", {})["groups"]
    assert "Plate" in groups and "Soil" in groups
    plate = output_session.handle("list_result_types", {"group": "Plate", "contains": "env"})
    assert "Plate.MEnvelopeMax2D" in plate["result_types"] and "Plate.X" not in plate["result_types"]
    with pytest.raises(HelperError):
        output_session.handle("list_result_types", {"group": "Tunnel"})


def test_results_per_node_with_summary(output_session):
    out = output_session.handle("get_results", {"result_types": ["Plate.M", "Plate.Q2D"], "phase": "Phase_1",
                                                "objects": ["Plate_1"], "limit": 2})
    assert out["columns"] == ["object", "X", "Y", "M2D", "Q2D"] and out["row_count"] == 5
    assert out["rows"][0] == ["Plate_1", 0.0, 0.0, 30.0, 10.0] and out["next_offset"] == 2
    assert out["summary"]["M2D"]["max"] == 150.0 and out["summary"]["M2D"]["max_at"] == [0.0, -10.0]
    assert out["design_approach"] == "DA1C1"


def test_results_wildcards_and_inactive(output_session):
    out = output_session.handle("get_results", {"result_types": ["NodeToNodeAnchor.N"], "phase": "InitialPhase",
                                                "objects": ["NodeToNodeAnchor_*"]})
    assert out["inactive"] == ["NodeToNodeAnchor_1"] and out["row_count"] == 0
    active = output_session.handle("get_results", {"result_types": ["NodeToNodeAnchor.N"], "phase": "Phase_1",
                                                   "objects": ["NodeToNodeAnchor_*"], "summary_only": True})
    assert active["summary"]["N"]["min"] == -100.0 and "rows" not in active


def test_phase_without_results_is_refused(output_session):
    with pytest.raises(HelperError) as err:
        output_session.handle("get_results", {"result_types": ["Plate.M2D"], "phase": "Phase_2"})
    assert err.value.code == "NO_RESULTS"


def test_results_over_phases_with_envelope(output_session):
    out = output_session.handle("get_results", {"result_types": ["Plate.M2D"], "objects": ["Plate_1"],
                                                "phases": ["InitialPhase", "Phase_1", "Phase_2"]})
    assert [r["phase"] for r in out["phases"]] == ["InitialPhase", "Phase_1"] and out["no_results"] == ["Phase_2"]
    assert out["envelope"]["M2D"] == {"min": 0.0, "max": 150.0, "min_phase": "InitialPhase", "max_phase": "Phase_1"}


def test_results_at_points_and_along_a_line(output_session):
    at = output_session.handle("get_results", {"result_types": ["Soil.Utot"], "phase": "Phase_1", "at": [1, -2]})
    assert at["rows"] == [[1.0, -2.0, 3.0]]
    line = output_session.handle("get_results", {"result_types": ["Soil.Utot"], "phase": "Phase_1",
                                                 "along": [[0, 0], [0, -40]], "points": 5})
    assert line["points"] == 5 and line["rows"][-1][2] is None and line["points_without_value"] == 1


def test_bad_result_type(output_session):
    with pytest.raises(HelperError) as err:
        output_session.handle("get_results", {"result_types": ["Plate.Moment"], "phase": "Phase_1"})
    assert err.value.code == "NOT_FOUND"
    with pytest.raises(HelperError):
        output_session.handle("get_results", {"result_types": ["Plate.M2D", "Soil.Utot"], "phase": "Phase_1"})


def test_results_only_in_output(input_session):
    with pytest.raises(HelperError) as err:
        input_session.handle("get_results", {"result_types": ["Plate.M2D"], "phase": "Phase_1"})
    assert err.value.code == "WRONG_PROGRAM"


def test_steps(output_session):
    one = output_session.handle("list_steps", {"phase": "Phase_1"})
    assert one["step_count"] == 3 and [s["step"] for s in one["steps"]] == ["Step_4", "Step_6"]
    page = output_session.handle("list_steps", {"phase": "Phase_1", "limit": 2})
    assert len(page["steps"]) == 2 and page["next_offset"] == 2
    many = output_session.handle("list_steps", {"phases": "all"})
    assert [p["has_results"] for p in many["phases"]] == [True, True, False]  # the initial phase too


def test_results_at_a_step(output_session):
    out = output_session.handle("get_results", {"result_types": ["Plate.M2D"], "phase": "Phase_1", "step": "last",
                                                "objects": ["Plate_1"]})
    assert out["phase"] == "Step_6"
    with pytest.raises(HelperError):
        output_session.handle("get_results", {"result_types": ["Plate.M2D"], "phase": "Phase_1", "step": 99})


def test_curve(output_session):
    out = output_session.handle("get_curve", {"x": "Step", "y": "SumMstage", "phases": ["Phase_1"]})
    assert [p["x"] for p in out["points"]] == [4, 5, 6] and out["points"][-1]["y"] == 1.0
    at_point = output_session.handle("get_curve", {"x": "Soil.Utot", "y": "SumMstage", "point": "Node_A"})
    assert at_point["point_count"] == 6 and at_point["points"][0]["x"] == 0.01
    with pytest.raises(HelperError):
        output_session.handle("get_curve", {"x": "Soil.Utot", "y": "SumMstage"})


def test_structures(output_session):
    out = output_session.handle("list_structures", {"phase": "Phase_1"})
    plate = out["structures"][0]
    assert plate["name"] == "Plate_1" and plate["orientation"] == "vertical" and plate["y_range"] == [-10.0, 0.0]
    anchor = out["structures"][1]
    assert anchor["orientation"] == "horizontal"
    initial = output_session.handle("list_structures", {"phase": "InitialPhase"})
    assert initial["inactive"] == ["NodeToNodeAnchor_1"]


# -- exports ---------------------------------------------------------------------------------------

def test_export_structures_with_envelope(output_session, tmp_path):
    view = wait(output_session, output_session.handle("export_results", {
        "kind": "structures", "phases": "all", "objects": ["Plate_1"], "folder": str(tmp_path), "prefix": "t"}))
    result = view["result"]
    names = [f["file"] for f in result["files"]]
    assert names == ["t_Phase_1_Plate_1_forces.csv", "t_Phase_1_Plate_1_displacements.csv"]
    assert result["no_results"] == ["Phase_2"]
    with open(tmp_path / names[0], newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["X", "Y", "N", "N_min", "N_max", "Q", "Q_min", "Q_max", "M", "M_min", "M_max"]
    assert len(rows) == 6
    assert result["envelope"]["Plate_1"]["M"]["max"] == 150.0
    again = wait(output_session, output_session.handle("export_results", {
        "kind": "structures", "phases": ["Phase_1"], "objects": ["Plate_1"], "folder": str(tmp_path), "prefix": "t"}))
    assert again["state"] == "failed" and again["error"]["code"] == "FILE_EXISTS"


def test_export_combined_table_and_anchors(output_session, tmp_path):
    combined = wait(output_session, output_session.handle("export_results", {
        "kind": "structures", "phases": ["InitialPhase", "Phase_1"], "objects": ["Plate_1"], "combined": True,
        "quantities": ["forces"], "folder": str(tmp_path)}))
    assert combined["result"]["files"] == [{"file": "export_forces_all.csv", "rows": 10}]
    table = wait(output_session, output_session.handle("export_results", {
        "kind": "table", "phases": ["Phase_1"], "result_types": ["Plate.Ux", "Plate.Uy"], "folder": str(tmp_path)}))
    assert table["result"]["files"] == [{"file": "export_table.csv", "rows": 5}]
    anchors = wait(output_session, output_session.handle("export_results", {
        "kind": "anchors", "phases": ["InitialPhase", "Phase_1"], "folder": str(tmp_path)}))
    assert anchors["result"]["files"] == [{"file": "export_anchors.csv", "rows": 2}]
    assert anchors["result"]["inactive"] == {"InitialPhase": ["NodeToNodeAnchor_1"]}


# -- plots ---------------------------------------------------------------------------------------------

def test_plots(output_session, tmp_path):
    s = output_session
    assert s.handle("list_plots", {})["plots"][0]["plot"] == "Plot_1"
    created = s.handle("create_plot", {"kind": "structure", "objects": ["Plate_1"]})
    assert created["created"][0]["plot"] == "Plot_2"
    path = tmp_path / "m.png"
    out = s.handle("export_plot", {"plot": "Plot_2", "phase": "Phase_1", "result_type": "Plate.M2D",
                                   "zoom": {"object": "Plate_1"}, "hide": ["NodeToNodeAnchor_1"], "path": str(path)})
    assert path.is_file() and out["applied"] == ["phase", "result_type", "scale_factor", "zoom"]
    assert out["notes"][0].startswith("Diagram scaled")  # 0.15 * 10 m / 150 kNm/m = 0.01
    assert out["shown_min_max"] == {"Plate_1": [30.0, 150.0]}
    plot = s.g.Plot_2
    exports = [entry for entry in plot.log if entry[0] == "export"]
    sizes = [e[1:] for e in exports]
    assert sizes[0] == (200, 150) and (1600, 1000) in sizes  # a render sync before the zoom, then the export
    assert sizes.index((1600, 1000)) > 0 and sizes[-1] == (200, 150)  # and one before the scale is put back
    assert ("show", "NodeToNodeAnchor_1") in plot.log and plot.ScaleFactor.value == 200.0  # restored


def test_plot_refuses_other_results_with_advice(output_session, tmp_path):
    with pytest.raises(HelperError) as err:
        output_session.handle("export_plot", {"plot": "Plot_1", "result_type": "Plate.M2D",
                                              "path": str(tmp_path / "x.png")})
    assert err.value.code == "STRUCTURE_PLOT_NEEDED" and "create_plot" in err.value.message
    with pytest.raises(HelperError) as err:  # allowed on request: PLAXIS's own refusal comes with advice
        output_session.handle("export_plot", {"plot": "Plot_1", "result_type": "Plate.M2D", "convert_plot": True,
                                              "path": str(tmp_path / "x.png")})
    assert err.value.code == "PLOT_REFUSED" and "create_plot" in err.value.message


# -- checks ----------------------------------------------------------------------------------------------

def test_design_approach_check(input_session):
    out = input_session.handle("check_model", {"check": "design_approach"})
    assert out["looks_like_c2"] is False and out["design_approaches"]["DesignApproach_1"]["used_by"] == ["Phase_1"]
    assert out["phases_without_design_approach"] == ["Phase_2"]
    assert out["unlabelled_loads"] == [{"load": "LineLoad_1", "phase": "Phase_1"}] and out["verdict"] == "check"
    input_session.handle("set_values", {"changes": [{"path": "Phase_1", "property": "DesignApproach",
                                                     "value": {"ref": "DesignApproach_2"}}]})
    c2 = input_session.handle("check_model", {"check": "design_approach"})
    assert c2["looks_like_c2"] is True
    assert any("no links were recorded" in w for w in c2["warnings"])


def test_factor_links(input_session):
    s = input_session
    dry = s.handle("factor_links", {"design_approach": "DA1C2", "set": {
        "label": "MaterialFactorLabel_2", "materials": "all_soils", "parameters": ["phi", "cref", "nope"],
        "dry_run": True}})
    assert dry["linked_count"] == 2 and dry["skipped_missing_parameters"] == ["Clay.nope"]
    assert "_links" not in s.server.model
    done = s.handle("factor_links", {"design_approach": "DesignApproach_2", "set": {
        "label": "MaterialFactorLabel_2", "materials": ["Clay"], "parameters": ["phi"]}})
    assert done["recorded_links_total"] == 1 and len(s.server.model["_links"]) == 3
    listing = s.handle("factor_links", {"design_approach": "DA1C2"})
    assert listing["design_approaches"][0]["recorded_links"] == {"MaterialFactorLabel_2": ["Clay.phi"]}
    check = s.handle("check_model", {"check": "design_approach"})
    assert check["design_approaches"]["DesignApproach_2"]["recorded_links"] == 1


def test_phase_chain_check(input_session):
    s = input_session
    view = wait(s, s.handle("check_model", {"check": "phase_chain"}))
    phases = {p["phase"]: p for p in view["result"]["phases"]}
    assert phases["Phase_1"]["differences_by_kind"] == {"plate": 1, "line_load": 1}  # wall and load switched on
    assert {(d["object"], d["property"]) for d in phases["Phase_2"]["differences"]} == {
        ("Soil_1_1", "Active"), ("WaterConditions_1_1", "Conditions")}
    s.handle("set_values", {"changes": [{"path": "Phase_2", "property": "PorePresCalcType", "value": 1}]})
    again = wait(s, s.handle("check_model", {"check": "phase_chain", "phases": ["Phase_2"]}))
    row = again["result"]["phases"][0]
    assert "water_note" in row and row["differences_by_kind"] == {"soil": 1}
    with pytest.raises(HelperError):
        s.handle("check_model", {"check": "everything"})


# -- through the MCP tools ----------------------------------------------------------------------------------

def test_m3_tools_end_to_end(mcp_server):
    server, hub = mcp_server()
    assert "Plate" in call(server, "list_result_types")["groups"]
    assert call(server, "get_results", result_types=["Plate.M2D"], phase="Phase_1", objects=["Plate_1"])["row_count"] == 5
    assert call(server, "list_steps", phase="Phase_1")["step_count"] == 3
    assert call(server, "get_curve", x="Step", y="SumMstage", phases=["Phase_1"])["point_count"] == 3
    assert call(server, "list_structures")["phase"] == "Phase_1"
    exported = call(server, "export_results", kind="anchors", phases=["Phase_1"])
    assert exported["state"] == "done" and exported["result"]["folder"].endswith("exports")
    assert call(server, "list_plots")["plots"][0]["plot"] == "Plot_1"
    assert call(server, "create_plot", kind="structure", objects=["Plate_1"])["created"][0]["plot"] == "Plot_2"
    content = anyio.run(server.call_tool, "export_plot", {"plot": "Plot_2", "result_type": "Plate.M2D"})
    blocks = content[0] if isinstance(content, tuple) else content
    assert blocks[0].type == "image" and json.loads(blocks[1].text)["path"].endswith(".png")
    with pytest.raises(ToolError, match="PATH_REFUSED"):
        anyio.run(server.call_tool, "export_plot", {"path": "C:/Windows/x.png"})
    assert call(server, "check_model", check="design_approach")["check"] == "design_approach"
    assert call(server, "check_model", check="phase_chain", phases=["Phase_1"])["state"] == "done"
    assert call(server, "factor_links")["design_approaches"][0]["design_approach"] == "DesignApproach_1"


def test_stale_output_is_reported_not_called_inactive(output_session, monkeypatch):
    from plxscripting import easy

    def stale(self, *args):
        raise easy.PlxScriptingError("Unsuccessful command: Invalid step or phase. The project may have been "
                                     "modified. Consider re-opening the project.")
    monkeypatch.setattr(easy.Global, "getresults", stale)
    with pytest.raises(HelperError) as err:
        output_session.handle("list_structures", {})
    assert err.value.code == "OUTPUT_STALE" and "open_results" in err.value.message


def test_structures_default_to_the_last_complete_phase(output_session):
    phase_1 = output_session.g.Phase_1
    phase_1._props["Reached"] = type(phase_1)("R", "Reached", SumMstage=0.375, SumMsf=1.0)  # stopped part-way
    assert output_session.handle("list_structures", {})["phase"] == "InitialPhase"


def test_compact_objects_are_names_only(input_session):
    out = input_session.handle("list_objects", {"kind": "point", "compact": True})
    assert out["objects"] == [{"name": "Point_1"}, {"name": "Point_2"}]
    plates = input_session.handle("list_objects", {"kind": "plate", "compact": True})
    assert plates["objects"] == [{"name": "Plate_1"}]  # no material either


def test_staged_read_of_a_plain_property_is_an_error_not_a_value(input_session):
    out = input_session.handle("read_values", {"paths": ["Phase_1"], "properties": ["Identification"],
                                               "phases": ["Phase_1"]})
    assert "no value per phase" in out["rows"][0]["values"]["Identification"]["error"]


def test_zoom_by_name_and_bad_zoom(output_session, tmp_path):
    s = output_session
    s.handle("create_plot", {"kind": "structure", "objects": ["Plate_1"]})
    s.handle("export_plot", {"plot": "Plot_2", "result_type": "Plate.M2D", "zoom": "Plate_1",
                             "path": str(tmp_path / "a.png")})
    zooms = [entry for entry in s.g.Plot_2.log if entry[0] == "zoom" and len(entry) == 3]
    assert zooms and zooms[0][1][1] < 0 < zooms[0][2][1]  # a box around the wall (y from -12 to 2)
    with pytest.raises(HelperError):
        s.handle("export_plot", {"plot": "Plot_2", "zoom": {"box": [[0, 0], [1, 1]], "point": [0, 0]},
                                 "path": str(tmp_path / "b.png")})


def test_plot_result_type_restored_as_the_same_object(output_session, tmp_path):
    plot = output_session.g.Plot_1
    original = output_session.g.ResultTypes.Soil.Utot
    plot._props["ResultType"] = type(plot.Phase)(original)
    output_session.handle("export_plot", {"plot": "Plot_1", "result_type": "Soil.SigxxE", "path": str(tmp_path / "s.png")})
    assert plot.ResultType.value is original


def test_soil_result_on_a_mesh_only_plot_is_shown_as_shadings(output_session, tmp_path):
    plot = output_session.g.Plot_1
    plot._props["PlotType"] = type(plot.Phase)("None (0)")
    out = output_session.handle("export_plot", {"plot": "Plot_1", "result_type": "Soil.Utot",
                                                 "path": str(tmp_path / "u.png")})
    assert "plot_type" in out["applied"] and ("PlotType", "shadings") in plot.log


def test_phase_chain_follows_previous_phase_not_list_order(input_session):
    s = input_session
    phases = s.server.model["Phases"]
    phases[1], phases[2] = phases[2], phases[1]  # Phase_2 now comes before its parent Phase_1 in the list
    view = wait(s, s.handle("check_model", {"check": "phase_chain", "phases": ["Phase_2"]}))
    row = view["result"]["phases"][0]
    assert row["previous_phase"] == "Phase_1"
    assert {(d["object"], d["property"]) for d in row["differences"]} == {
        ("Soil_1_1", "Active"), ("WaterConditions_1_1", "Conditions")}
