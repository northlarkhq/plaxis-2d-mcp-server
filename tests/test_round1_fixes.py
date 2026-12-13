"""Fixes for problems found by building a full excavation model through the tools (test round 1)."""

import pytest

from plaxis_2d_mcp.helper import enums, ops_edit, staging
from plaxis_2d_mcp.helper import values as v
from plaxis_2d_mcp.helper_client import HelperFailure


class _BadEnum:
    """An enumeration value missing from plxscripting's table: strvalue raises ValueError."""

    value = 5

    @property
    def strvalue(self):
        raise ValueError("Invalid enum value '5'")


def test_enum_value_missing_from_the_table_is_shown_not_raised():
    assert v.plain(_BadEnum()) == "(enumeration value 5)"


def test_text_comparison_ignores_punctuation():
    assert staging.same("Mohr-Coulomb", "mohrcoulomb")
    assert not staging.same("Dry", "Head")


def test_set_active_readback_of_a_list_of_equal_values():
    assert ops_edit._one([[True]]) is True
    assert ops_edit._one([True, False]) == [True, False]
    assert ops_edit._flat([[True], [False]]) == [True, False]


def test_material_governing_properties_go_first():
    order = ops_edit._material_order({"Identification": "S1", "EA": 1.0, "MaterialType": "Elastic"})
    assert order[0] == "MaterialType" and set(order) == {"Identification", "EA", "MaterialType"}


def test_model_wide_staging_kinds():
    assert {"global_water", "flow_model_bc", "deformation_bc"} <= set(staging.KINDS)
    assert "global_water" in staging.WATER_KINDS and "deformation_bc" not in staging.WATER_KINDS

    class G:
        Water = object()
    assert staging.objects(G(), "global_water", ("=Water",)) == [G.Water]
    assert staging.objects(G(), "flow_model_bc", ("=GroundwaterFlow",)) == []


def test_set_values_keeps_going_after_an_unexpected_error(input_session, monkeypatch):
    calls = {"n": 0}
    real = ops_edit._set_plain

    def flaky(owner, name, value):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("Invalid enum value '5'")
        return real(owner, name, value)

    monkeypatch.setattr(ops_edit, "_set_plain", flaky)
    out = input_session.handle("set_values", {"changes": [
        {"path": "Plate_1", "property": "Identification", "value": "A"},
        {"path": "Plate_1", "property": "Identification", "value": "B"}]})
    assert out["failed"] == 1 and "Invalid enum value" in out["results"][0]["error"]


class _Factory:
    """Stands in for plxscripting's proxy factory: two enumerations share a type name, not a table."""

    def __init__(self):
        self.requests = []
        self._connection = self
        self._proxy_enum_classes = {}

    def request_enumeration(self, guid):
        self.requests.append(guid)
        table = {"g-def": {"free": 0, "normallyfixed": 1}, "g-flow": {"closed": 0, "open": 1}}[guid]
        return {"queries": {guid: table}}

    def _handle_enumeration_request(self, response):
        return response

    def _create_proxy_enumeration(self, guid, name):  # plxscripting's: cached by name only
        raise AssertionError("the patched version must be used")


def test_enum_cache_is_per_value_not_per_type_name():
    server = type("S", (), {})()
    factory = _Factory()
    server._Server__proxy_factory = factory
    assert enums.patch(server)
    deformation = factory._create_proxy_enumeration("g-def", "enum.BoundaryXMin")
    flow = factory._create_proxy_enumeration("g-flow", "enum.BoundaryXMin")
    assert deformation is not flow
    assert deformation.normallyfixed == 1 and flow.open == 1
    assert factory._create_proxy_enumeration("g-def", "enum.BoundaryXMin") is deformation
    assert factory.requests == ["g-def", "g-flow"]


def test_input_save_refused_while_an_output_call_runs(make_hub):
    hub = make_hub()
    hub._output_in_flight["export_plot"] = 1
    with pytest.raises(HelperFailure) as info:
        hub.call("input", "save_project", {"path": "copy.p2dx"})
    assert info.value.code == "OUTPUT_BUSY" and "export_plot" in info.value.message
    hub._output_in_flight.clear()


# -- round 2 ---------------------------------------------------------------------------------------------

def test_output_title_structure_view_prefix_is_not_part_of_the_phase():
    from plaxis_2d_mcp.hub import output_view
    view = output_view("PLAXIS 2D Output - [NLS - Calculation results, Plate, P10 Excavate to 94 [Phase_10]]")
    assert view["phase_identification"] == "P10 Excavate to 94" and view["view"] == "Plate"
    plain = output_view("PLAXIS 2D Output - [NLS - Calculation results, P10, dig [Phase_10]]")
    assert plain["phase_identification"] == "P10, dig" and "view" not in plain


def test_prestress_is_used_only_where_adjusted():
    assert not staging.used("anchor", "PrestressForce", {"AdjustPrestress": False})
    assert staging.used("anchor", "PrestressForce", {"AdjustPrestress": True})
    assert staging.used("anchor", "PrestressForce", {})


def test_phase_operations_are_recognised():
    from plaxis_2d_mcp.helper.session import _uses_phases
    assert _uses_phases("list_phases", {})
    assert _uses_phases("set_values", {"changes": [{"path": "Plate_1", "property": "Active", "phase": "Phase_1"}]})
    assert _uses_phases("read_values", {"paths": ["Phase_2.Deform"], "properties": ["MaxSteps"]})
    assert not _uses_phases("create", {"kind": "borehole", "x": 0})


def test_input_file_follows_new_project(make_hub):
    hub = make_hub()
    hub.input_file = "C:/old.p2dx"
    try:
        hub.call("input", "new_project", {})
    except Exception:
        pass
    assert hub.input_file is None


def test_output_notice_uses_the_saves_own_time(make_hub, tmp_path):
    import os
    hub = make_hub()
    project = tmp_path / "m.p2dx"
    project.write_text("x")
    os.utime(project, (1000.0, 1000.0))  # the file time lags (or is older than the open)
    hub.input_file = str(project)
    hub.output_opened_at = 2000.0
    assert hub.output_notice() is None
    hub.input_saved_at = 2010.0  # a save through the server after Output opened the results
    assert "saved in Input after Output opened" in hub.output_notice()
