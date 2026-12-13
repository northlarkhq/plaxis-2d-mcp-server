"""Fixes for problems seen in real use: set_active over many phases, run_command with a list of objects, and
project changes in Input while Output runs a job."""

import pytest

from plaxis_2d_mcp.helper_client import HelperFailure


def test_set_active_many_phases_when_plaxis_refuses_phase_lists(input_session, monkeypatch):
    monkeypatch.setenv("FAKE_PLAXIS_NO_PHASE_LISTS", "1")
    out = input_session.handle("set_active", {"objects": ["Plate_1"], "phases": ["Phase_1", "Phase_2"],
                                              "active": False})
    assert out["objects"][0]["Active"] == [False, False]
    assert "failures" not in out and out["method"] == "grouped"


def test_run_command_with_a_list_runs_once_per_object(input_session):
    out = input_session.handle("run_command", {"command": "delete",
                                               "arguments": [[{"ref": "Point_1"}, {"ref": "Point_2"}]]})
    assert [r["argument"] for r in out["results"]] == ["Point_1", "Point_2"]
    assert "once per item" in out["note"]
    from plxscripting import easy
    assert "Point_1" not in easy._MODELS[10000] and "Point_2" not in easy._MODELS[10000]


class _BusyOutput:
    running = True

    def request(self, op, args, timeout=None):
        assert op == "job_status"
        return {"jobs": [{"job_id": "job_1", "kind": "export_results", "state": "running"}]}


def test_input_save_refused_while_output_runs_a_job(make_hub):
    hub = make_hub()
    hub._clients["output"] = _BusyOutput()
    with pytest.raises(HelperFailure) as info:
        hub.call("input", "save_project", {"path": "copy.p2dx"})
    assert info.value.code == "OUTPUT_BUSY" and "job_1" in str(info.value.message)
    hub._clients.pop("output")
