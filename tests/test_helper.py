"""The helper's operations, in-process against the fake plxscripting."""

import ast
import time
from pathlib import Path

import pytest

from plaxis_2d_mcp.helper import values as v
from plaxis_2d_mcp.helper.errors import HelperError
from plaxis_2d_mcp.helper.main import build_session, handle_line

HELPER_DIR = Path(__file__).resolve().parents[1] / "src" / "plaxis_2d_mcp" / "helper"


def wait(s, job):
    for _ in range(200):
        view = s.job_status(job["job_id"])
        if view["state"] in ("done", "failed", "cancelled"):
            return view
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# -- the helper's rules -------------------------------------------------------------------------

@pytest.mark.parametrize("path", sorted(HELPER_DIR.glob("*.py")), ids=lambda p: p.name)
def test_helper_is_python37_and_stdlib_only(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 7))
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        for name in names:
            assert name.split(".")[0] not in ("mcp", "pydantic", "anyio"), name
            if name.startswith("plaxis_2d_mcp"):
                assert name in ("plaxis_2d_mcp", "plaxis_2d_mcp.helper") or name.startswith("plaxis_2d_mcp.helper"), name


def test_disconnect_never_closes_the_project():
    s = build_session("input")
    s.connect({"host": "h", "port": 10000, "password": "secret"})
    server = s.server
    s.disconnect()
    assert server.closed_projects == 0


# -- values ---------------------------------------------------------------------------------------

def test_parse_path():
    assert v.parse_path("Phase_1.Deform.MaxSteps") == ["Phase_1", "Deform", "MaxSteps"]
    assert v.parse_path("Soils[0].Material") == ["Soils", 0, "Material"]
    with pytest.raises(HelperError):
        v.parse_path("Phase 1")
    with pytest.raises(HelperError):
        v.parse_path("")


def test_resolve_refuses_private_members(input_session):
    with pytest.raises(HelperError) as err:
        v.resolve(input_session.g, "Phase_1._props")
    assert err.value.code == "INVALID_PATH"


# -- connection -----------------------------------------------------------------------------------

@pytest.mark.parametrize("password", ["wrong", ""])
def test_wrong_or_empty_password_is_reported(password):
    s = build_session("input")
    with pytest.raises(HelperError) as err:
        s.connect({"host": "h", "port": 10000, "password": password})
    assert err.value.code == "AUTHENTICATION_FAILED"
    assert s.server is None


def test_wrong_program_on_port():
    s = build_session("input")
    with pytest.raises(HelperError) as err:
        s.connect({"host": "h", "port": 10001, "password": "secret"})
    assert err.value.code == "WRONG_PROGRAM"


def test_inactive_port():
    s = build_session("output")
    with pytest.raises(HelperError) as err:
        s.connect({"host": "h", "port": 12345, "password": "secret"})
    assert err.value.code == "SERVER_INACTIVE"


def test_not_connected():
    reply = handle_line(build_session("input"), '{"id": 1, "op": "list_phases"}')
    assert reply == {"id": 1, "ok": False, "error": {"code": "NOT_CONNECTED", "message": reply["error"]["message"],
                                                    "retryable": True}}


def test_bad_request_lines():
    s = build_session("input")
    assert handle_line(s, "not json")["error"]["code"] == "BAD_REQUEST"
    assert handle_line(s, '{"id": 2, "op": "nope"}')["error"]["code"] == "UNKNOWN_OPERATION"


# -- project --------------------------------------------------------------------------------------

def test_project_info(input_session, output_session):
    info = input_session.handle("project_info", {})
    assert info["title"] == "Fake excavation" and info["units"]["length"] == "m" and info["phase_count"] == 3
    assert output_session.handle("project_info", {})["phase_count"] == 3


def test_save_project_writes_and_checks(input_session, tmp_path):
    target = tmp_path / "model.p2dx"
    view = wait(input_session, input_session.handle("save_project", {"path": str(target)}))
    assert view["state"] == "done" and view["result"]["saved"] == str(target) and target.is_file()


def test_save_without_a_file_name_needs_a_path(input_session):
    with pytest.raises(HelperError) as err:
        input_session.handle("save_project", {})
    assert err.value.code == "INVALID_ARGUMENT"


def test_open_project_job_and_busy_guard(input_session, tmp_path, monkeypatch):
    project = tmp_path / "a.p2dx"
    project.write_text("x")
    (project.parent / (project.name + "dat")).mkdir(exist_ok=True)
    monkeypatch.setenv("FAKE_PLAXIS_OPEN_DELAY", "0.5")
    job = input_session.handle("open_project", {"path": str(project)})
    with pytest.raises(HelperError) as err:
        input_session.handle("list_phases", {})  # the open job is exclusive
    assert err.value.code == "BUSY" and err.value.retryable
    view = wait(input_session, job)
    assert view["state"] == "done"
    assert input_session.handle("project_info", {})["file"] == str(project)


def test_open_missing_project(input_session, tmp_path):
    with pytest.raises(HelperError) as err:
        input_session.handle("open_project", {"path": str(tmp_path / "none.p2dx")})
    assert err.value.code == "NOT_FOUND"


def test_new_close_recover(input_session, output_session):
    assert input_session.handle("new_project", {})["new_project"]
    assert input_session.handle("recover_project", {})["recovered"]
    assert output_session.handle("close_project", {})["closed"]
    assert output_session.server.closed_projects == 1
    with pytest.raises(HelperError):
        output_session.handle("new_project", {})


def test_cancel_job(input_session, tmp_path, monkeypatch):
    project = tmp_path / "a.p2dx"
    project.write_text("x")
    (project.parent / (project.name + "dat")).mkdir(exist_ok=True)
    monkeypatch.setenv("FAKE_PLAXIS_OPEN_DELAY", "0.3")
    job = input_session.handle("open_project", {"path": str(project)})
    assert input_session.cancel_job(job["job_id"])["cancel_requested"]
    wait(input_session, job)
    with pytest.raises(HelperError):
        input_session.cancel_job("job_missing")


# -- reading --------------------------------------------------------------------------------------

def test_list_phases_input(input_session):
    out = input_session.handle("list_phases", {})
    assert [p["name"] for p in out["phases"]] == ["InitialPhase", "Phase_1", "Phase_2"]
    assert out["phases"][2]["previous_phase"] == "Phase_1"
    assert out["phases"][2]["status"] == "not calculated" and out["phases"][1]["status"] == "calculated"


def test_list_phases_output(output_session):
    out = output_session.handle("list_phases", {})
    assert out["phases"][1]["step_count"] == 3 and out["phases"][2]["has_results"] is False
    assert "note" in out


def test_list_materials(input_session):
    out = input_session.handle("list_materials", {})
    assert out["count"] == 2
    assert out["materials"][0] == {"name": "SoilMat_1", "identification": "Clay", "type": "SoilMat",
                                   "model": "Hardening Soil", "drainage": "Undrained (A)"}


def test_inspect_and_members(input_session):
    out = input_session.handle("inspect", {"path": "Phase_1.Deform"})
    assert out["properties"]["MaxSteps"] == 1000
    members = input_session.handle("list_members", {"path": "Plate_1"})
    assert "Active" in members["properties"] and "echo" in members["commands"]
    with pytest.raises(HelperError) as err:
        input_session.handle("inspect", {"path": "Plate_9"})
    assert err.value.code == "NOT_FOUND"


def test_read_values_plain_and_dotted(input_session):
    out = input_session.handle("read_values", {"paths": ["Phase_1", "Nope_1"],
                                               "properties": ["Deform.MaxSteps", "Identification"]})
    assert out["rows"][0]["values"] == {"Deform.MaxSteps": 1000, "Identification": "Wall installation"}
    assert "error" in out["rows"][1]


def test_read_values_staged(input_session):
    out = input_session.handle("read_values", {"paths": ["Plate_1"], "properties": ["Active", "Material"],
                                               "phases": ["InitialPhase", "Phase_1", "Phase_2"]})
    values = out["rows"][0]["values"]
    assert values["Active"] == [False, True, None]
    assert values["Material"] == [{"ref": "PlateMat_1"}, None, None]
    assert out["phases"] == ["InitialPhase", "Phase_1", "Phase_2"] and "note" in out


def test_read_values_needs_arguments(input_session):
    with pytest.raises(HelperError):
        input_session.handle("read_values", {"paths": ["Plate_1"]})


def test_list_objects_with_window_and_phase(input_session):
    out = input_session.handle("list_objects", {"kind": "point"})
    assert out["count"] == 2 and out["objects"][1]["bbox"]["xmin"] == 50.0
    inside = input_session.handle("list_objects", {"kind": "point", "x_range": [-1, 1], "y_range": [-1, 1]})
    assert [o["name"] for o in inside["objects"]] == ["Point_1"]
    crossing = input_session.handle("list_objects", {"kind": "soil", "x_range": [0, 1], "mode": "intersects"})
    assert crossing["count"] == 1
    not_inside = input_session.handle("list_objects", {"kind": "soil", "x_range": [0, 1]})
    assert not_inside["count"] == 0 and "note" in not_inside
    staged = input_session.handle("list_objects", {"kind": "plate", "phase": "Phase_1"})
    assert staged["objects"][0]["Active"] is True and staged["phase"] == "Phase_1"


def test_list_objects_paging_and_compact(input_session):
    page = input_session.handle("list_objects", {"kind": "point", "limit": 1, "compact": True})
    assert page["returned"] == 1 and page["next_offset"] == 1 and "collection" not in page["objects"][0]
    rest = input_session.handle("list_objects", {"kind": "point", "offset": 1})
    assert rest["next_offset"] is None and rest["objects"][0]["name"] == "Point_2"


def test_list_objects_water_conditions(input_session):
    out = input_session.handle("list_objects", {"kind": "water_conditions", "phase": "Phase_2"})
    assert out["objects"][0]["name"] == "WaterConditions_1_1" and out["objects"][0]["Conditions"] == "Dry"


def test_list_objects_unknown_kind(input_session):
    with pytest.raises(HelperError) as err:
        input_session.handle("list_objects", {"kind": "tunnel"})
    assert err.value.code == "INVALID_ARGUMENT"


def test_find_phase_by_identification(input_session):
    out = input_session.handle("read_values", {"paths": ["Plate_1"], "properties": ["Active"],
                                               "phases": ["Wall installation"]})
    assert out["rows"][0]["values"]["Active"] == [True]


def test_no_project_open_is_explained(output_session):
    output_session.handle("close_project", {})
    with pytest.raises(HelperError) as err:
        output_session.handle("list_phases", {})
    assert err.value.code == "NO_PROJECT" and "open_results" in err.value.message


def test_enumerations_are_shown_as_text(input_session):
    material = input_session.handle("inspect", {"path": "SoilMat_1"})["properties"]
    assert material["SoilModel"] == "Hardening Soil" and material["DrainageType"] == "Undrained (A)"
