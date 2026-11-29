"""The MCP tools through real helper subprocesses (this Python + the fake plxscripting)."""

import anyio
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import tool_result


def call(server, name, **args):
    return tool_result(anyio.run(server.call_tool, name, args))


def test_connect_both_and_status(mcp_server):
    server, hub = mcp_server()
    out = call(server, "connect")
    assert out["input"]["connected"] and out["output"]["connected"]
    assert "Input" in out["input"]["program"] and "Output" in out["output"]["program"]
    status = call(server, "status")
    assert status["input"]["connected"] and status["output"]["connected"]
    assert status["input"]["settings"] == {"host": "127.0.0.1", "port": 10000, "password_set": True}
    assert "secret" not in str(status)


def test_one_side_failing_does_not_fail_the_other(mcp_server):
    server, hub = mcp_server(output_password="wrong")
    out = call(server, "connect", target="both")
    assert out["input"]["connected"] is True
    assert out["output"]["connected"] is False and out["output"]["error"]["code"] == "AUTHENTICATION_FAILED"
    assert "wrong" not in str(out)


def test_missing_password(mcp_server):
    server, hub = mcp_server(input_password="")
    out = call(server, "connect", target="input")
    assert out["input"]["error"]["code"] == "PASSWORD_NOT_SET"


def test_diagnosis_explains_a_failed_connection(mcp_server):
    advice = {"code": "OUTPUT_NOT_RUNNING", "message": "PLAXIS Output is not running."}
    server, hub = mcp_server(output_port=12345, diagnose=lambda program, port: advice if program == "output" else None)
    out = call(server, "connect")
    assert out["input"]["connected"] and out["output"]["error"]["code"] == "OUTPUT_NOT_RUNNING"


def test_auto_connect_on_first_use(mcp_server):
    server, hub = mcp_server()
    phases = call(server, "list_phases", target="input")
    assert phases["count"] == 3
    results = call(server, "list_phases", target="output")
    assert results["phases"][1]["step_count"] == 3


def test_password_never_on_command_line_or_environment(make_hub):
    hub = make_hub()
    hub.connect("input")
    client = hub.client("input")
    assert "secret" not in " ".join(client._process.args)
    assert all(not name.upper().endswith("_PASSWORD") for name in client.extra_env)


def test_two_helpers_are_independent_processes(make_hub):
    hub = make_hub()
    hub.connect("both")
    assert hub.client("input")._process.pid != hub.client("output")._process.pid


def test_timeout_restarts_helper_and_reconnects(make_hub):
    hub = make_hub(extra_env={"FAKE_PLAXIS_SLOW_MEMBER": "Plates", "FAKE_PLAXIS_SLOW_SECONDS": "3"})
    hub.connect("input")
    first_pid = hub.client("input")._process.pid
    with pytest.raises(Exception) as err:
        hub.call("input", "list_objects", {"kind": "plate"}, timeout=0.5)
    assert getattr(err.value, "code", "") == "TIMEOUT"
    assert hub.call("input", "list_phases")["count"] == 3  # restarted and reconnected by itself
    assert hub.client("input")._process.pid != first_pid
    assert hub.status()["input"]["helper_restarts"] == 1


def test_read_tools(mcp_server):
    server, hub = mcp_server()
    assert call(server, "project_info")["title"] == "Fake excavation"
    assert call(server, "list_materials")["count"] == 2
    assert call(server, "inspect", path="Phase_1.Deform")["properties"]["MaxSteps"] == 1000
    assert "Active" in call(server, "list_members", path="Plate_1")["properties"]
    staged = call(server, "read_values", paths=["Plate_1"], properties=["Active"], phases=["Phase_1", "Phase_2"])
    assert staged["rows"][0]["values"]["Active"] == [True, None]
    objects = call(server, "list_objects", kind="point", x_range=[-1, 1])
    assert objects["count"] == 1


def test_errors_are_tool_errors(mcp_server):
    server, hub = mcp_server()
    with pytest.raises(ToolError, match="NOT_FOUND"):
        anyio.run(server.call_tool, "inspect", {"path": "Plate_99"})


def test_open_and_save_in_workdir(mcp_server):
    server, hub = mcp_server()
    work = hub.workspace.workdir
    (work / "excavation.p2dx").write_text("x")
    ((work / "excavation.p2dx").parent / ((work / "excavation.p2dx").name + "dat")).mkdir(exist_ok=True)
    opened = call(server, "open_project", path="excavation", wait_seconds=10)
    assert opened["state"] == "done" and opened["result"]["opened"].endswith("excavation.p2dx")
    saved = call(server, "save_project", path="copies/excavation_v2.p2dx", wait_seconds=10)
    assert saved["state"] == "done"
    assert (work / "copies" / "excavation_v2.p2dx").is_file()
    in_place = call(server, "save_project", wait_seconds=10)
    assert in_place["state"] == "done"


def test_save_outside_workdir_is_refused(mcp_server, tmp_path):
    server, hub = mcp_server()
    with pytest.raises(ToolError, match="PATH_REFUSED"):
        anyio.run(server.call_tool, "save_project", {"path": str(tmp_path / "elsewhere" / "x.p2dx")})


def test_failed_job_is_a_tool_error(mcp_server, monkeypatch):
    server, hub = mcp_server()
    call(server, "new_project")  # a new project has no file name, so saving in place fails in PLAXIS
    hub.call("input", "inspect", {"path": "Project"})
    with pytest.raises(ToolError, match="INVALID_ARGUMENT|PLAXIS_ERROR"):
        anyio.run(server.call_tool, "save_project", {})


def test_open_missing_project(mcp_server):
    server, hub = mcp_server()
    with pytest.raises(ToolError, match="NOT_FOUND"):
        anyio.run(server.call_tool, "open_project", {"path": "nothing_here"})


def test_long_open_returns_a_job_to_follow(mcp_server):
    server, hub = mcp_server(extra_env={"FAKE_PLAXIS_OPEN_DELAY": "1.5"})
    (hub.workspace.workdir / "slow.p2dx").write_text("x")
    ((hub.workspace.workdir / "slow.p2dx").parent / ((hub.workspace.workdir / "slow.p2dx").name + "dat")).mkdir(exist_ok=True)
    started = call(server, "open_project", path="slow.p2dx", wait_seconds=0)
    assert started["state"] in ("queued", "running") and "job_status" in started["note"]
    busy = None
    try:
        call(server, "list_phases")
    except ToolError as exc:
        busy = str(exc)
    assert busy and "BUSY:" in busy
    done = call(server, "job_status", job_id=started["job_id"], wait_seconds=10)
    assert done["state"] == "done" and done["target"] == "input"
    listing = call(server, "job_status")
    assert listing["input"]["jobs"][0]["job_id"] == started["job_id"]


def test_new_close_recover_disconnect(mcp_server):
    server, hub = mcp_server()
    assert call(server, "new_project")["new_project"]
    assert call(server, "recover_project")["recovered"]
    assert call(server, "close_project", target="output")["closed"]
    assert call(server, "close_project", target="input")["closed"]
    out = call(server, "disconnect")
    assert out["input"]["connected"] is False and out["output"]["connected"] is False


def test_tool_list(mcp_server):
    server, hub = mcp_server()
    names = {tool.name for tool in anyio.run(server.list_tools)}
    assert {"status", "connect", "disconnect", "project_info", "open_project", "new_project", "save_project",
            "close_project", "recover_project", "list_phases", "list_materials", "list_objects", "inspect",
            "list_members", "read_values", "job_status", "cancel_job"} <= names


def test_output_side_tools(mcp_server):
    server, hub = mcp_server()
    work = hub.workspace.workdir
    (work / "results.p2dx").write_text("x")
    ((work / "results.p2dx").parent / ((work / "results.p2dx").name + "dat")).mkdir(exist_ok=True)
    opened = call(server, "open_project", path="results.p2dx", target="output", wait_seconds=10)
    assert opened["state"] == "done" and opened["target"] == "output"
    assert call(server, "project_info", target="output")["phase_count"] == 3
    assert call(server, "list_materials", target="output")["count"] == 2
    assert call(server, "inspect", path="Phase_1", target="output")["ref"] == "Phase_1"
    assert "Steps" in call(server, "list_members", path="Phase_1", target="output")["properties"]
    assert call(server, "job_status", target="output")["output"]["jobs"][0]["kind"] == "open_project"
    assert call(server, "close_project", target="output")["closed"]
    assert call(server, "disconnect", target="output")["output"]["connected"] is False


def test_save_in_background_and_cancel(mcp_server):
    server, hub = mcp_server(extra_env={"FAKE_PLAXIS_OPEN_DELAY": "1.5"})
    work = hub.workspace.workdir
    (work / "m.p2dx").write_text("x")
    ((work / "m.p2dx").parent / ((work / "m.p2dx").name + "dat")).mkdir(exist_ok=True)
    call(server, "open_project", path="m", wait_seconds=10)
    started = call(server, "save_project", path="m_bg.p2dx", wait_seconds=0)
    assert started["job_id"]
    assert call(server, "job_status", job_id=started["job_id"], wait_seconds=10)["state"] == "done"
    slow = call(server, "open_project", path="m", wait_seconds=0)
    cancelled = call(server, "cancel_job", job_id=slow["job_id"])
    assert cancelled["cancel_requested"] is True
    call(server, "job_status", job_id=slow["job_id"], wait_seconds=10)


def test_helper_copied_into_the_working_folder(make_hub, monkeypatch):
    from plaxis_2d_mcp import __version__
    from plaxis_2d_mcp.hub import Hub
    from conftest import make_settings
    hub = make_hub()
    monkeypatch.setenv("PLAXIS_2D_MCP_COPY_HELPER", "1")
    main = hub.helper_main()
    expected = hub.workspace.workdir / ".plaxis-2d-mcp" / __version__ / "plaxis_2d_mcp" / "helper" / "main.py"
    assert main == expected and main.is_file()
    assert (main.parent / "session.py").is_file() and not list(main.parent.glob("__pycache__"))
    import os
    if os.name == "nt":
        import ctypes
        attributes = ctypes.windll.kernel32.GetFileAttributesW(str(hub.workspace.workdir / ".plaxis-2d-mcp"))
        assert attributes & 0x2  # hidden in Windows
    monkeypatch.delenv("PLAXIS_2D_MCP_COPY_HELPER")
    assert hub.helper_main().name == "main.py" and ".plaxis-2d-mcp" not in str(hub.helper_main())


def test_copied_helper_runs(tmp_path, monkeypatch):
    import sys
    from conftest import FAKE, make_settings
    from plaxis_2d_mcp.helper_client import HelperClient
    from plaxis_2d_mcp.hub import Hub
    monkeypatch.setenv("PLAXIS_2D_MCP_COPY_HELPER", "1")
    hub = Hub(make_settings(tmp_path), diagnose=None, output_title=None,
              client_factory=lambda program, _: HelperClient(program, sys.executable, helper_main=hub.helper_main(),
                                                             extra_env={"PLAXIS_2D_MCP_TEST_PATH": str(FAKE)}))
    hub.workspace.ensure()
    try:
        assert hub.call("input", "list_phases")["count"] == 3
        assert ".plaxis-2d-mcp" in str(hub.client("input").helper_main)
    finally:
        hub.shutdown()
