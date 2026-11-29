"""docs/tool-map.md covers all 84 old tools; M1 rows point at real tools and real tests."""

import re
from pathlib import Path

import anyio

ROOT = Path(__file__).resolve().parents[1]
OLD_SHARED = ["connect", "disconnect", "connection_status", "list_members", "inspect", "project_info", "list_phases",
              "list_materials"]
OLD_INPUT = ["list_objects", "model_state", "get_staged_values", "read_properties", "start_calculate", "start_save",
             "start_view_results", "operation_status", "cancel_operation", "phase_log", "output_status",
             "allow_project_exports", "delete_phase", "copy_feature_staging", "start_generate_mesh",
             "set_staged_values", "check_design_approach", "set_material_factor_links", "get_material_factor_links",
             "start_copy_staged_state", "copy_staged_state", "phase_diff", "chain_audit", "set_phase_properties",
             "set_property", "call_method", "new_project", "open_project", "close_project", "recover_project",
             "save_project", "create_phase", "set_current_phase", "activate", "deactivate", "calculate",
             "view_results", "set_phase_property", "set_mode", "generate_mesh", "create_point", "create_line",
             "create_polygon", "create_borehole", "create_soillayer", "create_material", "assign_material",
             "create_structural_element"]
OLD_OUTPUT = ["list_result_types", "get_results", "get_single_result", "get_results_table", "export_structure_table",
              "list_steps", "get_curve", "close_project", "list_export_dirs", "operation_status", "cancel_operation",
              "start_export_structure_set", "start_export_anchor_table", "list_structures", "get_results_along_line",
              "open_results", "allow_export_dir", "list_plots", "create_plot", "export_plot"]


def rows():
    out = []
    for line in (ROOT / "docs" / "tool-map.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0] in ("input", "output"):
            out.append(cells)
    return out


def test_every_old_tool_is_mapped_once():
    expected = sorted([("input", t) for t in OLD_SHARED + OLD_INPUT] + [("output", t) for t in OLD_SHARED + OLD_OUTPUT])
    assert len(expected) == 84
    assert sorted((r[0], r[1]) for r in rows()) == expected


DONE = ("M1", "M2", "M3")


def test_done_rows_name_real_tools_and_real_tests(mcp_server):
    server, _ = mcp_server()
    tools = {tool.name for tool in anyio.run(server.list_tools)}
    tests = set()
    for path in (ROOT / "tests").glob("test_*.py"):
        tests |= set(re.findall(r"^def (test_\w+)", path.read_text(encoding="utf-8"), re.M))
    for server_name, old, new, milestone, test in rows():
        assert milestone in ("M1", "M2", "M3"), old
        if milestone not in DONE:
            continue
        names = set(re.findall(r"`([a-z_]+)", new))
        if "working directory" not in new:
            assert names & tools, (old, new)
        assert test in tests, (old, test)


def test_tool_count_stays_in_budget(mcp_server):
    planned = set()
    for _, _, new, _, _ in rows():
        planned |= {n for n in re.findall(r"`([a-z_]+)\(", new)} | {n for n in re.findall(r"`([a-z_]+)`", new)}
    server, _ = mcp_server()
    tools = {tool.name for tool in anyio.run(server.list_tools)}
    assert len(planned | tools) <= 45, sorted(planned | tools)
