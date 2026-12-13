"""Milestone 2: changing the model, phases, staging copies, mesh, calculation, logs, results."""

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


@pytest.fixture
def temp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    return tmp_path


# -- set_values ---------------------------------------------------------------------------------------

def test_set_staged_and_plain_values_with_readback(input_session):
    out = input_session.handle("set_values", {"changes": [
        {"path": "Plate_1", "property": "Active", "value": False, "phase": "Phase_2"},
        {"path": "Plate_1", "property": "Material", "value": {"ref": "PlateMat_1"}, "phase": "Phase_2"},
        {"path": "Phase_1", "property": "Deform.MaxSteps", "value": 2500},
        {"path": "PlateMat_1", "property": "Identification", "value": "Wall 2"},
    ]})
    assert out["changed"] == 4 and out["failed"] == 0
    rows = out["results"]
    assert rows[0]["before"] is None and rows[0]["value"] is False and rows[0]["method"] == "setproperties"
    assert rows[1]["value"] == {"ref": "PlateMat_1"}
    assert rows[2]["before"] == 1000 and rows[2]["value"] == 2500
    assert rows[3]["value"] == "Wall 2"


def test_set_values_reports_failures_per_change(input_session):
    out = input_session.handle("set_values", {"changes": [
        {"path": "Plate_9", "property": "Active", "value": True, "phase": "Phase_1"},
        {"path": "PlateMat_1", "property": "TypeName", "value": "x"},
        {"path": "Plate_1", "property": "Active", "value": True, "phase": "Phase_2"},
    ]})
    assert out["failed"] == 2 and out["changed"] == 1
    assert "error" in out["results"][0] and "read-only" in out["results"][1]["error"]


def test_set_values_refuses_a_property_the_object_lacks(input_session):
    out = input_session.handle("set_values", {"changes": [
        {"path": "Phase_1", "property": "Deform.MaxStep", "value": 10}]})
    row = out["results"][0]
    assert out["failed"] == 1 and "MaxSteps" in row["error"]  # suggested, not silently assigned
    assert not hasattr(input_session.g.Phase_1.Deform, "MaxStep")


def test_set_water_conditions_by_name(input_session):
    out = input_session.handle("set_values", {"phase": "Phase_1", "changes": [
        {"path": "WaterConditions_1_1", "property": "Conditions", "value": "Dry"}]})
    row = out["results"][0]
    assert row["value"] == "Dry" and "warning" not in row and "Active" in row["note"]


def test_set_values_only_in_input(output_session):
    with pytest.raises(HelperError) as err:
        output_session.handle("set_values", {"changes": [{"path": "Plate_1", "property": "Active", "value": 1}]})
    assert err.value.code == "WRONG_PROGRAM"


def test_set_active(input_session):
    out = input_session.handle("set_active", {"objects": ["Plate_1"], "phases": ["Phase_1", "Phase_2"],
                                              "active": False})
    assert out["objects"][0]["Active"] == [False, False]


# -- create ---------------------------------------------------------------------------------------------

def test_create_geometry_structures_and_materials(input_session):
    s = input_session
    line = s.handle("create", {"kind": "line", "points": [[10, 0], [10, -15]]})
    assert line["object"] == "Line_2" and line["mode"] == "structures"
    plate = s.handle("create", {"kind": "plate", "on": ["Line_2"], "name": "Wall_east", "material": "PlateMat_1"})
    assert plate["object"] == "Wall_east" and "material_error" not in plate
    assert s.handle("inspect", {"path": "Wall_east"})["properties"]["Material"] == {"ref": "PlateMat_1"}
    direct = s.handle("create", {"kind": "anchor", "points": [[0, -2], [10, -2]]})
    assert direct["object"].startswith("NodeToNodeAnchor") and "Line_3" in direct["created"]
    material = s.handle("create", {"kind": "material", "material_type": "plate",
                                   "properties": {"Identification": "D-wall", "EA": 1.2e7, "EA2": 1.0}})
    assert material["skipped_properties"] == ["EA2"] and "warning" not in material
    unnamed = s.handle("create", {"kind": "material", "material_type": "anchor"})
    assert "warning" in unnamed
    assert unnamed["created"][0] in s.handle("project_info", {})["materials_without_identification"]
    borehole = s.handle("create", {"kind": "borehole", "x": 0})
    assert borehole["mode"] == "soil" and borehole["object"] == "Borehole_1"
    assert s.handle("create", {"kind": "soil_layer", "thickness": 4})["object"] == "Soillayer_1"
    polygon = s.handle("create", {"kind": "polygon", "points": [[0, 0], [5, 0], [5, -3]]})
    assert polygon["object"] == "Polygon_1" and polygon["mode"] == "structures"
    point = s.handle("create", {"kind": "point", "points": [[1, 1]]})
    assert point["object"].startswith("Point_")


def test_create_bad_kind_and_missing_points(input_session):
    with pytest.raises(HelperError):
        input_session.handle("create", {"kind": "tunnel"})
    with pytest.raises(HelperError):
        input_session.handle("create", {"kind": "plate"})
    with pytest.raises(HelperError):
        input_session.handle("create", {"kind": "line", "points": [[0, 0, 0]]})


# -- phases ---------------------------------------------------------------------------------------------

def test_create_insert_and_delete_phases(input_session):
    s = input_session
    added = s.handle("create_phase", {"reference_phase": "Phase_1", "identification": "Strut 1"})
    assert added["previous_phase"] == "Phase_1" and added["identification"] == "Strut 1"
    assert "Phase_2" in added["chain_note"]
    inserted = s.handle("create_phase", {"reference_phase": "Phase_2", "position": "before"})
    assert s.handle("read_values", {"paths": ["Phase_2"], "properties": ["PreviousPhase"]})["rows"][0]["values"][
        "PreviousPhase"] == {"ref": inserted["phase"]}
    with pytest.raises(HelperError) as err:
        s.handle("delete_phase", {"phase": inserted["phase"]})
    assert err.value.code == "HAS_CHILDREN"
    deleted = s.handle("delete_phase", {"phase": inserted["phase"], "reparent_children_to": "Phase_1"})
    assert deleted["reparented"]["phases"] == ["Phase_2"]
    with pytest.raises(HelperError):
        s.handle("delete_phase", {"phase": "InitialPhase"})


def test_set_mode_and_current_phase(input_session):
    out = input_session.handle("set_mode", {"mode": "staged_construction", "phase": "Phase_1"})
    assert out == {"mode": "staged_construction", "current_phase": "Phase_1"}
    assert input_session.server.current_phase == "Phase_1"
    with pytest.raises(HelperError):
        input_session.handle("set_mode", {"mode": "output"})


def test_run_command(input_session):
    assert input_session.handle("run_command", {"path": "Plate_1", "command": "echo"})["result"] == "Plate_1"
    out = input_session.handle("run_command", {"command": "setglobalwaterlevel",
                                               "arguments": [{"ref": "Plate_1"}, {"ref": "Phase_1"}]})
    assert out["result"] == "OK"
    with pytest.raises(HelperError):
        input_session.handle("run_command", {"command": "_private"})
    with pytest.raises(HelperError):
        input_session.handle("run_command", {"command": "nothing"})


# -- staging --------------------------------------------------------------------------------------------

def test_compare_phases(input_session):
    view = wait(input_session, input_session.handle("compare_phases", {"phase_a": "Phase_1", "phase_b": "Phase_2"}))
    diffs = {(d["object"], d["property"]) for d in view["result"]["differences"]}
    assert ("Soil_1_1", "Active") in diffs and ("WaterConditions_1_1", "Conditions") in diffs
    assert ("Plate_1", "Active") not in diffs  # Phase_2 inherits Active=True from Phase_1
    settings = {s["setting"] for s in view["result"]["settings"]}
    assert "PreviousPhase" in settings and "ShouldCalculate" in settings


def test_copy_staging_dry_run_then_copy(input_session):
    s = input_session
    dry = wait(s, s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"], "dry_run": True}))
    planned = {(c["object"], c["property"]) for c in dry["result"]["changes"]}
    assert ("Soil_1_1", "Active") in planned and ("WaterConditions_1_1", "Conditions") in planned
    assert dry["result"]["left_inherited"] >= 1
    assert s.handle("read_values", {"paths": ["Soil_1_1"], "properties": ["Active"],
                                    "phases": ["Phase_2"]})["rows"][0]["values"]["Active"] == [False]
    done = wait(s, s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"]}))
    assert done["state"] == "done" and not done["result"]["failures"], done["result"]["failures"]
    check = wait(s, s.handle("compare_phases", {"phase_a": "Phase_1", "phase_b": "Phase_2"}))
    assert check["result"]["difference_count"] == 0


def test_copy_staging_some_objects_and_kinds(input_session):
    s = input_session
    view = wait(s, s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"], "kinds": ["soil"],
                                             "objects": ["Soil_1_1"]}))
    assert [(c["object"], c["property"]) for c in view["result"]["changes"]] == [("Soil_1_1", "Active")]
    with pytest.raises(HelperError):
        s.handle("copy_staging", {"from_phase": "Phase_1", "to_phases": ["Phase_2"], "kinds": ["walls"]})


# -- mesh and calculation ----------------------------------------------------------------------------------

def test_generate_mesh(input_session):
    view = wait(input_session, input_session.handle("generate_mesh", {"element_size_factor": 0.8}))
    assert view["result"]["mesh"] == {"status": "Up to date", "elements": 1234, "nodes": 10000}
    assert input_session.handle("project_info", {})["mesh"]["elements"] == 1234
    with pytest.raises(HelperError):
        input_session.handle("generate_mesh", {"enhanced_refinement": True})


def test_calculate_marked_phases_with_logs(input_session, temp_env):
    s = input_session
    s.handle("create_phase", {"reference_phase": "Phase_2", "identification": "Excavate to -6 m"})
    view = wait(s, s.handle("calculate", {}))
    result = view["result"]
    assert result["calculated"] == ["Phase_2", "Phase_3"] and not result["failed"]
    row = result["phases"][0]
    assert row["log"]["ErrorCode"] == 0 and row["log"]["StepsCount"] == 3
    assert row["final_progress"]["step"] == 3 and row["final_progress"]["phase_finished"]
    assert row["log_info"] == {"code": 0, "text": "OK"}
    assert "save_project" in result["next"]


def test_failed_parent_skips_children(input_session, temp_env):
    s = input_session
    s.handle("set_values", {"changes": [{"path": "Phase_2", "property": "Identification", "value": "fail here"}]})
    s.handle("create_phase", {"reference_phase": "Phase_2"})
    result = wait(s, s.handle("calculate", {}))["result"]
    assert result["failed"] == ["Phase_2"] and result["skipped"] == ["Phase_3"]
    failed = result["phases"][0]
    assert failed["log"]["ErrorCode"] == 101 and failed["log_info"]["code"] == 101
    log = s.handle("calculation_log", {})
    assert [r["phase"] for r in log["phases"]] == ["Phase_2", "Phase_3"]
    assert log["phases"][0]["log"]["ErrorMsg"] == "Soil body seems to collapse"


def test_parent_check_without_results(input_session, temp_env):
    s = input_session
    s.handle("create_phase", {"reference_phase": "Phase_2"})
    result = wait(s, s.handle("calculate", {"phases": ["Phase_3"]}))["result"]
    assert result["skipped"] == ["Phase_3"] and "Phase_2" in result["phases"][0]["reason"]
    forced = wait(s, s.handle("calculate", {"phases": ["Phase_3"], "parent_check": "off"}))["result"]
    assert forced["calculated"] == ["Phase_3"]


def test_calculate_progress_and_cancel(input_session, temp_env, monkeypatch):
    import plaxis_2d_mcp.helper.ops_calc as ops_calc
    monkeypatch.setattr(ops_calc, "_PROGRESS_SECONDS", 0.1)
    monkeypatch.setenv("FAKE_PLAXIS_CALC_SECONDS", "0.9")
    s = input_session
    s.handle("create_phase", {"reference_phase": "Phase_2"})
    job = s.handle("calculate", {})
    live = None
    for _ in range(100):
        current = s.job_status(job["job_id"]).get("current") or {}
        if current.get("live", {}).get("stage") == "deformation":
            live = current["live"]
            break
        time.sleep(0.05)
    assert live and live["step"] >= 1
    s.cancel_job(job["job_id"])
    result = wait(s, job)["result"]
    assert result["cancelled"] and result["phases"][-1]["state"] == "not started (cancelled)"


def test_nothing_to_calculate(input_session):
    s = input_session
    s.handle("set_values", {"changes": [{"path": "Phase_2", "property": "ShouldCalculate", "value": False}]})
    view = wait(s, s.handle("calculate", {}))
    assert view["state"] == "failed" and view["error"]["code"] == "INVALID_ARGUMENT"


def test_open_results_needs_a_calculated_phase(input_session, tmp_path):
    with pytest.raises(HelperError) as err:
        input_session.handle("open_results", {})
    assert err.value.code == "NOT_SAVED"
    project = tmp_path / "m.p2dx"
    wait(input_session, input_session.handle("save_project", {"path": str(project)}))
    out = wait(input_session, input_session.handle("open_results", {}))
    result = dict(out["result"])
    assert result.pop("marked_for_calculation") == ["Phase_2"] and "results_note" in result  # not calculated
    result.pop("results_note")
    assert result == {"phase": "Phase_1", "reply": 10001, "identification": "Wall installation", "project": "m"}
    with pytest.raises(HelperError):
        input_session.handle("open_results", {"phases": ["Nope"]})
    failed = wait(input_session, input_session.handle("open_results", {"phases": ["Phase_2"]}))
    assert failed["error"]["code"] == "NOT_CALCULATED"
    project.unlink()  # e.g. its folder was deleted while the project stayed open in Input
    with pytest.raises(HelperError) as err:
        input_session.handle("open_results", {})
    assert err.value.code == "PROJECT_FILE_MISSING"
    for args in ({}, {"path": str(tmp_path / "again.p2dx")}):  # PLAXIS would stop on a blocking dialog
        with pytest.raises(HelperError) as err:
            input_session.handle("save_project", args)
        assert err.value.code == "PROJECT_FILES_MISSING"


# -- through the MCP tools ---------------------------------------------------------------------------------

def test_m2_tools_end_to_end(mcp_server, tmp_path):
    server, hub = mcp_server(extra_env={"TEMP": str(tmp_path), "TMP": str(tmp_path)})
    assert call(server, "set_values", changes=[{"path": "Plate_1", "property": "Active", "value": True}],
                phase="Phase_2")["changed"] == 1
    assert call(server, "set_active", objects=["Plate_1"], phases=["Phase_2"], active=False)["objects"][0][
        "Active"] == [False]
    assert call(server, "create", kind="line", points=[[5, 0], [5, -5]])["object"] == "Line_2"
    assert call(server, "compare_phases", phase_a="Phase_1", phase_b="Phase_2")["state"] == "done"
    assert call(server, "copy_staging", from_phase="Phase_1", to_phases=["Phase_2"], dry_run=True)["state"] == "done"
    assert call(server, "generate_mesh")["result"]["mesh"]["elements"] == 1234
    calc = call(server, "calculate", wait_seconds=20)
    assert calc["result"]["calculated"] == ["Phase_2"]
    assert call(server, "calculation_log", phases="all")["phases"][0]["phase"] == "InitialPhase"
    assert call(server, "run_command", command="echo", path="Plate_1")["result"] == "Plate_1"
    call(server, "save_project", path="e2e.p2dx")
    opened = call(server, "open_results", phase="Phase_2")
    assert opened["state"] == "done" and opened["output"]["connected"] is True
    assert opened["output"]["ready"] is True
    assert call(server, "create_phase", identification="Final")["phase"] == "Phase_3"
    assert call(server, "set_mode", mode="staged_construction", phase="Phase_3")["current_phase"] == "Phase_3"
    with pytest.raises(ToolError, match="HAS_CHILDREN"):
        anyio.run(server.call_tool, "delete_phase", {"phase": "Phase_2"})
    assert call(server, "delete_phase", phase="Phase_3")["deleted"] == "Phase_3"


class StubClient:
    """Stands in for a helper that answers at once."""

    running = True
    restarts = 0
    last_failure = None

    def __init__(self, counts):
        self.counts = list(counts)

    def request(self, op, args=None, timeout=45):
        if op == "connect":
            return {"connected": True, "program": "PLAXIS 2D Output/2024.2"}
        if op in ("project_info", "list_phases"):
            return {"phase_count": self.counts[0], "count": self.counts[0]}
        return {}

    def stop(self):
        pass


def test_output_is_ready_only_with_the_new_project(tmp_path):
    from conftest import make_settings
    from plaxis_2d_mcp.hub import Hub
    titles = ["PLAXIS 2D Output --- SERVER ACTIVE on port 10001 - [new_model - Calculation results, x [Phase_9]]",
              "PLAXIS 2D Output --- SERVER ACTIVE on port 10001 - [new_model - Calculation results, x [Phase_9]]",
              "PLAXIS 2D Output --- SERVER ACTIVE on port 10001 - [new_model - Calculation results, Excavate [Phas]"]
    seen = []

    def title(port):
        seen.append(port)
        return titles.pop(0) if len(titles) > 1 else titles[0]

    hub = Hub(make_settings(tmp_path), client_factory=lambda program, _: StubClient([20]), diagnose=None,
              output_title=title)
    out = hub.connect_output_after_view(pause=0.01, expect_view="new_model - Calculation results, Excavate [Phase_4]")
    assert out["ready"] is True and len(seen) == 3 and seen[0] == 10001
    stale = Hub(make_settings(tmp_path), client_factory=lambda program, _: StubClient([19]), diagnose=None,
                output_title=lambda port: "... SERVER ACTIVE on port 10001 - [old_model - Calculation results")
    out = stale.connect_output_after_view(pause=0.01, ready_seconds=0.2, expect_view="new_model - Calculation")
    assert out["ready"] is True  # the title never changed: after the wait it still connects and checks
    silent = Hub(make_settings(tmp_path), client_factory=lambda program, _: StubClient([0]), diagnose=None,
                 output_title=None)
    out = silent.connect_output_after_view(pause=0.01, ready_seconds=0.1, attempts=2)
    assert out["ready"] is False and "still opening" in out["note"]


def test_plain_enumeration_set_by_text_reads_back_as_text(input_session):
    out = input_session.handle("set_values", {"changes": [
        {"path": "SoilMat_1", "property": "DrainageType", "value": "Undrained (A)"}]})
    row = out["results"][0]
    assert row["before"] == "Undrained (A)" and row["value"] == "Undrained (A)" and "warning" not in row


def test_new_phase_reports_settings_not_copied_and_compare_sees_all_settings(input_session):
    s = input_session
    s.handle("set_values", {"changes": [{"path": "Phase_1", "property": "Deform.MaxSteps", "value": 600}]})
    s.g.Phase_1.Deform._props["ResetDisplacementsToZero"] = type(s.g.Phase_1.Number)(True)
    out = s.handle("create_phase", {"reference_phase": "Phase_1"})
    differing = {d["setting"]: d for d in out["settings_not_copied"]}
    assert differing["Deform.MaxSteps"]["Phase_1"] == 600 and differing["Deform.MaxSteps"][out["phase"]] == 1000
    assert "set_values" in out["settings_note"]
    view = wait(s, s.handle("compare_phases", {"phase_a": "Phase_1", "phase_b": out["phase"]}))
    settings = {d["setting"] for d in view["result"]["settings"]}
    assert "Deform.MaxSteps" in settings and "PreviousPhase" in settings


def test_followed_open_results_job_clears_the_saved_since_notice(mcp_server, tmp_path):
    import os
    import time
    server, hub = mcp_server()
    call(server, "save_project", path="n.p2dx")
    started = call(server, "open_results", phase="Phase_1", wait_seconds=0)
    hub.output_opened_at = None  # as when the tool returned before the job ended
    hub._marked_jobs.clear()
    later = time.time() - 5
    os.utime(hub.workspace.workdir / "n.p2dx", (later, later))
    done = call(server, "job_status", job_id=started["job_id"], wait_seconds=10)
    assert done["state"] == "done" and hub.output_opened_at is not None
    hub.input_file = str(hub.workspace.workdir / "n.p2dx")
    assert hub.output_notice() is None
